"""Builds engine inputs purely from indexed chain events, computes scores,
and anchors per-epoch Merkle roots. Because inputs come only from the public
event log and the engine is deterministic, anyone can replay an epoch and
check its root ("verification by recomputation")."""

from __future__ import annotations

import json
import sys
import threading
import time
from dataclasses import asdict
from typing import Dict, Optional, Tuple

from . import config, merkle
from .chain import Chain, context_label
from .db import DB

sys.path.insert(0, str(config.ROOT / "engine"))
from chaintrust_engine import DEFAULT_PARAMS, Rating, RaterProfile, ReputationEngine, assurance  # noqa: E402
from chaintrust_engine.detector import analyze  # noqa: E402

WEI = 10**18


def build_inputs(db: DB, max_block: Optional[int] = None):
    """Replay events in order into engine ratings and rater profiles."""
    stake: Dict[str, int] = {}
    credential: Dict[str, bool] = {}
    status: Dict[str, int] = {}
    ratings = []
    for e in db.events(max_block=max_block):
        a, n = e["args"], e["name"]
        if n == "StakeDeposited":
            stake[a["user"]] = int(a["newTotal"])
        elif n == "StakeWithdrawn":
            stake[a["user"]] = 0
        elif n == "StakeSlashed":
            stake[a["user"]] = max(0, stake.get(a["user"], 0) - int(a["amount"]))
        elif n == "CredentialRegistered":
            credential[a["user"]] = True
        elif n == "Registered":
            status[a["user"]] = int(a["status"])
        elif n == "IdentityRevoked":
            status[a["user"]] = 0
            credential[a["user"]] = False
        elif n == "EvidenceRecorded":
            ratings.append(Rating(
                rater=a["rater"], subject=a["subject"], stars=int(a["ratingValue"]),
                timestamp=float(a["timestamp"]), verified=bool(a["verified"]), context=a["context"],
            ))
    users = set(stake) | set(credential) | set(status) | {r.rater for r in ratings}
    profiles = {
        u: RaterProfile(stake=stake.get(u, 0) / WEI, credential=credential.get(u, False))
        for u in users
    }
    return ratings, profiles, status


def compute(db: DB, now: float, max_block: Optional[int] = None, confirmed=None):
    ratings, profiles, status = build_inputs(db, max_block)
    risk = {}
    if config.DETECTOR_ENABLED and ratings:
        risk = analyze(ratings, now, confirmed=confirmed or set())
        for j, rep in risk.items():
            profiles.setdefault(j, RaterProfile()).anomaly = rep.risk
    eng = ReputationEngine(DEFAULT_PARAMS)
    cred = eng.credibility(ratings, profiles, now) if ratings else {}
    weighted = eng.weighted(ratings, profiles, now, cred) if ratings else {}
    scores = eng.scores(ratings, profiles, now, cred) if ratings else {}
    return {
        "ratings": ratings,
        "profiles": profiles,
        "status": status,
        "risk": risk,
        "credibility": cred,
        "weighted": weighted,
        "scores": scores,
    }


def score_rows(scores) -> list[dict]:
    rows = []
    for (subj, ctx), s in sorted(scores.items()):
        d = s.to_dict()
        d["contextLabel"] = context_label(ctx)
        rows.append(d)
    return rows


def merkle_for(rows: list[dict]):
    leaves = [merkle.leaf_hash(r) for r in rows]
    root, levels = merkle.build(leaves)
    return root, levels, leaves


class ScoringService:
    def __init__(self, chain: Chain, db: DB, indexer):
        self.chain = chain
        self.db = db
        self.indexer = indexer
        self._cache: Tuple[Optional[tuple], Optional[dict]] = (None, None)
        self._lock = threading.Lock()
        self.last_anchor_error = None
        self._stop = threading.Event()

    def now(self) -> float:
        try:
            return float(max(time.time(), self.chain.latest_timestamp()))
        except Exception:
            return time.time()

    def confirmed(self) -> set:
        return {r["address"] for r in self.db.all("SELECT address FROM confirmed_accounts")}

    def live(self) -> dict:
        """Current scores, cached per indexed block and 10-second bucket."""
        now = self.now()
        key = (self.indexer.last_block, int(now // 10), len(self.confirmed()))
        with self._lock:
            if self._cache[0] == key:
                return self._cache[1]
            res = compute(self.db, now, confirmed=self.confirmed())
            res["now"] = now
            self._cache = (key, res)
            return res

    def invalidate(self):
        with self._lock:
            self._cache = (None, None)

    # -- epochs --------------------------------------------------------

    def snapshot(self, epoch: int, last_block: int, now: float) -> dict:
        res = compute(self.db, now, max_block=last_block, confirmed=self.confirmed())
        rows = score_rows(res["scores"])
        root, _, _ = merkle_for(rows)
        return {
            "epoch": epoch,
            "chainId": self.chain.chain_id,
            "engine": self.chain.engine.address,
            "lastBlock": last_block,
            "computedAt": int(now),
            "params": asdict(DEFAULT_PARAMS),
            "detectorEnabled": config.DETECTOR_ENABLED,
            "leafEncoding": "keccak256(keccak256(abi.encode(address subject, bytes32 context, uint256 mean*1e6, "
                            "uint256 lower*1e6, uint256 confidence*1e6, uint256 ratings))), sorted-pair tree",
            "root": "0x" + root.hex(),
            "scores": rows,
        }

    def anchor(self, force: bool = False) -> Optional[dict]:
        last_block = self.indexer.last_block
        prev = self.db.one("SELECT * FROM epochs ORDER BY epoch DESC LIMIT 1")
        evidence = self.db.one("SELECT MAX(block) AS b FROM events WHERE name = 'EvidenceRecorded'")["b"]
        if evidence is None:
            return None
        if not force and prev and evidence <= prev["last_block"]:
            return None  # nothing new since the last epoch
        on_chain = int(self.chain.engine.functions.latestEpoch().call())
        epoch = max(on_chain, prev["epoch"] if prev else 0) + 1
        # Integer seconds so a replay with the published computedAt is bit-identical.
        snap = self.snapshot(epoch, last_block, float(int(self.now())))
        uri = f"{config.PUBLIC_API_URL}/api/epochs/{epoch}"
        tx = self.chain.send(self.chain.engine.functions.anchorScoreRoot(
            epoch, bytes.fromhex(snap["root"][2:]), last_block, uri))
        self.db.execute(
            "INSERT OR REPLACE INTO epochs(epoch, root, last_block, computed_at, tx, snapshot) VALUES (?,?,?,?,?,?)",
            (epoch, snap["root"], last_block, snap["computedAt"], tx, json.dumps(snap)),
        )
        return {"epoch": epoch, "root": snap["root"], "tx": tx, "lastBlock": last_block}

    def verify_epoch(self, epoch: int) -> dict:
        row = self.db.one("SELECT * FROM epochs WHERE epoch = ?", (epoch,))
        if not row:
            raise KeyError(epoch)
        stored = json.loads(row["snapshot"])
        replay = self.snapshot(epoch, row["last_block"], float(row["computed_at"]))
        on_chain = self.chain.engine.functions.scoreRoots(epoch).call()
        on_chain_root = "0x" + bytes(on_chain[0]).hex()
        return {
            "epoch": epoch,
            "onChainRoot": on_chain_root,
            "storedRoot": stored["root"],
            "recomputedRoot": replay["root"],
            "match": replay["root"] == on_chain_root,
            "lastBlock": row["last_block"],
            "computedAt": row["computed_at"],
        }

    def run(self):
        while not self._stop.is_set():
            if config.EPOCH_SECONDS > 0:
                try:
                    self.anchor()
                    self.last_anchor_error = None
                except Exception as e:
                    self.last_anchor_error = str(e)
            self._stop.wait(max(5.0, config.EPOCH_SECONDS or 60))

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="anchor").start()

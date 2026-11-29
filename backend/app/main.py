"""ChainTrust backend API (FastAPI).

Run:  uvicorn app.main:app --port 8000      (from the backend/ directory)
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from typing import Optional

from eth_abi import encode
from eth_account import Account
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from web3 import Web3

from . import config, merkle
from .chain import Chain, checksum, context_hash, context_label, get_chain
from .db import DB
from .indexer import Indexer
from .scoring import ScoringService, assurance, merkle_for, score_rows

from chaintrust_engine import simulator  # noqa: E402  (path set up by .scoring)

STATUS_NAMES = ["None", "StakeBacked", "CredentialBacked", "Both"]
CRED_TYPES = ["address", "uint256", "address", "bytes32", "uint256", "uint256", "uint256", "uint256",
              "uint256", "uint256", "uint256"]
SIG_MAX_AGE = 600


class State:
    chain: Chain
    db: DB
    indexer: Indexer
    scoring: ScoringService
    sim_status = {"running": False, "message": "", "started": None, "finished": None}


S = State()


def seed_demo_providers():
    """On a local chain, list five demo street-food vendors (Hardhat accounts
    #10-#14 of the public test mnemonic) so the app has something to rate."""
    if not S.chain.is_local or S.db.one("SELECT 1 FROM providers LIMIT 1"):
        return
    Account.enable_unaudited_hdwallet_features()
    mnemonic = "test test test test test test test test test test test junk"
    demo = [
        ("Sharma Chaat Corner", "Chaat", "Golgappe, aloo tikki and papdi chaat since 1998.", "Sector 18, Noida"),
        ("Momo Junction", "Momos", "Steamed and tandoori momos with the famous red chutney.", "Knowledge Park II, Greater Noida"),
        ("Annapurna Tiffin Service", "Home meals", "Daily veg thali tiffins for students and offices.", "Alpha 1, Greater Noida"),
        ("Punjabi Chole Bhature", "North Indian", "Fluffy bhature and spicy chole, breakfast till noon.", "Pari Chowk, Greater Noida"),
        ("Kolkata Kathi Rolls", "Rolls", "Egg, paneer and chicken kathi rolls, made to order.", "Sector 62, Noida"),
    ]
    now = int(time.time())
    for i, (name, cat, desc, loc) in enumerate(demo):
        addr = Account.from_mnemonic(mnemonic, account_path=f"m/44'/60'/0'/0/{10 + i}").address
        S.db.execute(
            "INSERT OR IGNORE INTO providers(address,name,category,context,description,location,created_at) VALUES (?,?,?,?,?,?,?)",
            (addr, name, cat, context_hash("food-vendor"), desc, loc, now),
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    S.chain = get_chain()
    S.db = DB(config.DB_PATH)
    S.indexer = Indexer(S.chain, S.db)
    S.scoring = ScoringService(S.chain, S.db, S.indexer)
    S.indexer.listeners.append(S.scoring.invalidate)
    try:
        S.indexer.sync_once()
    except Exception as e:
        S.indexer.last_error = str(e)
    seed_demo_providers()
    S.indexer.start()
    S.scoring.start()
    yield
    S.indexer.stop()


app = FastAPI(title="ChainTrust API", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def addr(a: str) -> str:
    if not Web3.is_address(a):
        raise HTTPException(400, f"invalid address: {a}")
    return checksum(a)


def ctx(label_or_hash: str) -> str:
    if label_or_hash.startswith("0x") and len(label_or_hash) == 66:
        return label_or_hash.lower()
    if label_or_hash not in config.CONTEXTS:
        raise HTTPException(400, f"unknown context '{label_or_hash}'")
    return context_hash(label_or_hash)


def require_admin(x_admin_token: Optional[str] = Header(default=None)):
    if S.chain.is_local:
        return
    token = os.getenv("ADMIN_TOKEN")
    if not token or x_admin_token != token:
        raise HTTPException(403, "admin token required")


def require_local():
    if not S.chain.is_local:
        raise HTTPException(403, "only available on a local Hardhat chain")


def verify_wallet_message(address: str, message: str, signature: str, expected: dict) -> None:
    """The user proves wallet ownership by signing a short text message
    (free, no gas). Fields must match the request, the timestamp must be
    fresh, and each signature can only be used once."""
    try:
        recovered = Chain.recover_text(message, signature)
    except Exception:
        raise HTTPException(400, "bad signature")
    if recovered.lower() != address.lower():
        raise HTTPException(401, "signature does not match address")
    fields = {}
    for line in message.splitlines()[1:]:
        if ": " in line:
            k, v = line.split(": ", 1)
            fields[k.strip()] = v.strip()
    for k, v in expected.items():
        if fields.get(k, "").lower() != str(v).lower():
            raise HTTPException(400, f"message field '{k}' does not match the request")
    try:
        ts = int(fields.get("timestamp", "0"))
    except ValueError:
        raise HTTPException(400, "bad timestamp")
    if abs(time.time() - ts) > SIG_MAX_AGE:
        raise HTTPException(400, "signed message expired; please sign again")
    if S.db.one("SELECT 1 FROM used_nonces WHERE sig = ?", (signature,)):
        raise HTTPException(400, "this signature was already used")
    S.db.execute("INSERT INTO used_nonces(sig, created_at) VALUES (?, ?)", (signature, int(time.time())))


def score_dict(s, ctx_hash: str, subject: str) -> dict:
    if s is None:
        from chaintrust_engine import beta_score
        s = beta_score(subject, ctx_hash, [])
    d = s.to_dict()
    d["contextLabel"] = context_label(ctx_hash)
    d["stars"] = 1 + 4 * d["mean"]
    return d


def quick_score(subject: str, c: str) -> float:
    return S.chain.engine.functions.currentScore(subject, bytes.fromhex(c[2:])).call() / 10000


# ---------------------------------------------------------------------------
# Status / meta
# ---------------------------------------------------------------------------


@app.get("/api/status")
def status():
    ch = S.chain
    latest = S.db.one("SELECT epoch, root, tx, computed_at FROM epochs ORDER BY epoch DESC LIMIT 1")
    counts = {r["name"]: r["n"] for r in S.db.all("SELECT name, COUNT(*) n FROM events GROUP BY name")}
    return {
        "chainId": ch.chain_id,
        "isLocal": ch.is_local,
        "rpc": config.RPC_URL if ch.is_local else None,
        "blockNumber": ch.w3.eth.block_number,
        "chainTime": ch.latest_timestamp(),
        "indexedBlock": S.indexer.last_block,
        "indexerError": S.indexer.last_error,
        "anchorError": S.scoring.last_anchor_error,
        "backend": ch.account.address,
        "deployment": {k: v["address"] for k, v in ch.deployment["contracts"].items()},
        "params": ch.deployment.get("params"),
        "epochSeconds": config.EPOCH_SECONDS,
        "detectorEnabled": config.DETECTOR_ENABLED,
        "latestEpoch": latest,
        "eventCounts": counts,
    }


@app.get("/api/deployment")
def deployment():
    """Addresses + ABIs, so the web app needs no rebuild after a redeploy."""
    return S.chain.deployment


@app.get("/api/contexts")
def contexts():
    return [{"label": k, "name": v, "hash": context_hash(k)} for k, v in config.CONTEXTS.items()]


@app.get("/api/activity")
def activity(limit: int = 30):
    rows = S.db.all("SELECT * FROM events ORDER BY block DESC, log_index DESC LIMIT ?", (min(limit, 200),))
    for r in rows:
        r["args"] = json.loads(r["args"])
        if "context" in r["args"]:
            r["args"]["contextLabel"] = context_label(r["args"]["context"])
    return rows


# ---------------------------------------------------------------------------
# Providers (subjects) and scores
# ---------------------------------------------------------------------------


class ProviderIn(BaseModel):
    address: str
    name: str
    category: str
    context: str = "food-vendor"
    description: str = ""
    location: str = ""
    message: str
    signature: str


@app.get("/api/providers")
def list_providers(context: Optional[str] = None):
    live = S.scoring.live()
    rows = S.db.all("SELECT * FROM providers ORDER BY created_at, name")
    out = []
    for p in rows:
        if context and p["context"] != ctx(context):
            continue
        s = live["scores"].get((p["address"], p["context"]))
        p["score"] = score_dict(s, p["context"], p["address"])
        p["contextLabel"] = context_label(p["context"])
        out.append(p)
    return out


@app.post("/api/providers")
def add_provider(body: ProviderIn):
    a = addr(body.address)
    if not body.name.strip():
        raise HTTPException(400, "name required")
    verify_wallet_message(a, body.message, body.signature, {"address": a, "name": body.name.strip()})
    S.db.execute(
        "INSERT OR REPLACE INTO providers(address,name,category,context,description,location,created_at) VALUES (?,?,?,?,?,?,?)",
        (a, body.name.strip()[:80], body.category.strip()[:40], ctx(body.context), body.description[:400],
         body.location[:120], int(time.time())),
    )
    return {"ok": True}


@app.get("/api/scores")
def scores(context: Optional[str] = None):
    rows = score_rows(S.scoring.live()["scores"])
    if context:
        c = ctx(context)
        rows = [r for r in rows if r["context"] == c]
    return rows


@app.get("/api/subjects/{subject}")
def subject_detail(subject: str, context: str = "food-vendor"):
    a, c = addr(subject), ctx(context)
    live = S.scoring.live()
    items = live["weighted"].get((a, c), [])
    explain = []
    for it in sorted(items, key=lambda x: -x.rating.timestamp):
        r = it.rating
        explain.append({
            "rater": r.rater, "stars": r.stars, "timestamp": r.timestamp, "verified": r.verified,
            "weight": it.weight, "factors": it.factors,
        })
    provider = S.db.one("SELECT * FROM providers WHERE address = ?", (a,))
    pending = [e for e in S.db.events(["RatingCommitted"]) if e["args"]["subject"] == a and e["args"]["context"] == c]
    revealed = {(e["args"]["rater"]) for e in S.db.events(["RatingRevealed"])
                if e["args"]["subject"] == a and e["args"]["context"] == c}
    try:
        on_chain = quick_score(a, c)
    except Exception:
        on_chain = None
    return {
        "subject": a,
        "context": c,
        "contextLabel": context_label(c),
        "provider": provider,
        "score": score_dict(live["scores"].get((a, c)), c, a),
        "onChainQuickScore": on_chain,
        "ratings": explain,
        "pendingCommits": sum(1 for e in pending if e["args"]["rater"] not in revealed),
    }


@app.get("/api/raters/{address}")
def rater(address: str):
    a = addr(address)
    live = S.scoring.live()
    prof = live["profiles"].get(a)
    status_code = int(S.chain.identity.functions.statusOf(a).call())
    stake_wei = int(S.chain.stake.functions.stakeOf(a).call())
    pending_withdrawal = int(S.chain.stake.functions.withdrawalRequestedAt(a).call())
    risk = live["risk"].get(a)
    given = [
        {"subject": r.subject, "context": r.context, "contextLabel": context_label(r.context), "stars": r.stars,
         "timestamp": r.timestamp, "verified": r.verified}
        for r in live["ratings"] if r.rater == a
    ]
    tokens = S.db.all("SELECT * FROM interactions WHERE rater = ? ORDER BY created_at DESC", (a,))
    used = {e["args"]["tokenId"] for e in S.db.events(["EvidenceRecorded"]) if e["args"]["verified"]}
    for t in tokens:
        t["used"] = t["token_id"] in used
        t["contextLabel"] = context_label(t["context"])
    return {
        "address": a,
        "status": STATUS_NAMES[status_code],
        "eligible": status_code != 0,
        "stakeEth": stake_wei / 1e18,
        "withdrawalRequestedAt": pending_withdrawal,
        "credential": bool(prof.credential) if prof else False,
        "assurance": assurance(prof) if prof else assurance(None),
        "credibility": live["credibility"].get(a),
        "risk": risk.to_dict() if risk else None,
        "confirmed": bool(S.db.one("SELECT 1 FROM confirmed_accounts WHERE address = ?", (a,))),
        "ratingsGiven": sorted(given, key=lambda g: -g["timestamp"]),
        "tokens": tokens,
        "balanceEth": S.chain.w3.eth.get_balance(a) / 1e18,
    }


# ---------------------------------------------------------------------------
# Attestor: one-time interaction tokens (privacy layer 1)
# ---------------------------------------------------------------------------


class InteractionIn(BaseModel):
    rater: str
    subject: str
    context: str = "food-vendor"
    message: str
    signature: str


@app.post("/api/interactions")
def create_interaction(body: InteractionIn):
    """Demo attestor. In a real marketplace the order system would call this
    when an order is fulfilled. Here the buyer clicks "I ordered from this
    vendor" and proves wallet ownership with a free signature."""
    rater, subject, c = addr(body.rater), addr(body.subject), ctx(body.context)
    if rater == subject:
        raise HTTPException(400, "cannot interact with yourself")
    verify_wallet_message(rater, body.message, body.signature,
                          {"rater": rater, "subject": subject, "context": context_label(c)})
    used = {e["args"]["tokenId"] for e in S.db.events(["EvidenceRecorded"]) if e["args"]["verified"]}
    for t in S.db.all("SELECT token_id FROM interactions WHERE rater=? AND subject=? AND context=?", (rater, subject, c)):
        if t["token_id"] not in used:
            raise HTTPException(409, "you already hold an unused token for this vendor; rate first")
    token_id = Web3.to_hex(Web3.keccak(text=f"{rater}:{subject}:{c}:{secrets.token_hex(16)}"))
    digest = S.chain.engine.functions.interactionTokenDigest(
        bytes.fromhex(token_id[2:]), rater, subject, bytes.fromhex(c[2:])).call()
    sig = S.chain.sign_digest(bytes(digest))
    S.db.execute("INSERT INTO interactions VALUES (?,?,?,?,?,?)", (token_id, rater, subject, c, sig, int(time.time())))
    return {"tokenId": token_id, "signature": sig, "rater": rater, "subject": subject, "context": c}


# ---------------------------------------------------------------------------
# Identity credential issuer (adjustable identity cost, medium tier)
# ---------------------------------------------------------------------------


class IdentityCredIn(BaseModel):
    address: str
    email: str
    message: str
    signature: str


@app.post("/api/identity/credential")
def identity_credential(body: IdentityCredIn):
    """Demo issuer: signs a credential that lets the wallet register without
    capital. A production issuer would verify the email (or KYC / university
    SSO) first; this demo only checks the format and wallet ownership."""
    a = addr(body.address)
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "enter a valid email")
    verify_wallet_message(a, body.message, body.signature, {"address": a, "email": email})
    expiry = S.chain.latest_timestamp() + 3600
    digest = Web3.solidity_keccak(
        ["address", "uint256", "address", "uint256"], [a, expiry, S.chain.identity.address, S.chain.chain_id])
    return {"expiry": expiry, "signature": S.chain.sign_digest(bytes(digest)), "issuer": S.chain.account.address}


# ---------------------------------------------------------------------------
# Portable score credentials
# ---------------------------------------------------------------------------


class CredentialReq(BaseModel):
    subject: str
    context: str = "food-vendor"
    validDays: int = 30


def credential_hash(p: dict) -> bytes:
    return Web3.keccak(encode(CRED_TYPES, [
        checksum(p["engine"]), int(p["chainId"]), checksum(p["subject"]), bytes.fromhex(p["context"][2:]),
        int(p["mean"]), int(p["lower"]), int(p["confidence"]), int(p["ratings"]), int(p["epoch"]),
        int(p["issuedAt"]), int(p["expiresAt"]),
    ]))


@app.post("/api/credentials")
def issue_credential(body: CredentialReq):
    a, c = addr(body.subject), ctx(body.context)
    s = S.scoring.live()["scores"].get((a, c))
    sd = score_dict(s, c, a)
    latest = S.db.one("SELECT epoch FROM epochs ORDER BY epoch DESC LIMIT 1")
    now = int(time.time())
    payload = {
        "version": "chaintrust-score-credential/1",
        "engine": S.chain.engine.address,
        "chainId": S.chain.chain_id,
        "subject": a,
        "context": c,
        "contextLabel": context_label(c),
        "mean": int(round(sd["mean"] * 1e6)),
        "lower": int(round(sd["lower"] * 1e6)),
        "confidence": int(round(sd["confidence"] * 1e6)),
        "ratings": sd["ratings"],
        "epoch": latest["epoch"] if latest else 0,
        "issuedAt": now,
        "expiresAt": now + max(1, min(body.validDays, 365)) * 86400,
        "scale": 1_000_000,
    }
    h = credential_hash(payload)
    cred = {"payload": payload, "id": Web3.to_hex(h), "issuer": S.chain.account.address,
            "signature": S.chain.sign_digest(h)}
    S.db.execute("INSERT OR REPLACE INTO credentials VALUES (?,?,?,?,?)", (cred["id"], a, c, json.dumps(cred), now))
    return cred


@app.get("/api/credentials")
def list_credentials(subject: Optional[str] = None):
    rows = S.db.all("SELECT body FROM credentials ORDER BY created_at DESC")
    out = [json.loads(r["body"]) for r in rows]
    if subject:
        out = [c for c in out if c["payload"]["subject"].lower() == subject.lower()]
    for c in out:
        c["revoked"] = bool(S.chain.engine.functions.isCredentialRevoked(bytes.fromhex(c["id"][2:])).call())
    return out


class VerifyIn(BaseModel):
    credential: dict


@app.post("/api/credentials/verify")
def verify_credential(body: VerifyIn):
    cred = body.credential
    try:
        p = cred["payload"]
        h = credential_hash(p)
        recovered = Account._recover_hash(Web3.keccak(b"\x19Ethereum Signed Message:\n32" + h), signature=cred["signature"])
    except Exception as e:
        raise HTTPException(400, f"malformed credential: {e}")
    revoked = bool(S.chain.engine.functions.isCredentialRevoked(h).call()) if p.get("chainId") == S.chain.chain_id else None
    return {
        "id": Web3.to_hex(h),
        "idMatches": Web3.to_hex(h).lower() == str(cred.get("id", "")).lower(),
        "signer": recovered,
        "signatureValid": recovered.lower() == str(cred.get("issuer", "")).lower(),
        "trustedIssuer": recovered.lower() == S.chain.account.address.lower(),
        "expired": time.time() > int(p["expiresAt"]),
        "revoked": revoked,
    }


@app.post("/api/admin/credentials/{cred_id}/revoke", dependencies=[Depends(require_admin)])
def revoke_credential(cred_id: str):
    tx = S.chain.send(S.chain.engine.functions.revokeCredential(bytes.fromhex(cred_id.removeprefix("0x"))))
    return {"tx": tx}


# ---------------------------------------------------------------------------
# Epochs / Merkle roots
# ---------------------------------------------------------------------------


@app.get("/api/epochs")
def epochs():
    return S.db.all("SELECT epoch, root, last_block, computed_at, tx FROM epochs ORDER BY epoch DESC")


@app.get("/api/epochs/{epoch}")
def epoch_detail(epoch: int):
    row = S.db.one("SELECT snapshot, tx FROM epochs WHERE epoch = ?", (epoch,))
    if not row:
        raise HTTPException(404, "unknown epoch")
    snap = json.loads(row["snapshot"])
    snap["tx"] = row["tx"]
    return snap


@app.get("/api/epochs/{epoch}/verify")
def epoch_verify(epoch: int):
    try:
        return S.scoring.verify_epoch(epoch)
    except KeyError:
        raise HTTPException(404, "unknown epoch")


@app.get("/api/proof")
def proof(subject: str, context: str = "food-vendor", epoch: Optional[int] = None):
    a, c = addr(subject), ctx(context)
    row = (S.db.one("SELECT snapshot FROM epochs WHERE epoch = ?", (epoch,)) if epoch
           else S.db.one("SELECT snapshot FROM epochs ORDER BY epoch DESC LIMIT 1"))
    if not row:
        raise HTTPException(404, "no anchored epoch yet")
    snap = json.loads(row["snapshot"])
    rows = snap["scores"]
    leaf_row = next((r for r in rows if r["subject"] == a and r["context"] == c), None)
    if not leaf_row:
        raise HTTPException(404, "subject has no score in that epoch")
    root, levels, _ = merkle_for(rows)
    leaf = merkle.leaf_hash(leaf_row)
    pr = merkle.proof(levels, leaf)
    return {
        "epoch": snap["epoch"], "root": snap["root"], "leaf": Web3.to_hex(leaf), "proof": pr,
        "values": {"subject": a, "context": c, "mean": merkle.leaf_values(leaf_row)[2],
                   "lower": merkle.leaf_values(leaf_row)[3], "confidence": merkle.leaf_values(leaf_row)[4],
                   "ratings": leaf_row["ratings"]},
        "valid": merkle.verify(root, leaf, pr) and Web3.to_hex(root) == snap["root"],
    }


@app.post("/api/admin/anchor", dependencies=[Depends(require_admin)])
def anchor_now():
    S.indexer.sync_once()
    res = S.scoring.anchor(force=True)
    if res is None:
        raise HTTPException(400, "no rating evidence on chain yet")
    return res


# ---------------------------------------------------------------------------
# Detector (graduated accountability)
# ---------------------------------------------------------------------------


@app.get("/api/detector")
def detector():
    live = S.scoring.live()
    confirmed = S.scoring.confirmed()
    out = []
    for j, rep in sorted(live["risk"].items(), key=lambda kv: -kv[1].risk):
        d = rep.to_dict()
        if j in confirmed:
            d["state"] = "D"
        d["credibility"] = live["credibility"].get(j)
        out.append(d)
    return {"enabled": config.DETECTOR_ENABLED, "accounts": out}


class ConfirmIn(BaseModel):
    address: str
    note: str = ""


@app.post("/api/admin/confirm", dependencies=[Depends(require_admin)])
def confirm(body: ConfirmIn):
    S.db.execute("INSERT OR REPLACE INTO confirmed_accounts VALUES (?,?,?)", (addr(body.address), body.note, int(time.time())))
    S.scoring.invalidate()
    return {"ok": True}


@app.delete("/api/admin/confirm/{address}", dependencies=[Depends(require_admin)])
def unconfirm(address: str):
    S.db.execute("DELETE FROM confirmed_accounts WHERE address = ?", (addr(address),))
    S.scoring.invalidate()
    return {"ok": True}


@app.post("/api/admin/revoke-identity/{address}", dependencies=[Depends(require_admin)])
def revoke_identity(address: str):
    a = addr(address)
    if a not in S.scoring.confirmed():
        raise HTTPException(400, "only state-D (confirmed) accounts can be revoked")
    if S.chain.identity.functions.owner().call().lower() != S.chain.account.address.lower():
        raise HTTPException(400, "backend key is not the IdentityRegistry owner")
    return {"tx": S.chain.send(S.chain.identity.functions.revoke(a))}


# ---------------------------------------------------------------------------
# Dev helpers (local chain only)
# ---------------------------------------------------------------------------


class AddressIn(BaseModel):
    address: str


@app.post("/api/dev/faucet", dependencies=[Depends(require_local)])
def faucet(body: AddressIn):
    a = addr(body.address)
    S.chain.w3.provider.make_request("hardhat_setBalance", [a, hex(100 * 10**18)])
    return {"ok": True, "balanceEth": S.chain.w3.eth.get_balance(a) / 1e18}


class AdvanceIn(BaseModel):
    seconds: int


@app.post("/api/dev/advance-time", dependencies=[Depends(require_local)])
def advance_time(body: AdvanceIn):
    secs = max(1, min(body.seconds, 3650 * 86400))
    S.chain.w3.provider.make_request("evm_increaseTime", [secs])
    S.chain.w3.provider.make_request("evm_mine", [])
    S.scoring.invalidate()
    return {"chainTime": S.chain.latest_timestamp()}


# ---------------------------------------------------------------------------
# Attack simulator
# ---------------------------------------------------------------------------


@app.get("/api/simulator/results")
def sim_results():
    if not config.SIM_RESULTS.exists():
        raise HTTPException(404, "no results yet; POST /api/simulator/run")
    return json.loads(config.SIM_RESULTS.read_text())


@app.get("/api/simulator/status")
def sim_status():
    return S.sim_status


class SimIn(BaseModel):
    seeds: int = 30


@app.post("/api/simulator/run")
def sim_run(body: SimIn):
    if S.sim_status["running"]:
        raise HTTPException(409, "already running")
    seeds = max(2, min(body.seeds, 60))

    def work():
        S.sim_status.update(running=True, message="starting", started=time.time(), finished=None)
        try:
            res = simulator.run_all(seeds, progress=lambda m: S.sim_status.update(message=m))
            config.SIM_RESULTS.parent.mkdir(parents=True, exist_ok=True)
            config.SIM_RESULTS.write_text(json.dumps(res, indent=2))
            S.sim_status.update(message="done")
        except Exception as e:
            S.sim_status.update(message=f"error: {e}")
        finally:
            S.sim_status.update(running=False, finished=time.time())

    threading.Thread(target=work, daemon=True).start()
    return S.sim_status


# ---------------------------------------------------------------------------
# Serve the built frontend (single-port deployment)
# ---------------------------------------------------------------------------

if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = config.FRONTEND_DIST / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(config.FRONTEND_DIST / "index.html")

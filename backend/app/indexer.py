"""Polls contract logs and stores decoded events in SQLite."""

from __future__ import annotations

import json
import threading
import time
import traceback

from web3 import Web3

from . import config
from .chain import Chain
from .db import DB


def _jsonable(v):
    if isinstance(v, (bytes, bytearray)):
        return Web3.to_hex(v)
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, str) and Web3.is_address(v) and v.startswith("0x") and len(v) == 42:
        return Web3.to_checksum_address(v)
    return v


class Indexer:
    def __init__(self, chain: Chain, db: DB):
        self.chain = chain
        self.db = db
        self.topics = {}
        for cname, contract in chain.contracts.items():
            for item in contract.abi:
                if item.get("type") != "event":
                    continue
                ev = contract.events[item["name"]]
                sig = f"{item['name']}({','.join(i['type'] for i in item['inputs'])})"
                self.topics[(contract.address.lower(), Web3.keccak(text=sig))] = (cname, ev)
        self.addresses = [c.address for c in chain.contracts.values()]
        self.listeners = []
        self.last_error = None
        self._stop = threading.Event()
        self._prepare()

    def _prepare(self):
        if self.db.get_meta("deployment_id") != self.chain.deployment_id:
            self.db.reset_chain_data()
            self.db.set_meta("deployment_id", self.chain.deployment_id)
            self.db.set_meta("last_block", int(self.chain.deployment.get("deployBlock", 0)) - 1)

    @property
    def last_block(self) -> int:
        return int(self.db.get_meta("last_block", "-1"))

    def sync_once(self) -> int:
        w3 = self.chain.w3
        if not w3.eth.get_code(self.chain.engine.address):
            raise RuntimeError("No contract code at the deployed ReputationEngine address. "
                               "Was the chain restarted? Re-run the deploy script.")
        head = w3.eth.block_number
        start = self.last_block + 1
        if head < self.last_block:  # local chain restarted
            self.db.reset_chain_data()
            self._prepare()
            start = self.last_block + 1
        new = 0
        while start <= head:
            end = min(head, start + config.LOG_CHUNK - 1)
            logs = w3.eth.get_logs({"address": self.addresses, "fromBlock": start, "toBlock": end})
            rows = []
            ts_cache = {}
            for log in logs:
                key = (log["address"].lower(), bytes(log["topics"][0]))
                if key not in self.topics:
                    continue
                cname, ev = self.topics[key]
                decoded = ev().process_log(log)
                bn = log["blockNumber"]
                if bn not in ts_cache:
                    ts_cache[bn] = int(w3.eth.get_block(bn)["timestamp"])
                args = {k: _jsonable(v) for k, v in decoded["args"].items()}
                rows.append((bn, log["logIndex"], Web3.to_hex(log["transactionHash"]), cname,
                             decoded["event"], json.dumps(args), ts_cache[bn]))
            if rows:
                self.db.executemany("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?)", rows)
                new += len(rows)
            self.db.set_meta("last_block", end)
            start = end + 1
        if new:
            for fn in self.listeners:
                try:
                    fn()
                except Exception:
                    traceback.print_exc()
        return new

    def run(self):
        while not self._stop.is_set():
            try:
                self.sync_once()
                self.last_error = None
            except Exception as e:  # keep polling; surface the error in /api/status
                self.last_error = str(e)
            self._stop.wait(config.POLL_SECONDS)

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="indexer").start()

    def stop(self):
        self._stop.set()

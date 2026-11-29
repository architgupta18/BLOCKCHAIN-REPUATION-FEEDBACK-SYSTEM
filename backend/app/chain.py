"""Web3 access: deployment, contracts, and the backend service key.

The backend key plays four roles (all set at deploy time): attestor of
one-time interaction tokens, identity-credential issuer, score-root
anchorer and credential revoker.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

from . import config


class Chain:
    def __init__(self):
        self.w3 = Web3(Web3.HTTPProvider(config.RPC_URL, request_kwargs={"timeout": 30}))
        self.chain_id = self.w3.eth.chain_id
        path = Path(config.DEPLOYMENT_FILE) if config.DEPLOYMENT_FILE else config.ROOT / "deployments" / f"{self.chain_id}.json"
        if not path.exists():
            raise RuntimeError(f"No deployment file at {path}. Deploy the contracts first (see README).")
        self.deployment = json.loads(path.read_text())
        if int(self.deployment["chainId"]) != self.chain_id:
            raise RuntimeError(f"Deployment is for chain {self.deployment['chainId']} but RPC is chain {self.chain_id}")
        c = self.deployment["contracts"]
        self.contracts = {
            name: self.w3.eth.contract(address=Web3.to_checksum_address(info["address"]), abi=info["abi"])
            for name, info in c.items()
        }
        self.engine = self.contracts["ReputationEngine"]
        self.identity = self.contracts["IdentityRegistry"]
        self.stake = self.contracts["StakeRegistry"]

        key = config.BACKEND_PRIVATE_KEY
        if not key and self.chain_id == config.LOCAL_CHAIN_ID:
            key = config.HARDHAT_KEY_0
        if not key:
            raise RuntimeError("BACKEND_PRIVATE_KEY is required on non-local chains")
        self.account = Account.from_key(key)
        if self.account.address.lower() != self.deployment["backend"].lower():
            print(f"WARNING: backend key {self.account.address} is not the deployed backend "
                  f"{self.deployment['backend']}; token/credential signatures will be rejected on chain.")
        self.tx_lock = threading.Lock()

    @property
    def is_local(self) -> bool:
        return self.chain_id == config.LOCAL_CHAIN_ID

    @property
    def deployment_id(self) -> str:
        return f"{self.chain_id}:{self.engine.address}:{self.deployment['deployedAt']}"

    # -- signing ---------------------------------------------------------

    def sign_digest(self, digest: bytes) -> str:
        """EIP-191 personal-sign over a 32-byte digest (what the contracts
        check with toEthSignedMessageHash().recover)."""
        signed = self.account.sign_message(encode_defunct(primitive=digest))
        return "0x" + signed.signature.hex().removeprefix("0x")

    @staticmethod
    def recover_text(message: str, signature: str) -> str:
        return Account.recover_message(encode_defunct(text=message), signature=signature)

    # -- transactions ----------------------------------------------------

    def send(self, fn) -> str:
        with self.tx_lock:
            gas = int(fn.estimate_gas({"from": self.account.address}) * 1.25)
            tx = fn.build_transaction({
                "from": self.account.address,
                "gas": gas,
                "nonce": self.w3.eth.get_transaction_count(self.account.address, "pending"),
                "chainId": self.chain_id,
            })
            signed = self.account.sign_transaction(tx)
            h = self.w3.eth.send_raw_transaction(signed.raw_transaction)
            receipt = self.w3.eth.wait_for_transaction_receipt(h, timeout=180)
            if receipt.status != 1:
                raise RuntimeError(f"transaction {h.hex()} reverted")
            return "0x" + h.hex().removeprefix("0x")

    def latest_timestamp(self) -> int:
        return int(self.w3.eth.get_block("latest")["timestamp"])


def context_hash(label: str) -> str:
    return Web3.to_hex(Web3.keccak(text=label))


CONTEXT_LABELS = {context_hash(k): k for k in config.CONTEXTS}


def context_label(h: str) -> str:
    return CONTEXT_LABELS.get(h.lower(), CONTEXT_LABELS.get(h, h))


def checksum(addr: str) -> str:
    return Web3.to_checksum_address(addr)


_chain: Optional[Chain] = None


def get_chain() -> Chain:
    global _chain
    if _chain is None:
        _chain = Chain()
    return _chain

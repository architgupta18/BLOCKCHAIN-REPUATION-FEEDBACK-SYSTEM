"""Merkle tree over per-context scores.

Leaves follow OpenZeppelin's StandardMerkleTree convention
(keccak256(bytes.concat(keccak256(abi.encode(...))))) and internal nodes
hash sorted pairs, so proofs verify with OpenZeppelin MerkleProof.verify.
A holder can disclose one context's score with a proof (selective
disclosure, paper Section IV-E) without revealing the others.
"""

from __future__ import annotations

from typing import List, Tuple

from eth_abi import encode
from web3 import Web3

LEAF_TYPES = ["address", "bytes32", "uint256", "uint256", "uint256", "uint256"]
SCALE = 1_000_000


def leaf_values(s: dict) -> list:
    return [
        Web3.to_checksum_address(s["subject"]),
        bytes.fromhex(s["context"].removeprefix("0x")),
        int(round(s["mean"] * SCALE)),
        int(round(s["lower"] * SCALE)),
        int(round(s["confidence"] * SCALE)),
        int(s["ratings"]),
    ]


def leaf_hash(s: dict) -> bytes:
    return Web3.keccak(Web3.keccak(encode(LEAF_TYPES, leaf_values(s))))


def _pair(a: bytes, b: bytes) -> bytes:
    return Web3.keccak(a + b) if a < b else Web3.keccak(b + a)


def build(leaves: List[bytes]) -> Tuple[bytes, List[List[bytes]]]:
    """Returns (root, levels). Leaves are sorted for determinism."""
    if not leaves:
        return b"\x00" * 32, [[]]
    level = sorted(leaves)
    levels = [level]
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            nxt.append(_pair(level[i], level[i + 1]) if i + 1 < len(level) else level[i])
        level = nxt
        levels.append(level)
    return level[0], levels


def proof(levels: List[List[bytes]], leaf: bytes) -> List[str]:
    idx = levels[0].index(leaf)
    out = []
    for level in levels[:-1]:
        sib = idx ^ 1
        if sib < len(level):
            out.append(Web3.to_hex(level[sib]))
        idx //= 2
    return out


def verify(root: bytes, leaf: bytes, proof_hex: List[str]) -> bool:
    h = leaf
    for p in proof_hex:
        h = _pair(h, bytes.fromhex(p.removeprefix("0x")))
    return h == root

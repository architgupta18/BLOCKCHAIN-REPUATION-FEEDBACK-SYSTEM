"""End-to-end test against a running local stack (Hardhat node + deployed
contracts + backend on :8000). Acts as three real users with Hardhat test
accounts and exercises every feature through the chain and the API.

    python backend/tests/e2e.py
"""

import json
import os
import secrets
import sys
import time

import httpx
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

API = os.getenv("API", "http://localhost:8000")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
dep = json.load(open(os.path.join(ROOT, "deployments", "31337.json")))
w3 = Web3(Web3.HTTPProvider(os.getenv("RPC_URL", "http://127.0.0.1:8545")))
C = {k: w3.eth.contract(address=v["address"], abi=v["abi"]) for k, v in dep["contracts"].items()}
Account.enable_unaudited_hdwallet_features()
MN = "test test test test test test test test test test test junk"
acct = lambda i: Account.from_mnemonic(MN, account_path=f"m/44'/60'/0'/0/{i}")
http = httpx.Client(base_url=API, timeout=60)
CTX_LABEL = "food-vendor"
CTX = Web3.keccak(text=CTX_LABEL)
passed = 0


def check(cond, msg):
    global passed
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    passed += 1
    print("ok  ", msg)


def send(a, fn, value=0):
    gas = int(fn.estimate_gas({"from": a.address, "value": value}) * 1.25)  # same buffer as the frontend
    tx = fn.build_transaction({"from": a.address, "nonce": w3.eth.get_transaction_count(a.address), "value": value, "gas": gas})
    h = w3.eth.send_raw_transaction(a.sign_transaction(tx).raw_transaction)
    r = w3.eth.wait_for_transaction_receipt(h)
    assert r.status == 1, "tx reverted"
    return r


def signed(a, title, **fields):
    fields["timestamp"] = int(time.time())
    fields["nonce"] = secrets.token_hex(8)
    msg = title + "\n" + "\n".join(f"{k}: {v}" for k, v in fields.items())
    return msg, "0x" + a.sign_message(encode_defunct(text=msg)).signature.hex().removeprefix("0x")


def wait_indexed():
    target = w3.eth.block_number
    for _ in range(50):
        if http.get("/api/status").json()["indexedBlock"] >= target:
            return
        time.sleep(0.3)
    raise RuntimeError("indexer did not catch up")


def commit(a, subject, stars):
    salt = secrets.token_bytes(32)
    h = Web3.solidity_keccak(["address", "bytes32", "address", "uint256", "bytes32"], [subject, CTX, a.address, stars, salt])
    send(a, C["ReputationEngine"].functions.commitRating(subject, CTX, h))
    return salt


def main():
    providers = http.get("/api/providers").json()
    check(len(providers) == 5, "five demo vendors are listed")
    vendor = providers[0]["address"]
    A, B, Cc, D = acct(2), acct(3), acct(4), acct(5)

    # --- identities -------------------------------------------------------
    send(A, C["StakeRegistry"].functions.deposit(), value=Web3.to_wei(0.05, "ether"))
    send(A, C["IdentityRegistry"].functions.registerWithStake())
    msg, sig = signed(B, "ChainTrust: request identity credential", address=B.address, email="b@iilm.edu")
    cred = http.post("/api/identity/credential", json={"address": B.address, "email": "b@iilm.edu", "message": msg, "signature": sig}).json()
    send(B, C["IdentityRegistry"].functions.registerWithCredential(cred["expiry"], cred["signature"]))
    send(Cc, C["StakeRegistry"].functions.deposit(), value=Web3.to_wei(0.01, "ether"))
    send(Cc, C["IdentityRegistry"].functions.registerWithStake())
    check(C["IdentityRegistry"].functions.statusOf(B.address).call() == 2, "credential-backed registration via issuer works")
    r = http.post("/api/identity/credential", json={"address": B.address, "email": "b@iilm.edu", "message": msg, "signature": sig})
    check(r.status_code == 400, "a signed request cannot be replayed")

    # --- interaction tokens + commit-reveal --------------------------------
    tokens = {}
    for a in (A, B):
        msg, sig = signed(a, "ChainTrust: request interaction token", rater=a.address, subject=vendor, context=CTX_LABEL)
        t = http.post("/api/interactions", json={"rater": a.address, "subject": vendor, "context": CTX_LABEL, "message": msg, "signature": sig})
        check(t.status_code == 200, f"attestor issues an interaction token to {a.address[:8]}")
        tokens[a.address] = t.json()
    msg, sig = signed(A, "ChainTrust: request interaction token", rater=A.address, subject=vendor, context=CTX_LABEL)
    dup = http.post("/api/interactions", json={"rater": A.address, "subject": vendor, "context": CTX_LABEL, "message": msg, "signature": sig})
    check(dup.status_code == 409, "a second unused token for the same vendor is refused")

    salts = {A.address: commit(A, vendor, 5), B.address: commit(B, vendor, 4), Cc.address: commit(Cc, vendor, 1)}
    try:
        send(A, C["ReputationEngine"].functions.revealRating(vendor, CTX, 5, salts[A.address]))
        check(False, "reveal before window should fail")
    except Exception:
        check(True, "reveal is blocked during the commit window")
    http.post("/api/dev/advance-time", json={"seconds": 31})
    for a, stars in ((A, 5), (B, 4)):
        t = tokens[a.address]
        send(a, C["ReputationEngine"].functions.revealRatingWithToken(
            vendor, CTX, stars, salts[a.address], bytes.fromhex(t["tokenId"][2:]), t["signature"]))
    send(Cc, C["ReputationEngine"].functions.revealRating(vendor, CTX, 1, salts[Cc.address]))
    check(True, "verified and unverified reveals accepted on chain")
    wait_indexed()

    d = http.get(f"/api/subjects/{vendor}", params={"context": CTX_LABEL}).json()
    rs = {x["rater"]: x for x in d["ratings"]}
    check(len(rs) == 3 and rs[A.address]["verified"] and not rs[Cc.address]["verified"], "engine sees 2 verified + 1 unverified rating")
    check(rs[Cc.address]["factors"]["V"] == 0.2 and rs[A.address]["factors"]["V"] == 1.0, "verification factor V applied")
    check(abs(rs[B.address]["factors"]["S"] - 0.7) < 1e-9, "credential-only assurance S = 0.7")
    check(0.5 < d["score"]["mean"] < 1 and d["score"]["lower"] < d["score"]["mean"], f"score mean {d['score']['mean']:.3f} > lower bound {d['score']['lower']:.3f}")
    check(d["onChainQuickScore"] is not None, f"on-chain quick score readable ({d['onChainQuickScore']})")
    me = http.get(f"/api/raters/{A.address}").json()
    check(me["status"] == "StakeBacked" and me["tokens"][0]["used"], "rater profile shows status and used token")

    # --- epochs, verification by recomputation, Merkle proof -------------
    ep = http.post("/api/admin/anchor").json()
    check(ep["epoch"] == 1, "score root anchored on chain for epoch 1")
    v = http.get("/api/epochs/1/verify").json()
    check(v["match"], "replaying the event log reproduces the on-chain root")
    pr = http.get("/api/proof", params={"subject": vendor, "context": CTX_LABEL}).json()
    check(pr["valid"], "Merkle inclusion proof for the vendor verifies")

    # --- portable credential + revocation -------------------------------
    pc = http.post("/api/credentials", json={"subject": vendor, "context": CTX_LABEL}).json()
    vr = http.post("/api/credentials/verify", json={"credential": pc}).json()
    check(vr["signatureValid"] and vr["trustedIssuer"] and not vr["revoked"], "portable score credential verifies")
    tampered = json.loads(json.dumps(pc))
    tampered["payload"]["mean"] = 999999
    vt = http.post("/api/credentials/verify", json={"credential": tampered}).json()
    check(not vt["signatureValid"], "tampered credential is rejected")
    http.post(f"/api/admin/credentials/{pc['id']}/revoke")
    vr2 = http.post("/api/credentials/verify", json={"credential": pc}).json()
    check(vr2["revoked"], "revoked credential is reported as revoked")

    # --- decay toward the prior -----------------------------------------
    before = d["score"]["mean"]
    http.post("/api/dev/advance-time", json={"seconds": 400 * 86400})
    time.sleep(0.5)
    d2 = http.get(f"/api/subjects/{vendor}", params={"context": CTX_LABEL}).json()
    check(0.5 <= d2["score"]["mean"] < before, f"after 400 idle days score drifts toward 0.5 ({before:.3f} -> {d2['score']['mean']:.3f})")
    check(d2["onChainQuickScore"] >= 0.5, "on-chain quick score also decays toward the prior, not zero")

    # --- misc -------------------------------------------------------------
    f = http.post("/api/dev/faucet", json={"address": D.address}).json()
    check(f["balanceEth"] == 100, "dev faucet funds a wallet")
    check(len(http.get("/api/detector").json()["accounts"]) == 3, "detector reports risk for each rater")
    sim = http.get("/api/simulator/results")
    check(sim.status_code == 200 and "sybil" in sim.json(), "simulator results served")
    print(f"\nALL {passed} CHECKS PASSED")


if __name__ == "__main__":
    main()

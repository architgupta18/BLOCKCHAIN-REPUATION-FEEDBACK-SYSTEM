# ChainTrust: Blockchain-Based Decentralized Trust and Reputation System

A working implementation of the IEEE paper *"Blockchain-Based Decentralized
Trust and Reputation System with Sybil Resistance and Rater Privacy"*
(IILM University, B.Tech CSE).

**Team:** Archit Gupta, Ayush Kumar, Sahitya Mishra, Keshav Khandelwal
**Guide:** Ankita Maurya

The demo is a street-food vendor directory. Buyers rate vendors, and the
system decides how much each rating should count.

---

## Run it

You need Node.js 18+ and Python 3.10+.

```bash
npm install
npm run dev          # or: ./scripts/dev.sh
```

Open **http://localhost:8000** once it prints `Ready`. The script:

1. starts a local Hardhat chain on `127.0.0.1:8545`,
2. deploys the contracts with a 30-second commit window,
3. seeds 5 vendors, 24 honest buyers, about 180 ratings and 5 fake accounts that pump one vendor,
4. builds the web app,
5. starts the API, indexer and auto-anchoring service on `:8000`.

Use `npm run dev:empty` to start with no demo data. Press Ctrl+C to stop
everything. Logs go to `.run/`.

If the Solidity compiler download is blocked on your network, run
`USE_SOLCJS=1 npm run dev` to use the bundled JavaScript compiler.

### Wallets

- **No setup:** click *Connect wallet* and choose *Buyer 1–8*. These are
  funded Hardhat test accounts, and transactions are signed for you.
- **MetaMask:** add a network with RPC `http://127.0.0.1:8545`, chain ID
  `31337` and currency `ETH`. Then use *My identity → Get test ETH* to fund
  your own address. The app asks MetaMask to switch networks for you.

### Try the main flow

1. **My identity:** stake test ETH, or register with an email credential.
2. **Vendors:** open a vendor and choose *I ordered from this vendor*. The
   backend signs a one-time order token.
3. Pick stars and choose *Seal verified rating*. Only a hash goes on chain.
4. After 30 seconds (or *Skip the wait* on the local chain), choose *Reveal*.
5. Watch the score's Beta curve and lower bound update. The *Every rating*
   table shows how much each rating counted and why.
6. **Verify** replays every on-chain event, recomputes the scores and checks
   the result against the Merkle root anchored on chain.
7. **Attack lab** shows simulator results. **Watchlist** shows the
   collusion and Sybil detector's risk levels.

---

## What's in the repo

| Part | Where | What it does |
|---|---|---|
| Smart contracts | `contracts/` | Stake and credential identity, commit-reveal ratings, attestor-signed interaction tokens, Merkle score-root anchoring, credential revocation, on-chain running score |
| Scoring engine | `engine/` | The paper's model (Beta posterior, lower bound, lagged leave-one-out credibility, capped assurance, asymmetric decay, unverified cap, repeat damping), 4 baselines, attack simulator, exact Wilcoxon test, graph detector |
| Backend | `backend/` | FastAPI app: event indexer (SQLite), score computation, epoch anchoring, order-token attestor, credential issuer and verifier, admin and detector endpoints |
| Web app | `frontend/` | React + Vite + ethers v6: vendors, rating flow, identity, verification, attack lab, watchlist |
| Scripts | `scripts/` | `deploy.js`, `seed-demo.js`, `dev.sh`, offline credential issue/verify |

### How a rating's weight is computed

```
w = V · T · C · S · (1 − A) · k^(−1/2)
```

- **V**: 1.0 if the order token was verified, 0.2 if not.
- **T**: freshness. Negative evidence decays 3× slower than positive.
- **C**: rater credibility, from lagged leave-one-out agreement.
- **S**: identity assurance, which grows with stake but is capped.
- **A**: anomaly risk from the detector.
- **k**: the number of times this rater has rated this vendor.

Scores are a Beta posterior. Vendors are ranked by the 10th-percentile lower
bound, so a few glowing reviews can't beat a long track record.

### Trust model

- The contracts are the source of truth for every rating event.
- The backend computes scores off chain. It anchors a Merkle root of all
  scores each epoch, so anyone can replay the events and check the result
  (the *Verify* page does this in the browser).
- The detector only flags accounts. Only a human-confirmed risk level D can
  lead to revoking an identity.

---

## Tests

```bash
npx hardhat test                          # 51 contract tests
cd engine && python3 -m pytest -q         # 18 engine tests
# with the stack running (npm run dev:empty):
python3 backend/tests/e2e.py              # 25 end-to-end checks
```

Re-run the simulator (30 seeds, about 25 s):

```bash
npm run simulate
```

### Results from this implementation (30 seeds)

Error in the target vendor's score caused by the attack (lower is better):

| Attack | Simple avg. | Stake-weighted | Proposed (mean) | Proposed (LB) |
|---|---|---|---|---|
| 10 Sybils | 0.282 | 0.168 | 0.018 | 0.014 |
| 30 Sybils | 0.493 | 0.334 | 0.052 | 0.043 |
| 100 Sybils | 0.671 | 0.541 | 0.144 | 0.132 |
| Collusion ring of 10 | 0.252 | 0.127 | 0.014 | 0.011 |
| 1000 unverified Sybils | 0.781 | 0.745 | 0.176 | 0.163 |

All differences against the proposed method give p < 1e-8 (exact Wilcoxon
signed-rank test). The trade-off is a higher clean error: 0.046 against
0.017 for a simple average.

> These numbers come from the rebuilt engine and do not exactly match
> Table III in the paper (for example, 30 Sybils gives 0.052 here). Re-run
> `npm run simulate` and use those numbers if you update the paper.

---

## Deploying to Sepolia

1. Create a **new, throwaway** MetaMask account for deploying. Never use a
   wallet that holds real funds.
2. Get Sepolia test ETH from a faucet (Google Cloud Web3, Alchemy or
   sepoliafaucet.com).
3. `cp .env.example .env` and fill in `SEPOLIA_RPC_URL` and `PRIVATE_KEY`.
   Keep `.env` on your machine only. It is git-ignored. Never paste a key
   into a chat, an issue or a commit.
4. Deploy with a small stake:

   ```bash
   MIN_STAKE_ETH=0.001 npm run deploy:sepolia
   ```

   This writes `deployments/11155111.json`.
5. Run the backend against it. In `backend/.env`, set `RPC_URL`,
   `BACKEND_PRIVATE_KEY` (the deployer key, or the `BACKEND_ADDRESS` key)
   and a random `ADMIN_TOKEN`. Then:

   ```bash
   cd frontend && npx vite build && cd ../backend
   python3 -m uvicorn app.main:app --port 8000
   ```

Users connect with MetaMask on Sepolia. The faucet and *Skip the wait*
buttons only appear on the local chain.

---

## Known gaps

- **ZK private reveal:** the contract path and verifier interface exist,
  but there is no real circuit. Tests use a mock verifier. See
  [`docs/zk-proof-status.md`](docs/zk-proof-status.md).
- **Centralized roles:** the attestor, anchorer and credential issuer are
  each a single key held by the backend. There is no multisig and no
  upgradeability.
- **Indexer:** SQLite polling is fine for a demo but not for large-scale use.

More in [`docs/future-work.md`](docs/future-work.md).

## License

MIT

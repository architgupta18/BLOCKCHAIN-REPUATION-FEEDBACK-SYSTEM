# Known gaps and future work

This file lists what the paper describes, or what a production deployment
would need, that this implementation does not yet provide. The ZK component
is covered separately in `docs/zk-proof-status.md`.

## Now implemented (previously listed here)

- **Graph-based Sybil monitoring:** `engine/chaintrust_engine/detector.py`
  scores reciprocal rating, unverified share, cohort timing, bursts and
  target overlap, and assigns risk levels A–D. The backend serves it at
  `/api/detector`, and the web app shows it on the *Watchlist* page. Only a
  human-confirmed level D can lead to `IdentityRegistry.revoke()`.
- **Reputation-weighted influence:** each rating is weighted by rater
  credibility, verification, freshness, identity assurance, anomaly risk and
  repeat damping (the paper's weight formula). This happens off chain in the
  engine, and results are anchored on chain as Merkle roots.
- **Full-stack application:** a FastAPI backend with an SQLite indexer, and
  a React + Vite + ethers frontend. These replace the report's planned
  Express/Postgres layer.

## Still open

### Slashed-stake destination
`StakeRegistry.slash()` reduces the user's recorded balance, but the ETH
stays in the contract. There is no treasury, reporter reward or burn
mechanism yet.

### EIP-712 typed-data signing
Credentials and interaction tokens use EIP-191 signatures. EIP-712 would let
wallets show a readable signing prompt.

### Governance and key management
The owner, attestor, anchorer and credential issuer are single keys. A
multisig or timelock, key rotation procedures and upgradeable proxies would
be needed before any real-value deployment.

### Scalable indexing
The backend polls `eth_getLogs` into SQLite. A production deployment would
use a dedicated indexer (for example, The Graph) and Postgres.

### Decentralized attestation
Interaction tokens are signed by one platform attestor. Supporting several
independent attestors (vendors' POS systems, delivery partners) would remove
this single point of trust.

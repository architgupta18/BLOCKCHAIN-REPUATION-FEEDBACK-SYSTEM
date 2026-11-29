#!/usr/bin/env bash
# One command to run the whole system locally:
#   local chain -> contracts -> demo data -> API + indexer -> web app
# Usage: ./scripts/dev.sh            (with demo vendors and ratings)
#        ./scripts/dev.sh --empty    (fresh chain, no demo data)
# Open http://localhost:8000 when it says "Ready". Ctrl+C stops everything.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
SEED=1
[[ "${1:-}" == "--empty" ]] && SEED=0
export USE_SOLCJS=${USE_SOLCJS:-0}
PY=${PYTHON:-python3}
mkdir -p .run

step() { printf '\n\033[1;36m> %s\033[0m\n' "$*"; }

step "Checking dependencies"
command -v node >/dev/null || { echo "Install Node.js 18+ first"; exit 1; }
command -v "$PY" >/dev/null || { echo "Install Python 3.10+ first"; exit 1; }
[[ -d node_modules ]] || npm install
[[ -d frontend/node_modules ]] || (cd frontend && npm install)
"$PY" -c "import fastapi, web3, uvicorn" 2>/dev/null || "$PY" -m pip install -r backend/requirements.txt
"$PY" -c "import chaintrust_engine" 2>/dev/null || "$PY" -m pip install -e engine

cleanup() { echo; echo "Stopping..."; kill $(jobs -p) 2>/dev/null || true; }
trap cleanup EXIT INT TERM

step "Starting local chain on 127.0.0.1:8545"
npx hardhat node > .run/chain.log 2>&1 &
for i in $(seq 1 60); do
  curl -s -X POST -H 'content-type: application/json' \
    --data '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}' \
    http://127.0.0.1:8545 >/dev/null 2>&1 && break
  sleep 1
done

step "Deploying contracts (30 s commit window for quick demos)"
COMMIT_WINDOW_SEC=${COMMIT_WINDOW_SEC:-30} REVEAL_WINDOW_SEC=${REVEAL_WINDOW_SEC:-3600} \
  npx hardhat run scripts/deploy.js --network localhost

if [[ $SEED == 1 ]]; then
  step "Adding demo vendors, buyers and ratings"
  npx hardhat run scripts/seed-demo.js --network localhost
fi

step "Building the web app"
(cd frontend && npx vite build > "$ROOT/.run/build.log" 2>&1)

step "Starting API and indexer on :8000"
rm -f backend/chaintrust.db
(cd backend && EPOCH_SECONDS=${EPOCH_SECONDS:-60} "$PY" -m uvicorn app.main:app --port 8000 > "$ROOT/.run/api.log" 2>&1) &
for i in $(seq 1 60); do curl -s http://localhost:8000/api/status >/dev/null && break; sleep 1; done

printf '\n\033[1;32mReady: http://localhost:8000\033[0m\n'
echo "MetaMask (optional): network RPC http://127.0.0.1:8545, chain ID 31337, symbol ETH."
echo "Or pick a built-in test buyer from \"Connect wallet\". Logs are in .run/"
wait

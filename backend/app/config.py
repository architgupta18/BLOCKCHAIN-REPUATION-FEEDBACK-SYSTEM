"""Backend configuration, read from environment variables / backend/.env."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / "backend" / ".env")
load_dotenv(ROOT / ".env")

# Well-known Hardhat test key #0 (public, holds only fake ETH). Used ONLY
# when the backend is connected to a local Hardhat chain (chainId 31337).
HARDHAT_KEY_0 = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
LOCAL_CHAIN_ID = 31337

RPC_URL = os.getenv("RPC_URL", "http://127.0.0.1:8545")
DEPLOYMENT_FILE = os.getenv("DEPLOYMENT_FILE")  # default: deployments/<chainId>.json
BACKEND_PRIVATE_KEY = os.getenv("BACKEND_PRIVATE_KEY")
DB_PATH = Path(os.getenv("DB_PATH", str(ROOT / "backend" / "chaintrust.db")))
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "2"))
EPOCH_SECONDS = float(os.getenv("EPOCH_SECONDS", "120"))  # auto-anchor interval; 0 disables
LOG_CHUNK = int(os.getenv("LOG_CHUNK", "2000"))
DETECTOR_ENABLED = os.getenv("DETECTOR_ENABLED", "1") == "1"
PUBLIC_API_URL = os.getenv("PUBLIC_API_URL", "http://localhost:8000")
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").split(",")
SIM_RESULTS = ROOT / "engine" / "results" / "results.json"
FRONTEND_DIST = ROOT / "frontend" / "dist"

CONTEXTS = {
    "food-vendor": "Street food vendor",
    "marketplace-seller": "Marketplace seller",
    "freelancer": "Freelancer",
}

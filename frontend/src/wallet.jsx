import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { BrowserProvider, Contract, JsonRpcProvider, hexlify, randomBytes } from "ethers";
import { api, setChainOffset } from "./api.js";

const WalletCtx = createContext(null);
export const useWallet = () => useContext(WalletCtx);

const LOCAL_CHAIN = 31337;

export function WalletProvider({ children }) {
  const [deployment, setDeployment] = useState(null);
  const [status, setStatus] = useState(null);
  const [signer, setSigner] = useState(null);
  const [address, setAddress] = useState(null);
  const [mode, setMode] = useState(null); // "metamask" | "test"
  const [walletChain, setWalletChain] = useState(null);
  const [error, setError] = useState(null);
  const [clockOffset, setClockOffset] = useState(0); // chainTime - local time

  const refreshStatus = useCallback(async () => {
    try {
      const s = await api.get("/api/status");
      setStatus(s);
      setClockOffset(s.chainTime - Date.now() / 1000);
      setChainOffset(s.chainTime - Date.now() / 1000);
      setError(null);
      return s;
    } catch (e) {
      setError(`Can't reach the ChainTrust API (${e.message}). Is the backend running?`);
      return null;
    }
  }, []);

  useEffect(() => {
    api.get("/api/deployment").then(setDeployment).catch(() => {});
    refreshStatus();
    const t = setInterval(refreshStatus, 8000);
    return () => clearInterval(t);
  }, [refreshStatus]);

  const chainId = deployment?.chainId;

  const connectMetaMask = useCallback(async () => {
    if (!window.ethereum) {
      setError("MetaMask is not installed. Install it, or use a test account on the local chain.");
      return;
    }
    const provider = new BrowserProvider(window.ethereum);
    await provider.send("eth_requestAccounts", []);
    const hexId = "0x" + Number(chainId).toString(16);
    try {
      await provider.send("wallet_switchEthereumChain", [{ chainId: hexId }]);
    } catch (e) {
      if (chainId === LOCAL_CHAIN && status?.rpc) {
        await provider.send("wallet_addEthereumChain", [{
          chainId: hexId,
          chainName: "ChainTrust local (Hardhat)",
          rpcUrls: [status.rpc],
          nativeCurrency: { name: "Test ETH", symbol: "ETH", decimals: 18 },
        }]);
      } else {
        setError(`Switch MetaMask to chain ${chainId} to continue.`);
      }
    }
    const fresh = new BrowserProvider(window.ethereum);
    const s = await fresh.getSigner();
    setSigner(s);
    setAddress(await s.getAddress());
    setWalletChain(Number((await fresh.getNetwork()).chainId));
    setMode("metamask");
    setError(null);
  }, [chainId, status]);

  const useTestAccount = useCallback(async (index) => {
    if (!status?.rpc) return;
    const provider = new JsonRpcProvider(status.rpc, undefined, { staticNetwork: true });
    const s = await provider.getSigner(index);
    setSigner(s);
    setAddress(await s.getAddress());
    setWalletChain(LOCAL_CHAIN);
    setMode("test");
    setError(null);
  }, [status]);

  const disconnect = () => {
    setSigner(null);
    setAddress(null);
    setMode(null);
  };

  useEffect(() => {
    if (mode !== "metamask" || !window.ethereum) return;
    const onAccounts = (accs) => (accs.length ? connectMetaMask() : disconnect());
    const onChain = (id) => setWalletChain(Number(id));
    window.ethereum.on?.("accountsChanged", onAccounts);
    window.ethereum.on?.("chainChanged", onChain);
    return () => {
      window.ethereum.removeListener?.("accountsChanged", onAccounts);
      window.ethereum.removeListener?.("chainChanged", onChain);
    };
  }, [mode, connectMetaMask]);

  const contracts = useMemo(() => {
    if (!deployment) return null;
    const runner = signer || null;
    const out = {};
    for (const [name, info] of Object.entries(deployment.contracts)) {
      out[name] = new Contract(info.address, info.abi, runner);
    }
    return out;
  }, [deployment, signer]);

  /** Send a transaction with a 25% gas buffer (Hardhat's estimate can be
   *  slightly low for the signature-checking reveal). */
  const send = useCallback(async (contract, method, args = [], overrides = {}) => {
    if (!signer) throw new Error("Connect a wallet first.");
    const fn = contract.getFunction(method);
    const est = await fn.estimateGas(...args, overrides);
    const tx = await fn(...args, { ...overrides, gasLimit: (est * 125n) / 100n });
    const receipt = await tx.wait();
    refreshStatus();
    return receipt;
  }, [signer, refreshStatus]);

  /** A short text message the backend uses to check wallet ownership (free, no gas). */
  const signMessage = useCallback(async (title, fields) => {
    const all = { ...fields, timestamp: Math.floor(Date.now() / 1000), nonce: hexlify(randomBytes(8)) };
    const message = title + "\n" + Object.entries(all).map(([k, v]) => `${k}: ${v}`).join("\n");
    const signature = await signer.signMessage(message);
    return { message, signature };
  }, [signer]);

  const chainNow = () => Date.now() / 1000 + clockOffset;

  const value = {
    deployment, status, refreshStatus, error, setError,
    signer, address, mode, walletChain, wrongChain: signer && walletChain !== chainId,
    connectMetaMask, useTestAccount, disconnect,
    contracts, send, signMessage, chainNow,
    isLocal: status?.isLocal,
  };
  return <WalletCtx.Provider value={value}>{children}</WalletCtx.Provider>;
}

// ---------------------------------------------------------------------------
// Sealed (committed, not yet revealed) ratings live in this browser only:
// the salt is the secret that opens the seal.
// ---------------------------------------------------------------------------

const key = (dep, rater) => `chaintrust:${dep?.chainId}:${dep?.contracts?.ReputationEngine?.address}:${rater}`;

export function loadSealed(dep, rater) {
  try {
    return JSON.parse(localStorage.getItem(key(dep, rater)) || "[]");
  } catch {
    return [];
  }
}

export function saveSealed(dep, rater, list) {
  try {
    localStorage.setItem(key(dep, rater), JSON.stringify(list));
  } catch {
    /* storage unavailable: the user can still copy the salt shown on screen */
  }
}

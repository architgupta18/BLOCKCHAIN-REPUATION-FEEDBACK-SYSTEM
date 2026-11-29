import { useEffect, useState } from "react";
import { useWallet } from "./wallet.jsx";
import { short } from "./api.js";
import Vendors from "./pages/Vendors.jsx";
import Vendor from "./pages/Vendor.jsx";
import Me from "./pages/Me.jsx";
import Verify from "./pages/Verify.jsx";
import Lab from "./pages/Lab.jsx";
import Watchlist from "./pages/Watchlist.jsx";
import AddVendor from "./pages/AddVendor.jsx";

function useRoute() {
  const [hash, setHash] = useState(window.location.hash || "#/");
  useEffect(() => {
    const on = () => {
      setHash(window.location.hash || "#/");
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash.replace(/^#/, "").split("/").filter(Boolean);
}

const NAV = [
  ["", "Vendors"],
  ["me", "My identity"],
  ["verify", "Verify"],
  ["lab", "Attack lab"],
  ["watchlist", "Watchlist"],
];

function WalletButton() {
  const w = useWallet();
  const [open, setOpen] = useState(false);
  if (w.address) {
    return (
      <div className="wallet">
        <a className="wallet-chip" href="#/me" title={w.address}>
          <span className={`dot ${w.wrongChain ? "bad" : ""}`} aria-hidden="true" />
          {w.mode === "test" ? "Test account " : ""}
          {short(w.address)}
        </a>
        <button className="link" onClick={w.disconnect}>Disconnect</button>
      </div>
    );
  }
  return (
    <div className="wallet">
      <button className="btn" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        Connect wallet
      </button>
      {open && (
        <div className="wallet-menu" role="menu">
          <button className="btn wide" onClick={() => { setOpen(false); w.connectMetaMask().catch((e) => w.setError(e.message)); }}>
            Use MetaMask
          </button>
          {w.isLocal && (
            <>
              <p className="menu-note">Or a pre-funded account on the local test chain:</p>
              <div className="test-accounts">
                {[2, 3, 4, 5, 6, 7, 8, 9].map((i) => (
                  <button key={i} className="btn ghost" onClick={() => { setOpen(false); w.useTestAccount(i); }}>
                    Buyer {i - 1}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export default function App() {
  const route = useRoute();
  const w = useWallet();
  const [page, arg] = route;

  let content;
  if (page === "vendor" && arg) content = <Vendor address={arg} />;
  else if (page === "me") content = <Me />;
  else if (page === "verify") content = <Verify />;
  else if (page === "lab") content = <Lab />;
  else if (page === "watchlist") content = <Watchlist />;
  else if (page === "add-vendor") content = <AddVendor />;
  else content = <Vendors />;

  const current = page === "vendor" ? "" : page || "";
  const s = w.status;

  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="topbar">
        <a className="wordmark" href="#/" aria-label="ChainTrust home">
          <svg viewBox="0 0 40 24" width="34" height="20" aria-hidden="true">
            <path d="M1 23 C12 23 14 2 20 2 S28 23 39 23" />
          </svg>
          ChainTrust
        </a>
        <nav aria-label="Main">
          {NAV.map(([href, label]) => (
            <a key={href} href={`#/${href}`} aria-current={current === href ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
        <WalletButton />
      </header>
      {w.error && (
        <div className="banner error" role="alert">
          {w.error}
          <button className="link" onClick={() => w.setError(null)}>Dismiss</button>
        </div>
      )}
      {w.wrongChain && (
        <div className="banner warn" role="alert">
          Your wallet is on chain {w.walletChain}; ChainTrust is deployed on chain {w.deployment?.chainId}. Switch networks in MetaMask.
        </div>
      )}
      <main id="main">{content}</main>
      <footer className="footer">
        {s ? (
          <>
            <span>{s.isLocal ? "Local test chain" : `Chain ${s.chainId}`}</span>
            <span>Block {s.blockNumber}</span>
            <span>{s.latestEpoch ? `Scores anchored up to epoch ${s.latestEpoch.epoch}` : "No scores anchored yet"}</span>
            {s.indexerError && <span className="bad-text">Indexer: {s.indexerError}</span>}
          </>
        ) : (
          <span>Connecting to the API…</span>
        )}
      </footer>
    </>
  );
}

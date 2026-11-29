import { useEffect, useState } from "react";
import { AbiCoder, getBytes, keccak256, verifyMessage } from "ethers";
import { api, ago, short } from "../api.js";
import { useWallet } from "../wallet.jsx";

const CRED_TYPES = ["address", "uint256", "address", "bytes32", "uint256", "uint256", "uint256", "uint256", "uint256", "uint256", "uint256"];

/** Checks the issuer's signature entirely in the browser, no server trust needed. */
function checkLocally(cred) {
  const p = cred.payload;
  const hash = keccak256(AbiCoder.defaultAbiCoder().encode(CRED_TYPES, [
    p.engine, p.chainId, p.subject, p.context, p.mean, p.lower, p.confidence, p.ratings, p.epoch, p.issuedAt, p.expiresAt,
  ]));
  const signer = verifyMessage(getBytes(hash), cred.signature);
  return { hash, signer, signatureValid: signer.toLowerCase() === cred.issuer.toLowerCase(), idMatches: hash === cred.id };
}

function Epochs() {
  const w = useWallet();
  const [epochs, setEpochs] = useState(null);
  const [checks, setChecks] = useState({});
  const [msg, setMsg] = useState(null);

  const load = () => api.get("/api/epochs").then(setEpochs).catch((e) => setMsg(e.message));
  useEffect(() => { load(); }, [w.status?.latestEpoch?.epoch]);

  const replay = async (n) => {
    setChecks((c) => ({ ...c, [n]: "running" }));
    try {
      const r = await api.get(`/api/epochs/${n}/verify`);
      setChecks((c) => ({ ...c, [n]: r }));
    } catch (e) {
      setChecks((c) => ({ ...c, [n]: { error: e.message } }));
    }
  };
  const anchorNow = async () => {
    setMsg(null);
    try {
      const r = await api.post("/api/admin/anchor");
      setMsg(`Anchored epoch ${r.epoch}.`);
      await w.refreshStatus();
      load();
    } catch (e) {
      setMsg(e.message);
    }
  };

  return (
    <section>
      <h2>Anchored score batches</h2>
      <p>
        Every {w.status?.epochSeconds ? `${Math.round(w.status.epochSeconds / 60)} minutes` : "epoch"} (when there are new
        ratings) the full score table is hashed into one Merkle root and written to the chain. Replaying the public rating
        events through the open scoring engine must reproduce exactly the same root.
      </p>
      {w.isLocal && <button className="btn ghost" onClick={anchorNow}>Anchor now (test chain)</button>}
      {msg && <p className="muted">{msg}</p>}
      {epochs && epochs.length === 0 && <p className="empty-line">Nothing anchored yet. Scores are anchored once the first rating is revealed.</p>}
      {epochs && epochs.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Epoch</th><th>Root</th><th>Up to block</th><th>Computed</th><th>Check</th></tr></thead>
            <tbody>
              {epochs.map((e) => {
                const c = checks[e.epoch];
                return (
                  <tr key={e.epoch}>
                    <td>{e.epoch}</td>
                    <td><code title={e.root}>{short(e.root)}</code></td>
                    <td>{e.last_block}</td>
                    <td>{ago(e.computed_at)}</td>
                    <td>
                      {!c && <button className="link" onClick={() => replay(e.epoch)}>Replay and compare</button>}
                      {c === "running" && "Replaying…"}
                      {c && c.match === true && <span className="ok-text">Matches the on-chain root</span>}
                      {c && c.match === false && <span className="bad-text">Mismatch: on chain {short(c.onChainRoot)}, replay {short(c.recomputedRoot)}</span>}
                      {c && c.error && <span className="bad-text">{c.error}</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function CredentialChecker() {
  const w = useWallet();
  const [text, setText] = useState("");
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);

  const check = async (raw) => {
    setErr(null);
    setRes(null);
    let cred;
    try {
      cred = JSON.parse(raw);
    } catch {
      setErr("That isn't valid JSON. Paste the whole credential file.");
      return;
    }
    try {
      const local = checkLocally(cred);
      let server = null;
      try { server = await api.post("/api/credentials/verify", { credential: cred }); } catch { /* offline is fine */ }
      setRes({ cred, local, server });
    } catch (e) {
      setErr(`Couldn't read the credential: ${e.message}`);
    }
  };

  const onFile = async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const t = await f.text();
    setText(t);
    check(t);
  };

  const revoke = async () => {
    try {
      await api.post(`/api/admin/credentials/${res.cred.id}/revoke`);
      check(text);
    } catch (e) {
      setErr(e.message);
    }
  };

  const p = res?.cred.payload;
  const trusted = res && w.status && res.local.signer.toLowerCase() === w.status.backend.toLowerCase();
  const expired = p && Date.now() / 1000 > p.expiresAt;
  const ok = res && res.local.signatureValid && res.local.idMatches && trusted && !expired && !res.server?.revoked;

  return (
    <section>
      <h2>Check a score credential</h2>
      <p>Paste or upload a credential file. The signature is checked here in your browser; revocation is read from the chain.</p>
      <label className="field">
        Credential file
        <input type="file" accept="application/json,.json" onChange={onFile} />
      </label>
      <label className="field">
        Or paste it
        <textarea rows={5} value={text} onChange={(e) => setText(e.target.value)} placeholder='{"payload": {...}, "signature": "0x..."}' />
      </label>
      <button className="btn" disabled={!text.trim()} onClick={() => check(text)}>Check credential</button>
      {err && <p className="bad-text">{err}</p>}
      {res && (
        <div className={`verdict ${ok ? "good" : "bad"}`}>
          <p className="verdict-line">{ok ? "Valid credential" : "Do not trust this credential"}</p>
          <ul className="plain">
            <li>{res.local.signatureValid && res.local.idMatches ? "Signature matches the contents" : "Contents were changed after signing"}</li>
            <li>{trusted ? "Signed by this deployment's issuer" : `Signed by ${short(res.local.signer)}, not this deployment's issuer`}</li>
            <li>{expired ? "Expired" : `Valid until ${new Date(p.expiresAt * 1000).toLocaleDateString()}`}</li>
            <li>{res.server == null ? "Couldn't reach the chain to check revocation" : res.server.revoked ? "Revoked on chain" : "Not revoked"}</li>
          </ul>
          <p>
            Vendor {short(p.subject)}: {(1 + 4 * p.mean / p.scale).toFixed(2)}★ average, lower bound {(1 + 4 * p.lower / p.scale).toFixed(2)}★,
            {" "}{p.ratings} ratings, epoch {p.epoch}.
          </p>
          {w.isLocal && res.server && !res.server.revoked && <button className="btn ghost" onClick={revoke}>Revoke (test chain admin)</button>}
        </div>
      )}
    </section>
  );
}

export default function Verify() {
  return (
    <div className="page narrow">
      <h1>Don't take our word for it</h1>
      <p className="lede">
        Scores are computed off chain, but from public data with a public method. Here you can check that the published
        scores match the chain, and that a credential someone shows you is genuine.
      </p>
      <Epochs />
      <CredentialChecker />
    </div>
  );
}

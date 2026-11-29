import { useEffect, useState } from "react";
import { api, short } from "../api.js";
import { useWallet } from "../wallet.jsx";

const STATES = {
  A: "Normal",
  B: "Watched",
  C: "Flagged",
  D: "Confirmed",
};

const FEATURES = [
  ["reciprocal", "Rates people who rate them back"],
  ["cohort", "Joined alongside the same raters"],
  ["burst", "Part of a sudden burst"],
  ["overlap", "Rates the same vendors as its co-raters"],
  ["unverified", "Ratings without an order"],
];

export default function Watchlist() {
  const w = useWallet();
  const [data, setData] = useState(null);
  const [msg, setMsg] = useState(null);

  const load = () => api.get("/api/detector").then(setData).catch((e) => setMsg(e.message));
  useEffect(() => { load(); }, [w.status?.indexedBlock]);

  const act = async (fn, done) => {
    setMsg(null);
    try {
      await fn();
      setMsg(done);
      load();
    } catch (e) {
      setMsg(e.message);
    }
  };

  return (
    <div className="page">
      <section className="intro">
        <h1>Watchlist</h1>
        <p className="lede">
          A first, simple detector looks for patterns that fake-review rings leave in the rating graph. Suspicion lowers how
          much an account's ratings count, but never below 20%: suspicion alone can't silence anyone. Only a person can move
          an account to Confirmed, and only Confirmed accounts can lose their identity.
        </p>
        <ol className="state-scale" aria-label="Risk states">
          <li><strong>Normal</strong> risk under 0.25</li>
          <li><strong>Watched</strong> 0.25 to 0.45</li>
          <li><strong>Flagged</strong> 0.45 and up</li>
          <li><strong>Confirmed</strong> by a reviewer</li>
        </ol>
      </section>

      {msg && <p className="muted" role="status">{msg}</p>}
      {data && !data.enabled && <p className="muted">The detector is switched off on this deployment (DETECTOR_ENABLED=0).</p>}
      {data && data.accounts.length === 0 && <p className="empty-line">No raters yet.</p>}
      {data && data.accounts.length > 0 && (
        <div className="table-wrap">
          <table className="watch">
            <thead>
              <tr>
                <th>Account</th><th>State</th><th className="num">Risk</th>
                {FEATURES.map(([k, label]) => <th key={k} className="num" title={label}>{label}</th>)}
                <th className="num">Credibility</th>
                {w.isLocal && <th>Review</th>}
              </tr>
            </thead>
            <tbody>
              {data.accounts.map((a) => (
                <tr key={a.rater} className={`state-${a.state}`}>
                  <td><code title={a.rater}>{short(a.rater)}</code></td>
                  <td><span className={`state-tag s-${a.state}`}>{STATES[a.state]}</span></td>
                  <td className="num">
                    <span className="risk-bar"><span style={{ width: `${(a.risk / 0.8) * 100}%` }} /></span>
                    {a.risk.toFixed(2)}
                  </td>
                  {FEATURES.map(([k]) => <td key={k} className="num">{a[k].toFixed(2)}</td>)}
                  <td className="num">{a.credibility != null ? a.credibility.toFixed(2) : "–"}</td>
                  {w.isLocal && (
                    <td>
                      {a.state === "D" ? (
                        <>
                          <button className="link" onClick={() => act(() => api.del(`/api/admin/confirm/${a.rater}`), "Confirmation removed.")}>Undo</button>{" "}
                          <button className="link danger" onClick={() => act(() => api.post(`/api/admin/revoke-identity/${a.rater}`), "Identity revoked on chain.")}>Revoke identity</button>
                        </>
                      ) : (
                        <button className="link" onClick={() => act(() => api.post("/api/admin/confirm", { address: a.rater, note: "reviewed" }), "Marked as confirmed.")}>Confirm</button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="fine">
        This detector has not been evaluated yet (no precision or recall measured). Treat its states as prompts for review,
        not verdicts.
      </p>
    </div>
  );
}

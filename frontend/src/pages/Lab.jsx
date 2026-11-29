import { useEffect, useState } from "react";
import { api } from "../api.js";

const fmt = (r) => (r ? `${r.mean.toFixed(3)} ± ${r.ci95.toFixed(3)}` : "–");
const isProposed = (m) => m.startsWith("proposed");

/** Horizontal bars, one series: the proposed engine in teal, baselines in grey. */
function InflationBars({ rows, methods, labels }) {
  const [tip, setTip] = useState(null);
  const max = Math.max(...methods.map((m) => rows[m].mean + rows[m].ci95), 0.01);
  const W = 560, rowH = 34, labelW = 130, valueW = 92;
  const plotW = W - labelW - valueW;
  const H = methods.length * rowH + 24;
  const X = (v) => labelW + (Math.max(0, v) / max) * plotW;
  const ticks = [0, max / 2, max].map((t) => Number(t.toFixed(2)));

  return (
    <figure className="bars">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Score inflation by method; table below has the same numbers">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={X(t)} x2={X(t)} y1={0} y2={H - 20} className="grid" />
            <text x={X(t)} y={H - 6} className="tick" textAnchor="middle">{t.toFixed(2)}</text>
          </g>
        ))}
        {methods.map((m, i) => {
          const r = rows[m];
          const y = i * rowH + 6;
          const bh = 18;
          return (
            <g key={m} onMouseEnter={() => setTip({ m, r, y })} onMouseLeave={() => setTip(null)}>
              <rect x={0} y={y - 4} width={W} height={rowH} className="hit" />
              <text x={labelW - 10} y={y + bh / 2 + 4} textAnchor="end" className="bar-label">{labels[m]}</text>
              <rect x={labelW} y={y} width={Math.max(2, X(r.mean) - labelW)} height={bh} rx="3"
                className={isProposed(m) ? "bar proposed" : "bar"} />
              <line x1={X(r.mean - r.ci95)} x2={X(r.mean + r.ci95)} y1={y + bh / 2} y2={y + bh / 2} className="whisker" />
              <text x={W - valueW + 8} y={y + bh / 2 + 4} className="bar-value">{r.mean.toFixed(3)}</text>
            </g>
          );
        })}
      </svg>
      {tip && (
        <div className="bar-tip" style={{ top: tip.y + 26 }}>
          {labels[tip.m]}: {tip.r.mean.toFixed(3)} (95% CI ± {tip.r.ci95.toFixed(3)})
          {tip.r.p_vs_proposed != null && `, Wilcoxon p = ${tip.r.p_vs_proposed.toExponential(1)}`}
        </div>
      )}
    </figure>
  );
}

function Table({ caption, columns, colLabel, rowsByCol, methods, labels, lowerIsBetter = true }) {
  return (
    <div className="table-wrap">
      <table className="results">
        <caption>{caption}</caption>
        <thead>
          <tr><th>Method</th>{columns.map((c) => <th key={c} className="num">{colLabel ? colLabel(c) : c}</th>)}</tr>
        </thead>
        <tbody>
          {methods.map((m) => (
            <tr key={m} className={isProposed(m) ? "proposed-row" : ""}>
              <th scope="row">{labels[m]}</th>
              {columns.map((c) => <td key={c} className="num">{fmt(rowsByCol[c]?.[m])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      {lowerIsBetter && <p className="fine">Lower is better. Means over seeds with 95% confidence intervals.</p>}
    </div>
  );
}

export default function Lab() {
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const [size, setSize] = useState("30");
  const [seeds, setSeeds] = useState(30);
  const [run, setRun] = useState(null);

  const load = () => api.get("/api/simulator/results").then(setRes).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!run?.running) return;
    const t = setInterval(async () => {
      const s = await api.get("/api/simulator/status");
      setRun(s);
      if (!s.running) load();
    }, 1500);
    return () => clearInterval(t);
  }, [run?.running]);

  const start = async () => {
    try {
      setRun(await api.post("/api/simulator/run", { seeds }));
    } catch (e) {
      setErr(e.message);
    }
  };

  return (
    <div className="page">
      <section className="intro">
        <h1>Attack lab</h1>
        <p className="lede">
          A seeded simulation of 150 buyers and 30 vendors over 180 days. Each attack is replayed on top of the exact
          same honest history, so the difference is the attack's effect. These are simulations under our own
          assumptions, not data from a real marketplace.
        </p>
        <div className="actions">
          <label className="inline-field">
            Seeds
            <input type="number" min="2" max="60" value={seeds} onChange={(e) => setSeeds(Number(e.target.value))} />
          </label>
          <button className="btn" disabled={run?.running} onClick={start}>{run?.running ? "Running…" : "Run the simulation again"}</button>
          {run?.running && <span className="muted" role="status">{run.message}</span>}
          {run && !run.running && run.finished && <span className="ok-text" role="status">Finished. Tables updated.</span>}
        </div>
      </section>

      {err && !res && <p className="bad-text">{err}</p>}
      {res && (
        <>
          <section>
            <h2>Fake accounts boosting a weak vendor</h2>
            <p>
              A vendor whose true quality is about 1.8★ creates fresh accounts that each give 5★ without an order. The bars show
              how much the vendor's displayed score rises (0 to 1 scale).
            </p>
            <div className="segmented" role="radiogroup" aria-label="Number of fake accounts">
              {res.sybil.columns.map((c) => (
                <button key={c} role="radio" aria-checked={size === c} className={size === c ? "on" : ""} onClick={() => setSize(c)}>
                  {c} fake accounts
                </button>
              ))}
            </div>
            <InflationBars rows={res.sybil.results[size]} methods={res.methods} labels={res.labels} />
            <Table caption={`Sybil inflation, ${res.seeds} seeds`} columns={res.sybil.columns} colLabel={(c) => `${c} identities`}
              rowsByCol={res.sybil.results} methods={res.methods} labels={res.labels} />
          </section>

          <section>
            <h2>A ring of accounts rating each other</h2>
            <p>Colluding accounts, including three weak vendors, give every ring member 5★ with no orders behind them.</p>
            <Table caption="Average inflation of the ring's vendors" columns={res.collusion.columns} colLabel={(c) => `Ring of ${c}`}
              rowsByCol={res.collusion.results} methods={res.methods} labels={res.labels} />
          </section>

          <section>
            <h2>Starting over vs. starting out</h2>
            <p>
              Whitewash gain is how much a bad vendor gains by abandoning its identity and starting fresh. Newcomer penalty is how
              far below its true quality (0.9) an honest new vendor is shown. Both measured after 0 and 3 ratings. Making the
              first small makes the second large: this is the trade-off the lower bound has to balance.
            </p>
            <Table caption="Whitewashing and newcomers" columns={res.whitewash.columns}
              colLabel={(c) => ({ "WG-0": "Whitewash gain, 0", "WG-3": "Whitewash gain, 3", "NP-0": "Newcomer penalty, 0", "NP-3": "Newcomer penalty, 3" }[c])}
              rowsByCol={res.whitewash.results} methods={res.methods} labels={res.labels} />
          </section>

          <section>
            <h2>The cost: no attack at all</h2>
            <p>With only honest buyers, the engine is slightly less accurate than a plain average. That is the price of its caution.</p>
            <Table caption="Clean-world error and stability" columns={["clean_error", "stability"]}
              colLabel={(c) => (c === "clean_error" ? "Error vs. true quality" : "Change between 15-day checkpoints")}
              rowsByCol={res.clean.results} methods={res.methods} labels={res.labels} />
          </section>

          <section>
            <h2>Where it breaks</h2>
            <p>
              An attacker who pays for real orders and larger stakes gets through. The engine relies on genuine interactions, so
              someone who can fake those at scale gains influence.
            </p>
            <Table caption="Stress probes: inflation of the target's score" columns={res.stress.columns}
              rowsByCol={res.stress.results} methods={res.methods} labels={res.labels} />
          </section>
        </>
      )}
    </div>
  );
}

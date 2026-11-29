import { useEffect, useState } from "react";
import { api, stars, pct } from "../api.js";
import { MiniCurve } from "../components/BetaCurve.jsx";
import { useWallet } from "../wallet.jsx";

export default function Vendors() {
  const w = useWallet();
  const [vendors, setVendors] = useState(null);
  const [sort, setSort] = useState("lower");
  const [err, setErr] = useState(null);

  useEffect(() => {
    const load = () => api.get("/api/providers").then(setVendors).catch((e) => setErr(e.message));
    load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [w.status?.indexedBlock]);

  const list = vendors ? [...vendors].sort((a, b) => b.score[sort] - a.score[sort]) : [];

  return (
    <div className="page">
      <section className="intro">
        <h1>Street food vendors, rated by people who actually ordered.</h1>
        <p className="lede">
          Every rating is sealed on a public blockchain, so nobody can quietly delete a bad review or inflate a
          score. Each curve below shows how sure we are: a narrow peak means many trustworthy ratings, a wide hump
          means it's too early to tell.
        </p>
      </section>

      <div className="list-head">
        <h2>{list.length ? `${list.length} vendors` : "Vendors"}</h2>
        <label className="inline-field">
          Sort by
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="lower">Most trusted (lower bound)</option>
            <option value="mean">Highest average</option>
            <option value="confidence">Most evidence</option>
          </select>
        </label>
      </div>

      {err && <p className="bad-text">Couldn't load vendors: {err}</p>}
      {vendors && !vendors.length && (
        <div className="empty">
          <p>No vendors are listed yet.</p>
          <a className="btn" href="#/add-vendor">List your stall</a>
        </div>
      )}

      <ol className="vendor-list">
        {list.map((v) => (
          <li key={v.address}>
            <a className="vendor-row" href={`#/vendor/${v.address}`}>
              <div className="v-name">
                <strong>{v.name}</strong>
                <span className="muted">{v.category}, {v.location}</span>
              </div>
              <MiniCurve {...v.score} />
              <div className="v-score">
                <span className="big-num">{stars(v.score.mean)}</span>
                <span className="muted">avg ★</span>
              </div>
              <div className="v-meta">
                <span>{v.score.ratings ? `${v.score.ratings} ratings, ${v.score.verified_ratings} from confirmed orders` : "No ratings yet"}</span>
                <span className="conf" title="How much evidence backs this score">
                  <span className="conf-bar"><span style={{ width: pct(v.score.confidence) }} /></span>
                  {pct(v.score.confidence)} confidence
                </span>
              </div>
            </a>
          </li>
        ))}
      </ol>

      <p className="aside">
        Run a stall? <a href="#/add-vendor">List it here</a> and share your page with customers.
      </p>
    </div>
  );
}

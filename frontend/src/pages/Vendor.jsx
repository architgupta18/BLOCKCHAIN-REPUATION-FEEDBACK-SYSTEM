import { useCallback, useEffect, useState } from "react";
import { hexlify, randomBytes, solidityPackedKeccak256 } from "ethers";
import { api, ago, pct, short, stars } from "../api.js";
import { BetaCurve } from "../components/BetaCurve.jsx";
import { loadSealed, saveSealed, useWallet } from "../wallet.jsx";

const CONTEXT = "food-vendor";

function Stars({ value, onChange }) {
  return (
    <div className="star-pick" role="radiogroup" aria-label="Your rating">
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          role="radio"
          aria-checked={value === n}
          aria-label={`${n} star${n > 1 ? "s" : ""}`}
          className={n <= value ? "on" : ""}
          onClick={() => onChange(n)}
        >
          ★
        </button>
      ))}
    </div>
  );
}

function duration(sec) {
  if (!sec) return "a moment";
  if (sec < 120) return `${sec} seconds`;
  if (sec < 7200) return `${Math.round(sec / 60)} minutes`;
  if (sec < 172800) return `${Math.round(sec / 3600)} hours`;
  return `${Math.round(sec / 86400)} days`;
}

function Countdown({ until, now }) {
  const s = Math.max(0, Math.ceil(until - now));
  const m = Math.floor(s / 60);
  return <span className="countdown">{m > 0 ? `${m} min ${s % 60} s` : `${s} s`}</span>;
}

function RateFlow({ subject, contextHash, onChanged }) {
  const w = useWallet();
  const [me, setMe] = useState(null);
  const [starsPicked, setStars] = useState(0);
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState(null);
  const [sealed, setSealed] = useState(null);
  const [now, setNow] = useState(w.chainNow());
  const params = w.status?.params;

  const loadMe = useCallback(async () => {
    if (!w.address) return;
    setMe(await api.get(`/api/raters/${w.address}`));
    const mine = loadSealed(w.deployment, w.address).find((s) => s.subject === subject && s.context === contextHash);
    setSealed(mine || null);
  }, [w.address, w.deployment, subject, contextHash]);

  useEffect(() => { loadMe().catch(() => {}); }, [loadMe]);
  useEffect(() => {
    const t = setInterval(() => setNow(w.chainNow()), 1000);
    return () => clearInterval(t);
  }, [w]);

  if (!w.address) {
    return (
      <div className="rate-box">
        <h2>Rate this vendor</h2>
        <p>Connect a wallet to rate. Your rating is sealed first, so nobody can copy it or react to it before it's final.</p>
      </div>
    );
  }
  if (!me) return <div className="rate-box"><p>Loading your identity…</p></div>;
  if (me.address === subject) {
    return <div className="rate-box"><h2>This is your stall</h2><p>Vendors can't rate themselves.</p></div>;
  }
  if (!me.eligible) {
    return (
      <div className="rate-box">
        <h2>Rate this vendor</h2>
        <p>Before you can rate, register an identity: lock a small refundable stake or verify an email. This stops one person from posing as many.</p>
        <a className="btn" href="#/me">Register an identity</a>
      </div>
    );
  }

  const run = async (label, fn) => {
    setBusy(label);
    setMsg(null);
    try {
      await fn();
    } catch (e) {
      setMsg({ bad: true, text: e.shortMessage || e.reason || e.message });
    } finally {
      setBusy(null);
    }
  };

  const token = me.tokens.find((t) => t.subject === subject && t.context === contextHash && !t.used);

  const confirmOrder = () => run("order", async () => {
    const { message, signature } = await w.signMessage("ChainTrust: request interaction token", {
      rater: w.address, subject, context: CONTEXT,
    });
    await api.post("/api/interactions", { rater: w.address, subject, context: CONTEXT, message, signature });
    await loadMe();
    setMsg({ text: "Order confirmed. Your rating will count as verified." });
  });

  const seal = (useToken) => run("seal", async () => {
    const salt = hexlify(randomBytes(32));
    const hash = solidityPackedKeccak256(
      ["address", "bytes32", "address", "uint256", "bytes32"],
      [subject, contextHash, w.address, starsPicked, salt]
    );
    const receipt = await w.send(w.contracts.ReputationEngine, "commitRating", [subject, contextHash, hash]);
    const block = await receipt.provider.getBlock(receipt.blockNumber);
    const entry = {
      subject, context: contextHash, stars: starsPicked, salt,
      tokenId: useToken && token ? token.token_id : null,
      tokenSig: useToken && token ? token.signature : null,
      committedAt: block.timestamp,
    };
    const list = loadSealed(w.deployment, w.address).filter((s) => !(s.subject === subject && s.context === contextHash));
    saveSealed(w.deployment, w.address, [...list, entry]);
    setSealed(entry);
    setMsg({ text: "Rating sealed on chain. Only you can open it, during the reveal window." });
  });

  const reveal = () => run("reveal", async () => {
    const s = sealed;
    if (s.tokenId) {
      await w.send(w.contracts.ReputationEngine, "revealRatingWithToken",
        [subject, contextHash, s.stars, s.salt, s.tokenId, s.tokenSig]);
    } else {
      await w.send(w.contracts.ReputationEngine, "revealRating", [subject, contextHash, s.stars, s.salt]);
    }
    saveSealed(w.deployment, w.address, loadSealed(w.deployment, w.address).filter((x) => x !== s && x.salt !== s.salt));
    setSealed(null);
    setStars(0);
    setMsg({ text: `Revealed: ${s.stars}★ is now part of the public record.` });
    await loadMe();
    setTimeout(onChanged, 2500);
  });

  const skipWait = () => run("skip", async () => {
    await api.post("/api/dev/advance-time", { seconds: (params?.commitWindow || 30) + 1 });
    await w.refreshStatus();
  });

  // ---- sealed: waiting or ready to reveal ---------------------------------
  if (sealed) {
    const opensAt = sealed.committedAt + (params?.commitWindow || 0);
    const closesAt = opensAt + (params?.revealWindow || 0);
    const waiting = now < opensAt;
    const expired = now > closesAt;
    return (
      <div className="rate-box">
        <h2>Your sealed rating</h2>
        <ol className="steps">
          <li className="done">Sealed {sealed.stars}★ {sealed.tokenId ? "with a confirmed order" : "without an order confirmation"}</li>
          <li className={waiting ? "current" : "done"}>
            {waiting ? <>Opens in <Countdown until={opensAt} now={now} /></> : "Seal can be opened"}
          </li>
          <li className={waiting ? "" : "current"}>Reveal it to make it count</li>
        </ol>
        {expired ? (
          <>
            <p className="bad-text">The reveal window closed before this rating was opened, so it won't count. You can rate again.</p>
            <button className="btn ghost" onClick={() => { saveSealed(w.deployment, w.address, loadSealed(w.deployment, w.address).filter((x) => x.salt !== sealed.salt)); setSealed(null); }}>
              Start a new rating
            </button>
          </>
        ) : (
          <div className="actions">
            <button className="btn" disabled={waiting || busy} onClick={reveal}>
              {busy === "reveal" ? "Revealing…" : "Reveal rating"}
            </button>
            {waiting && w.isLocal && (
              <button className="btn ghost" disabled={!!busy} onClick={skipWait}>Skip the wait (test chain only)</button>
            )}
          </div>
        )}
        <details className="fine">
          <summary>Why the wait?</summary>
          While sealed, your rating is stored only as a hash. Other buyers and the vendor can't see it, copy it or
          rush in to bury it. Keep this browser: it holds the secret that opens the seal (salt {sealed.salt.slice(0, 10)}…).
        </details>
        {msg && <p className={msg.bad ? "bad-text" : "ok-text"} role="status">{msg.text}</p>}
      </div>
    );
  }

  // ---- new rating ---------------------------------------------------------
  return (
    <div className="rate-box">
      <h2>Rate this vendor</h2>
      <ol className="steps">
        <li className={token ? "done" : "current"}>
          {token ? "Order confirmed" : (
            <>
              Confirm you ordered here.{" "}
              <button className="link" disabled={!!busy} onClick={confirmOrder}>
                {busy === "order" ? "Confirming…" : "I ordered from this vendor"}
              </button>
            </>
          )}
          <span className="hint">Ratings from confirmed orders count five times more.</span>
        </li>
        <li className={token ? "current" : ""}>
          Pick your stars and seal the rating
          <Stars value={starsPicked} onChange={setStars} />
        </li>
        <li>Wait {duration(params?.commitWindow)}, then reveal</li>
      </ol>
      <div className="actions">
        <button className="btn" disabled={!starsPicked || !!busy} onClick={() => seal(true)}>
          {busy === "seal" ? "Sealing…" : token ? "Seal verified rating" : "Seal rating without order"}
        </button>
      </div>
      {msg && <p className={msg.bad ? "bad-text" : "ok-text"} role="status">{msg.text}</p>}
    </div>
  );
}

function Share({ subject }) {
  const [cred, setCred] = useState(null);
  const [proof, setProof] = useState(null);
  const [err, setErr] = useState(null);

  const issue = async () => {
    setErr(null);
    try {
      const c = await api.post("/api/credentials", { subject, context: CONTEXT });
      setCred(c);
      const blob = new Blob([JSON.stringify(c, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `chaintrust-credential-${subject.slice(2, 8)}.json`;
      a.click();
    } catch (e) {
      setErr(e.message);
    }
  };
  const getProof = async () => {
    setErr(null);
    try {
      setProof(await api.get("/api/proof", { subject, context: CONTEXT }));
    } catch (e) {
      setErr(e.message === "no anchored epoch yet" ? "Scores haven't been anchored on chain yet. Try again after the next epoch." : e.message);
    }
  };

  return (
    <section className="share">
      <h2>Take this score elsewhere</h2>
      <p>
        Download a signed credential that any other platform can check without trusting us, or get proof that this
        score is part of the batch anchored on chain.
      </p>
      <div className="actions">
        <button className="btn ghost" onClick={issue}>Download score credential</button>
        <button className="btn ghost" onClick={getProof}>Show on-chain proof</button>
      </div>
      {cred && <p className="ok-text">Credential {short(cred.id)} downloaded. Check it on the <a href="#/verify">Verify</a> page.</p>}
      {proof && (
        <div className="proof">
          <p className={proof.valid ? "ok-text" : "bad-text"}>
            {proof.valid ? `Included in epoch ${proof.epoch}` : "Proof did not verify"} (root {short(proof.root)}, {proof.proof.length} proof steps)
          </p>
          <pre>{JSON.stringify(proof, null, 2)}</pre>
        </div>
      )}
      {err && <p className="bad-text">{err}</p>}
    </section>
  );
}

export default function Vendor({ address }) {
  const w = useWallet();
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);

  const load = useCallback(() => {
    api.get(`/api/subjects/${address}`, { context: CONTEXT }).then(setD).catch((e) => setErr(e.message));
  }, [address]);
  useEffect(load, [load, w.status?.indexedBlock]);

  if (err) return <div className="page"><p className="bad-text">{err}</p><a href="#/">Back to vendors</a></div>;
  if (!d) return <div className="page"><p>Loading…</p></div>;
  const s = d.score;
  const p = d.provider;

  return (
    <div className="page vendor">
      <a className="back" href="#/">All vendors</a>
      <header className="vendor-head">
        <h1>{p ? p.name : short(d.subject)}</h1>
        {p && <p className="muted">{p.category} in {p.location}</p>}
        {p?.description && <p>{p.description}</p>}
      </header>

      <section className="score-hero">
        <BetaCurve {...s} />
        <dl className="stat-strip">
          <div><dt>Average</dt><dd>{stars(s.mean)}★</dd></div>
          <div><dt>Lower bound</dt><dd className="lower-text">{stars(s.lower)}★</dd></div>
          <div><dt>Confidence</dt><dd>{pct(s.confidence)}</dd></div>
          <div><dt>Ratings</dt><dd>{s.ratings}</dd></div>
        </dl>
        <p className="reading">
          {s.ratings === 0
            ? "No ratings yet. Until there are, the score sits at the neutral middle and the curve is flat."
            : `From ${s.ratings} rating${s.ratings > 1 ? "s" : ""} (${s.verified_ratings} from confirmed orders), there is a 90% chance this vendor's true quality is above ${stars(s.lower)}★. Vendors are ranked by this lower bound, so a handful of glowing reviews can't beat a long track record.`}
          {d.pendingCommits > 0 && ` ${d.pendingCommits} sealed rating${d.pendingCommits > 1 ? "s are" : " is"} waiting to be revealed.`}
        </p>
      </section>

      <RateFlow subject={d.subject} contextHash={d.context} onChanged={load} />

      <section>
        <h2>Every rating, and how much it counts</h2>
        <p className="muted">
          Weight = order confirmed × freshness × rater credibility × identity assurance × (1 − risk) × repeat damping.
          Hover a weight to see its parts.
        </p>
        {d.ratings.length === 0 ? (
          <p className="empty-line">No revealed ratings yet. Be the first.</p>
        ) : (
          <div className="table-wrap">
            <table className="evidence">
              <thead>
                <tr><th>Rater</th><th>Stars</th><th>When</th><th>Order confirmed</th><th className="num">Weight</th></tr>
              </thead>
              <tbody>
                {d.ratings.map((r) => (
                  <tr key={r.rater}>
                    <td><code>{short(r.rater)}</code></td>
                    <td>{"★".repeat(r.stars)}<span className="dim">{"★".repeat(5 - r.stars)}</span></td>
                    <td>{ago(r.timestamp)}</td>
                    <td>{r.verified ? "Yes" : "No"}</td>
                    <td className="num" title={Object.entries(r.factors).map(([k, v]) => `${k} ${v.toFixed(3)}`).join("\n")}>
                      <span className="weight-bar"><span style={{ width: `${Math.min(100, r.weight * 100)}%` }} /></span>
                      {r.weight.toFixed(3)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {d.onChainQuickScore !== null && (
          <p className="fine">
            The contract also keeps a quick running score ({stars(d.onChainQuickScore)}★) that anyone can read directly on chain.
            The full score above is computed off chain from the same public events and anchored on chain each epoch.
          </p>
        )}
      </section>

      <Share subject={d.subject} />
    </div>
  );
}

import { useCallback, useEffect, useState } from "react";
import { formatEther, parseEther } from "ethers";
import { api, ago, short } from "../api.js";
import { loadSealed, useWallet } from "../wallet.jsx";

const STATUS_TEXT = {
  None: "Not registered",
  StakeBacked: "Registered with a stake",
  CredentialBacked: "Registered with a verified email",
  Both: "Registered with a stake and a verified email",
};

export default function Me() {
  const w = useWallet();
  const [me, setMe] = useState(null);
  const [vendors, setVendors] = useState({});
  const [stakeAmt, setStakeAmt] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState(null);

  const minStake = w.status?.params ? formatEther(w.status.params.minStakeWei) : "0.01";

  const load = useCallback(async () => {
    if (!w.address) return;
    setMe(await api.get(`/api/raters/${w.address}`));
  }, [w.address]);

  useEffect(() => { load().catch((e) => setMsg({ bad: true, text: e.message })); }, [load, w.status?.indexedBlock]);
  useEffect(() => {
    api.get("/api/providers").then((ps) => setVendors(Object.fromEntries(ps.map((p) => [p.address, p.name])))).catch(() => {});
  }, []);
  useEffect(() => { if (!stakeAmt) setStakeAmt(minStake); }, [minStake, stakeAmt]);

  const run = async (label, fn, done) => {
    setBusy(label);
    setMsg(null);
    try {
      await fn();
      setMsg({ text: done });
      await load();
    } catch (e) {
      setMsg({ bad: true, text: e.shortMessage || e.reason || e.message });
    } finally {
      setBusy(null);
    }
  };

  if (!w.address) {
    return (
      <div className="page narrow">
        <h1>My identity</h1>
        <p className="lede">
          Connect a wallet to see your identity, register to rate, and track your sealed ratings.
        </p>
        {w.isLocal && (
          <p>
            No MetaMask? On the local test chain, pick one of the pre-funded test buyers from <strong>Connect wallet</strong>.
          </p>
        )}
      </div>
    );
  }
  if (!me) return <div className="page narrow"><p>Loading…</p></div>;

  const stakeAndRegister = () => run("stake", async () => {
    const value = parseEther(stakeAmt || "0");
    if (value > 0n) await w.send(w.contracts.StakeRegistry, "deposit", [], { value });
    await w.send(w.contracts.IdentityRegistry, "registerWithStake");
  }, "Registered. Your stake is refundable: request it back any time (3-day delay).");

  const credentialRegister = () => run("cred", async () => {
    const e = email.trim().toLowerCase();
    const { message, signature } = await w.signMessage("ChainTrust: request identity credential", { address: w.address, email: e });
    const c = await api.post("/api/identity/credential", { address: w.address, email: e, message, signature });
    await w.send(w.contracts.IdentityRegistry, "registerWithCredential", [c.expiry, c.signature]);
  }, "Registered with your verified email.");

  const sealed = loadSealed(w.deployment, w.address);
  const withdrawReadyAt = me.withdrawalRequestedAt ? me.withdrawalRequestedAt + 3 * 86400 : 0;

  return (
    <div className="page narrow">
      <h1>My identity</h1>
      <p className="muted"><code>{w.address}</code></p>

      <dl className="facts">
        <div><dt>Status</dt><dd>{STATUS_TEXT[me.status]}</dd></div>
        <div><dt>Stake locked</dt><dd>{me.stakeEth} ETH</dd></div>
        <div><dt>Wallet balance</dt><dd>{me.balanceEth.toFixed(4)} ETH</dd></div>
        <div>
          <dt>Identity assurance</dt>
          <dd>{me.assurance.toFixed(2)} <span className="muted">of 1.00</span></dd>
        </div>
        <div>
          <dt>Credibility</dt>
          <dd>{me.credibility != null ? me.credibility.toFixed(2) : "0.30"} <span className="muted">{me.credibility != null ? "from agreement with other raters" : "starting value"}</span></dd>
        </div>
        <div>
          <dt>Risk</dt>
          <dd>{me.risk ? `${me.risk.state === "A" ? "Normal" : me.risk.state === "B" ? "Watched" : me.risk.state === "C" ? "Flagged" : "Confirmed"} (${me.risk.risk.toFixed(2)})` : "Normal"}</dd>
        </div>
      </dl>

      {w.isLocal && (
        <p>
          <button className="btn ghost" disabled={!!busy} onClick={() => run("faucet", () => api.post("/api/dev/faucet", { address: w.address }), "Added 100 test ETH.")}>
            Get test ETH
          </button>
        </p>
      )}

      {!me.eligible && (
        <section>
          <h2>Register to rate</h2>
          <p>
            Pick one. Either way, one person can't cheaply pose as many raters, and ratings from stronger identities
            count a little more (up to a cap, so money alone can't dominate).
          </p>
          <div className="choice">
            <div className="choice-col">
              <h3>Lock a refundable stake</h3>
              <p className="muted">Minimum {minStake} ETH. You get it back on request after a 3-day delay.</p>
              <label className="field">
                Amount (ETH)
                <input type="number" min={minStake} step="0.001" value={stakeAmt} onChange={(e) => setStakeAmt(e.target.value)} />
              </label>
              <button className="btn" disabled={!!busy || Number(stakeAmt) < Number(minStake)} onClick={stakeAndRegister}>
                {busy === "stake" ? "Registering…" : "Stake and register"}
              </button>
            </div>
            <div className="choice-col">
              <h3>Verify an email instead</h3>
              <p className="muted">No money needed. A trusted issuer signs a credential for your wallet.</p>
              <label className="field">
                Email
                <input type="email" value={email} placeholder="you@college.edu" onChange={(e) => setEmail(e.target.value)} />
              </label>
              <button className="btn" disabled={!!busy || !email.includes("@")} onClick={credentialRegister}>
                {busy === "cred" ? "Registering…" : "Verify and register"}
              </button>
              <p className="fine">Demo issuer: it checks the email format and your wallet signature, not your inbox.</p>
            </div>
          </div>
        </section>
      )}

      {me.stakeEth > 0 && (
        <section>
          <h2>Your stake</h2>
          {!me.withdrawalRequestedAt ? (
            <button className="btn ghost" disabled={!!busy}
              onClick={() => run("wd", () => w.send(w.contracts.StakeRegistry, "requestWithdrawal"), "Withdrawal requested. You can collect it in 3 days.")}>
              Request my stake back
            </button>
          ) : (
            <div className="actions">
              <span>Requested {ago(me.withdrawalRequestedAt)}. Available from {new Date(withdrawReadyAt * 1000).toLocaleString()} (chain time).</span>
              <button className="btn" disabled={!!busy || w.chainNow() < withdrawReadyAt}
                onClick={() => run("wd2", () => w.send(w.contracts.StakeRegistry, "withdraw"), "Stake returned to your wallet.")}>
                Withdraw
              </button>
              <button className="btn ghost" disabled={!!busy}
                onClick={() => run("wd3", () => w.send(w.contracts.StakeRegistry, "cancelWithdrawalRequest"), "Withdrawal cancelled.")}>
                Cancel request
              </button>
            </div>
          )}
        </section>
      )}

      {msg && <p className={msg.bad ? "bad-text" : "ok-text"} role="status">{msg.text}</p>}

      <section>
        <h2>Sealed ratings waiting to be revealed</h2>
        {sealed.length === 0 ? <p className="empty-line">None.</p> : (
          <ul className="plain">
            {sealed.map((s) => (
              <li key={s.salt}>
                <a href={`#/vendor/${s.subject}`}>{vendors[s.subject] || short(s.subject)}</a>: {s.stars}★, sealed {ago(s.committedAt)}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h2>Ratings you've given</h2>
        {me.ratingsGiven.length === 0 ? <p className="empty-line">None yet. Find a vendor you ordered from and rate them.</p> : (
          <ul className="plain">
            {me.ratingsGiven.map((r, i) => (
              <li key={i}>
                <a href={`#/vendor/${r.subject}`}>{vendors[r.subject] || short(r.subject)}</a>: {r.stars}★, {ago(r.timestamp)}
                {r.verified ? ", confirmed order" : ""}
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="aside">Run a stall yourself? <a href="#/add-vendor">List it</a> with this wallet.</p>
    </div>
  );
}

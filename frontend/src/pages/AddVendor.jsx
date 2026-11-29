import { useState } from "react";
import { api } from "../api.js";
import { useWallet } from "../wallet.jsx";

export default function AddVendor() {
  const w = useWallet();
  const [f, setF] = useState({ name: "", category: "", location: "", description: "" });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      const name = f.name.trim();
      const { message, signature } = await w.signMessage("ChainTrust: register provider", { address: w.address, name });
      await api.post("/api/providers", { ...f, name, address: w.address, context: "food-vendor", message, signature });
      window.location.hash = `#/vendor/${w.address}`;
    } catch (err) {
      setMsg(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page narrow">
      <h1>List your stall</h1>
      <p className="lede">
        Your listing is tied to your wallet address. Ratings are about that address, so you can't wipe a bad history
        by renaming the stall.
      </p>
      {!w.address ? (
        <p>Connect the wallet you'll use for the stall first.</p>
      ) : (
        <form className="form" onSubmit={submit}>
          <label className="field">Stall name<input required maxLength={80} value={f.name} onChange={set("name")} /></label>
          <label className="field">What you sell<input required maxLength={40} placeholder="Momos, chaat, tiffin…" value={f.category} onChange={set("category")} /></label>
          <label className="field">Where<input maxLength={120} placeholder="Sector 18, Noida" value={f.location} onChange={set("location")} /></label>
          <label className="field">About<textarea maxLength={400} rows={3} value={f.description} onChange={set("description")} /></label>
          <button className="btn" disabled={busy}>{busy ? "Listing…" : "List my stall"}</button>
          <p className="fine">You'll sign a short message to prove the wallet is yours. It's free and sends no transaction.</p>
          {msg && <p className="bad-text">{msg}</p>}
        </form>
      )}
    </div>
  );
}

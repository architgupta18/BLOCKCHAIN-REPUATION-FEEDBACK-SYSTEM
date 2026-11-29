const BASE = import.meta.env.VITE_API_URL || "";

async function handle(res) {
  if (res.ok) return res.json();
  let detail = `${res.status} ${res.statusText}`;
  try {
    const j = await res.json();
    if (j.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
  } catch {
    /* keep the status text */
  }
  throw new Error(detail);
}

export const api = {
  get: (path, params) => {
    const q = params ? "?" + new URLSearchParams(params).toString() : "";
    return fetch(BASE + path + q).then(handle);
  },
  post: (path, body) =>
    fetch(BASE + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }).then(handle),
  del: (path) => fetch(BASE + path, { method: "DELETE" }).then(handle),
};

export const short = (a) => (a ? `${a.slice(0, 6)}…${a.slice(-4)}` : "");
export const pct = (x, d = 0) => `${(x * 100).toFixed(d)}%`;
export const stars = (mean) => (1 + 4 * mean).toFixed(1);
// Seconds the chain clock runs ahead of this device (local test chains can be
// fast-forwarded), so "3 days ago" is measured in chain time.
let chainOffset = 0;
export const setChainOffset = (o) => { chainOffset = o; };

export const ago = (ts) => {
  const s = Math.max(0, Date.now() / 1000 + chainOffset - ts);
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};

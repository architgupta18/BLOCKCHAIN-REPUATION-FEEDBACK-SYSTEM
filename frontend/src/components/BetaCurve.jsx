import { useId, useState } from "react";

// log-gamma (Lanczos) for the Beta density
const G = [676.5203681218851, -1259.1392167224028, 771.3234287776531, -176.6150291621406,
  12.507343278686905, -0.13857109526572012, 9.9843695780195716e-6, 1.5056327351493116e-7];
function lgamma(x) {
  if (x < 0.5) return Math.log(Math.PI / Math.sin(Math.PI * x)) - lgamma(1 - x);
  x -= 1;
  let a = 0.99999999999980993;
  const t = x + 7.5;
  for (let i = 0; i < 8; i++) a += G[i] / (x + i + 1);
  return 0.5 * Math.log(2 * Math.PI) + (x + 0.5) * Math.log(t) - t + Math.log(a);
}
export function betaPdf(x, a, b) {
  if (x <= 0 || x >= 1) return 0;
  return Math.exp((a - 1) * Math.log(x) + (b - 1) * Math.log(1 - x) + lgamma(a + b) - lgamma(a) - lgamma(b));
}

function curve(a, b, n = 160) {
  const pts = [];
  for (let i = 0; i <= n; i++) {
    const x = 0.002 + (0.996 * i) / n;
    pts.push([x, betaPdf(x, a, b)]);
  }
  const max = Math.max(...pts.map((p) => p[1]), 1.2);
  return { pts, max };
}

/** Small curve for list rows. */
export function MiniCurve({ alpha, beta, mean, lower, width = 132, height = 38 }) {
  const { pts, max } = curve(alpha, beta, 80);
  const X = (x) => x * width;
  const Y = (y) => height - 2 - (y / max) * (height - 6);
  const d = "M" + pts.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join("L");
  return (
    <svg className="mini-curve" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <line x1="0" x2={width} y1={height - 1.5} y2={height - 1.5} className="axis" />
      <path d={`${d}L${width},${height - 1.5}L0,${height - 1.5}Z`} className="area" />
      <path d={d} className="line" />
      <line x1={X(lower)} x2={X(lower)} y1={height - 1.5} y2={4} className="lower" />
      <line x1={X(mean)} x2={X(mean)} y1={height - 1.5} y2={2} className="mean" />
    </svg>
  );
}

/**
 * The trust curve: the full Beta posterior of a vendor's quality. Its width
 * is the uncertainty; the turmeric marker is the lower bound (there is a 10%
 * chance quality is below it), which is what the ranking uses.
 */
export function BetaCurve({ alpha, beta, mean, lower, ratings }) {
  const id = useId();
  const [hover, setHover] = useState(null);
  const W = 640, H = 240, padL = 8, padR = 8, padT = 28, padB = 34;
  const iw = W - padL - padR, ih = H - padT - padB;
  const { pts, max } = curve(alpha, beta);
  const X = (x) => padL + x * iw;
  const Y = (y) => padT + ih - (y / max) * ih;
  const d = "M" + pts.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join("L");
  const base = padT + ih;
  const tail = pts.filter(([x]) => x <= lower);
  const tailD = tail.length > 1
    ? "M" + tail.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join("L") + `L${X(lower)},${base}L${X(tail[0][0])},${base}Z`
    : null;

  const onMove = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, ((e.clientX - r.left) / r.width * W - padL) / iw));
    setHover(x);
  };

  const ticks = [1, 2, 3, 4, 5];
  const meanX = X(mean), lowX = X(lower);
  const labelsClose = Math.abs(meanX - lowX) < 120;

  return (
    <figure className="trust-curve">
      <svg viewBox={`0 0 ${W} ${H}`} role="img"
        aria-label={`Score curve: mean ${(1 + 4 * mean).toFixed(2)} stars, lower bound ${(1 + 4 * lower).toFixed(2)} stars, from ${ratings} ratings`}
        onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        <defs>
          <pattern id={`${id}-hatch`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" className="hatch" />
          </pattern>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={X((t - 1) / 4)} x2={X((t - 1) / 4)} y1={padT} y2={base} className="grid" />
            <text x={X((t - 1) / 4)} y={H - 12} className="tick" textAnchor={t === 1 ? "start" : t === 5 ? "end" : "middle"}>
              {t}★
            </text>
          </g>
        ))}
        <path d={`${d}L${X(1)},${base}L${X(0)},${base}Z`} className="area" />
        {tailD && <path d={tailD} fill={`url(#${id}-hatch)`} className="tail" />}
        <path d={d} className="line" />
        <line x1={0} x2={W} y1={base} y2={base} className="axis" />
        <line x1={lowX} x2={lowX} y1={base} y2={padT - 6} className="lower" />
        <line x1={meanX} x2={meanX} y1={base} y2={padT - 6} className="mean" />
        <text x={lowX - 6} y={padT - 12} textAnchor={labelsClose ? "end" : "middle"} className="marker-label lower-label">
          lower bound {(1 + 4 * lower).toFixed(1)}
        </text>
        <text x={meanX + 6} y={padT - 12} textAnchor={labelsClose ? "start" : "middle"} className="marker-label">
          mean {(1 + 4 * mean).toFixed(1)}
        </text>
        {hover !== null && (
          <g className="hover">
            <line x1={X(hover)} x2={X(hover)} y1={padT} y2={base} />
            <circle cx={X(hover)} cy={Y(betaPdf(Math.min(0.998, Math.max(0.002, hover)), alpha, beta))} r="4" />
          </g>
        )}
      </svg>
      {hover !== null && (
        <div className="curve-tip" style={{ left: `${(X(hover) / W) * 100}%` }}>
          {(1 + 4 * hover).toFixed(2)}★, density {betaPdf(Math.min(0.998, Math.max(0.002, hover)), alpha, beta).toFixed(2)}
        </div>
      )}
    </figure>
  );
}

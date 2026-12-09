// frontend/src/components/ui.jsx - small shared pieces used by every page
import { useEffect, useState } from "react";

export const COLORS = ["#2563eb", "#0ea5e9", "#14b8a6", "#f59e0b", "#8b5cf6", "#94a3b8"];
export const usd = (n) => (n ?? 0).toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
export const usd2 = (n) => (n ?? 0).toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function Kpi({ label, value, note, tone }) {
  return (
    <div className="card kpi">
      <span className="muted">{label}</span>
      <strong>{value}</strong>
      <span className={`note ${tone || ""}`}>{note}</span>
    </div>
  );
}

export function useLoad(loader, deps) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setData(null); setError("");
    loader().then(setData).catch((e) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return [data, error];
}

export const Status = ({ error }) => (
  <div className={`card empty ${error ? "err" : ""}`}>
    {error ? `${error}. Check that the API is running and try again.` : "Loading…"}
  </div>
);

export function ago(iso) {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export const scoreColor = (s) => (s == null ? "#64748b" : s >= 80 ? "#15803d" : s >= 60 ? "#b45309" : "#b91c1c");

export function ScoreBar({ score }) {
  if (score == null) return <span className="pill pending">Not scanned</span>;
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
      <span style={{ width: 70, height: 8, background: "#e5e9f0", borderRadius: 4, overflow: "hidden", display: "inline-block" }}>
        <span style={{ display: "block", width: `${score}%`, height: "100%", background: scoreColor(score) }} />
      </span>
      <b style={{ color: scoreColor(score) }}>{score}</b>
    </span>
  );
}

export const SEV_COLOR = { critical: "#b91c1c", high: "#c2410c", medium: "#b45309", low: "#1d4ed8", info: "#475569" };
export const Sev = ({ level }) => (
  <span style={{ color: SEV_COLOR[level] || "#475569", fontWeight: 600, textTransform: "capitalize" }}>{level}</span>
);

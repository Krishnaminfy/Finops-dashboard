// frontend/src/components/ClientBoxes.jsx - Dashboard: one box per client
import { useState } from "react";
import { getClients } from "../apiExtra";
import { Kpi, ScoreBar, Status, usd, useLoad } from "./ui";

const BUDGET = {
  over: ["Over budget", "#b91c1c"], at_risk: ["Budget at risk", "#b45309"],
  on_track: ["On budget", "#15803d"], no_budget: ["No budget set", "#64748b"],
};
const SORTS = {
  spend: ["Highest spend", (a, b) => (b.total ?? -1) - (a.total ?? -1)],
  change: ["Biggest increase", (a, b) => (b.pct ?? -999) - (a.pct ?? -999)],
  security: ["Lowest security score", (a, b) => (a.security_score ?? 999) - (b.security_score ?? 999)],
  name: ["Name", (a, b) => a.customer_code.localeCompare(b.customer_code)],
};

function Spark({ data }) {
  const max = Math.max(...data, 1);
  const pts = data.map((v, i) => `${(i / Math.max(data.length - 1, 1)) * 100},${28 - (v / max) * 26 - 1}`).join(" ");
  return (
    <svg viewBox="0 0 100 28" preserveAspectRatio="none" style={{ width: "100%", height: 34 }} aria-hidden="true">
      <polyline points={pts} fill="none" stroke="#2563eb" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function ClientBox({ r, onOpen }) {
  const [budgetLabel, budgetColor] = BUDGET[r.budget_status] || BUDGET.no_budget;
  const connected = r.total != null;
  return (
    <div className="card" role="button" tabIndex={0} onClick={() => onOpen(r.customer_code)}
         onKeyDown={(e) => e.key === "Enter" && onOpen(r.customer_code)}
         style={{ cursor: "pointer", display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "baseline" }}>
        <strong className="code" style={{ fontSize: 17 }}>{r.customer_code}</strong>
        <span className="muted">PMO: {r.pmo_name || "Unassigned"}</span>
      </div>

      {connected ? (
        <div>
          <span style={{ fontSize: 26, fontWeight: 700 }}>{usd(r.total)}</span>{" "}
          {r.pct != null && (
            <span style={{ color: r.pct > 0 ? (r.pct > 10 ? "#b91c1c" : "#b45309") : "#15803d", fontWeight: 600 }}>
              {r.pct > 0 ? "▲" : "▼"} {Math.abs(r.pct).toFixed(1)}%
            </span>
          )}
        </div>
      ) : <div><span className="pill pending">Not connected</span></div>}

      {connected && <Spark data={r.trend} />}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.4fr 1fr", gap: 8 }}>
        <div><div className="muted">Accounts</div><b>{r.active_accounts}/{r.accounts}</b></div>
        <div><div className="muted">Security</div><ScoreBar score={r.security_score} /></div>
        <div><div className="muted">Savings / mo</div><b>{usd(r.monthly_savings)}</b></div>
      </div>

      <div style={{ color: budgetColor, fontWeight: 600 }}>
        {budgetLabel}{r.budget_pct != null ? ` · ${r.budget_pct}% used` : ""}
      </div>
    </div>
  );
}

export default function ClientBoxes({ days, onOpen }) {
  const [sort, setSort] = useState("spend");
  const [rows, error] = useLoad(() => getClients(days), [days]);
  if (!rows) return <Status error={error} />;

  const list = rows
    .map((r) => ({ ...r, pct: r.total != null && r.prev_total ? ((r.total - r.prev_total) / r.prev_total) * 100 : null }))
    .sort(SORTS[sort][1]);
  const total = list.reduce((a, r) => a + (r.total || 0), 0);
  const savings = list.reduce((a, r) => a + (r.monthly_savings || 0), 0);

  return (
    <>
      <div className="kpis">
        <Kpi label={`Spend, last ${days} days`} value={usd(total)} note={`${list.length} client${list.length === 1 ? "" : "s"} in view`} />
        <Kpi label="Savings opportunity / month" value={usd(savings)} note="Across the clients shown" tone={savings ? "down" : ""} />
      </div>
      <div className="card">
        <span className="muted">Sort by </span>
        <select value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort clients">
          {Object.entries(SORTS).map(([k, [label]]) => <option key={k} value={k}>{label}</option>)}
        </select>
        <span className="muted"> · click a box for the client's detail</span>
      </div>
      {list.length === 0
        ? <div className="card empty">No clients to show.</div>
        : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(290px,1fr))", gap: 16 }}>
            {list.map((r) => <ClientBox key={r.customer_code} r={r} onOpen={onOpen} />)}
          </div>
        )}
    </>
  );
}

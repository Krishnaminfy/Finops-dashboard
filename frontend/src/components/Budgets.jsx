import { useState } from "react";
import { getBudgets, saveBudget } from "../apiExtra";
import { Kpi, Status, usd, useLoad } from "./ui";

const STATUS = {
  over: ["Over budget", "#b91c1c"], at_risk: ["At risk", "#b45309"],
  on_track: ["On track", "#15803d"], no_budget: ["No budget set", "#64748b"],
};

export default function Budgets({ canEdit = true }) {
  const [tick, setTick] = useState(0);
  const [rows, error] = useLoad(() => getBudgets(), [tick]);
  const [edit, setEdit] = useState({}); // client -> text typed in the box
  const [err, setErr] = useState("");
  if (!rows) return <Status error={error} />;

  const save = async (code) => {
    setErr("");
    try {
      await saveBudget(code, Number(edit[code]));
      setEdit((e) => { const n = { ...e }; delete n[code]; return n; });
      setTick((t) => t + 1);
    } catch (e) {
      setErr(e.message);
    }
  };

  const withBudget = rows.filter((r) => r.budget != null);
  const over = rows.filter((r) => r.status === "over").length;
  const risk = rows.filter((r) => r.status === "at_risk").length;
  const month = rows[0]?.month ?? "";

  return (
    <>
      <div className="kpis">
        <Kpi label={`Budgeted, ${month}`} value={usd(withBudget.reduce((a, r) => a + r.budget, 0))} note={`${withBudget.length} of ${rows.length} clients have a budget`} />
        <Kpi label="Spent so far" value={usd(withBudget.reduce((a, r) => a + r.mtd, 0))} note="Clients with a budget, month to date" />
        <Kpi label="Over budget" value={over} tone={over ? "up" : ""} note="Already above the monthly budget" />
        <Kpi label="At risk" value={risk} tone={risk ? "up" : ""} note="Forecast to exceed the budget" />
      </div>

      <div className="card">
        <h3>Monthly budget by client</h3>
        <p className="muted">
          Forecast = spend so far ÷ days of data × days in the month (a simple run-rate). Data lags about 2 days.
          {canEdit ? "Set a budget to 0 to remove it." : "Budgets are set by the FinOps team (view only)."}
        </p>
        {err && <p style={{ color: "crimson" }}>{err}</p>}
        <div className="scroll">
          <table>
            <thead>
              <tr><th>Client</th><th>PMO</th><th>Monthly budget</th><th className="r">Spent so far</th><th className="r">Forecast</th>
                  <th>Used</th><th>Status</th><th className="r">Last month</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const [label, color] = STATUS[r.status];
                const typed = edit[r.customer_code];
                return (
                  <tr key={r.customer_code}>
                    <td className="code">{r.customer_code}</td>
                    <td>{r.pmo_name || "Unassigned"}</td>
                    <td>
                      {canEdit ? (
                        <>
                          <input type="number" min="0" style={{ width: 110 }} placeholder="e.g. 20000"
                                 value={typed ?? (r.budget ?? "")}
                                 onChange={(e) => setEdit((x) => ({ ...x, [r.customer_code]: e.target.value }))} />{" "}
                          <button disabled={typed === undefined || typed === ""} onClick={() => save(r.customer_code)}>Save</button>
                        </>
                      ) : (r.budget == null ? "—" : usd(r.budget))}
                    </td>
                    <td className="r">{usd(r.mtd)}</td>
                    <td className="r" style={{ color: r.status === "at_risk" || r.status === "over" ? color : undefined }}>{usd(r.forecast)}</td>
                    <td>
                      {r.pct_used == null ? "—" : (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                          <span style={{ width: 90, height: 8, background: "#e5e9f0", borderRadius: 4, overflow: "hidden", display: "inline-block" }}>
                            <span style={{ display: "block", width: `${Math.min(100, r.pct_used)}%`, height: "100%", background: color }} />
                          </span>
                          {r.pct_used}%
                        </span>
                      )}
                    </td>
                    <td style={{ color, fontWeight: 600 }}>{label}</td>
                    <td className="r">{r.previous_month == null ? "—" : usd(r.previous_month)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
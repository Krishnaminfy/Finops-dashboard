import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { getAccounts, getMonthly } from "../apiExtra";
import { Kpi, Status, usd, useLoad } from "./ui";

export default function CostExplorer({ customers = [] }) {
  const [accounts] = useLoad(() => getAccounts(30), []);
  const [client, setClient] = useState("");      // "" = all clients
  const [selected, setSelected] = useState([]);  // account ids; empty = every account in scope
  const [groupBy, setGroupBy] = useState("service");

  const scoped = (accounts || []).filter((a) => !client || a.customer_code === client);
  const toggle = (id) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const changeClient = (c) => { setClient(c); setSelected([]); };

  const [data, error] = useLoad(
    () => getMonthly({ customerCode: client, accountIds: selected, groupBy }),
    [client, selected.join(","), groupBy]
  );

  const scopeText = selected.length
    ? `${selected.length} account${selected.length === 1 ? "" : "s"} selected`
    : `All ${scoped.length} accounts${client ? ` of ${client}` : ""}`;

  const controls = (
    <div className="card">
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
        <label>
          <span className="muted">Client </span>
          <select value={client} onChange={(e) => changeClient(e.target.value)} aria-label="Client">
            <option value="">All clients</option>
            {customers.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
          </select>
        </label>
        <label>
          <span className="muted">Group by </span>
          <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)} aria-label="Group by">
            <option value="service">Service</option>
            <option value="account">Account</option>
          </select>
        </label>
        <span className="muted">{scopeText}</span>
      </div>

      {scoped.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <div style={{ marginBottom: 6 }}>
            <span className="muted">Accounts (leave empty for all) </span>
            <button onClick={() => setSelected(scoped.map((a) => a.account_id))}>Select all</button>{" "}
            <button onClick={() => setSelected([])} disabled={!selected.length}>Clear</button>
          </div>
          <div style={{ maxHeight: 150, overflow: "auto", display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(280px,1fr))", gap: 4 }}>
            {scoped.map((a) => (
              <label key={a.account_id} style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input type="checkbox" checked={selected.includes(a.account_id)} onChange={() => toggle(a.account_id)} />
                <span>{a.account_name || a.account_id} <span className="muted">({a.account_id}){!client ? ` · ${a.customer_code}` : ""}</span></span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );

  if (!data) return <>{controls}<Status error={error} /></>;
  if (!data.months.length) return <>{controls}<div className="card empty">No cost data for this selection yet.</div></>;

  const last = data.months[data.months.length - 1];
  return (
    <>
      {controls}
      <div className="kpis">
        <Kpi label={`Total, ${data.months.length} months`} value={usd(data.total)} note="Sum of the months shown" />
        <Kpi label={last.label} value={usd(last.cost)} note={last.partial ? "Month to date (data lags about 2 days)" : "Full month"} />
      </div>
      <div className="card">
        <h3>Monthly cost</h3>
        <ResponsiveContainer width="100%" height={280}>
          <BarChart data={data.months} margin={{ left: -10, right: 8, top: 8 }}>
            <CartesianGrid stroke="#e5e9f0" vertical={false} />
            <XAxis dataKey="label" tick={{ fontSize: 12 }} tickLine={false} axisLine={false} />
            <YAxis tick={{ fontSize: 12 }} tickLine={false} axisLine={false} tickFormatter={(v) => `$${v}`} />
            <Tooltip formatter={(v) => usd(v)} />
            <Bar dataKey="cost" radius={[4, 4, 0, 0]}>
              {data.months.map((m) => <Cell key={m.month} fill={m.partial ? "#93c5fd" : "#2563eb"} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="card">
        <h3>Cost by {groupBy}, month wise</h3>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>{groupBy === "service" ? "Service" : "Account"}</th>
                {data.months.map((m) => <th key={m.month} className="r">{m.label}{m.partial ? " (MTD)" : ""}</th>)}
                <th className="r">Total</th>
              </tr>
            </thead>
            <tbody>
              {data.groups.map((g) => (
                <tr key={g.key}>
                  <td>{g.label}</td>
                  {data.months.map((m) => <td key={m.month} className="r">{usd(g.months[m.month] || 0)}</td>)}
                  <td className="r">{usd(g.total)}</td>
                </tr>
              ))}
              <tr>
                <td><b>Total</b></td>
                {data.months.map((m) => <td key={m.month} className="r"><b>{usd(m.cost)}</b></td>)}
                <td className="r"><b>{usd(data.total)}</b></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
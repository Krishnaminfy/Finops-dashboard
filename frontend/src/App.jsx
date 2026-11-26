import { useEffect, useState } from "react";
import {
  AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid,
  PieChart, Pie, Cell,
} from "recharts";
import { getCustomers, getCosts, getOverview } from "./api";

const COLORS = ["#2563eb", "#0ea5e9", "#14b8a6", "#f59e0b", "#8b5cf6", "#94a3b8"];
const ALERT_PCT = 10; // flag clients whose spend rose more than this
const NAV = ["Overview", "Dashboard", "Cost explorer", "Accounts", "Budgets", "Recommendations"];
const usd = (n) => n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const pctChange = (cur, prev) => (cur == null || !prev ? null : ((cur - prev) / prev) * 100);

function Kpi({ label, value, note, tone }) {
  return (
    <div className="card kpi">
      <span className="muted">{label}</span>
      <strong>{value}</strong>
      <span className={`note ${tone || ""}`}>{note}</span>
    </div>
  );
}

function Flag({ pct }) {
  if (pct === null) return <span className="muted">n/a</span>;
  const cls = pct > ALERT_PCT ? "high" : pct > 0 ? "up" : "down";
  return (
    <span className={`flag ${cls}`}>
      {pct > 0 ? "▲" : "▼"} {Math.abs(pct).toFixed(1)}%{pct > ALERT_PCT ? " ⚑" : ""}
    </span>
  );
}

function useLoad(loader, deps) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setData(null); setError("");
    loader().then(setData).catch((e) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return [data, error];
}

const Status = ({ error }) => (
  <div className={`card empty ${error ? "err" : ""}`}>
    {error ? `${error}. Check that the API is running and try again.` : "Loading…"}
  </div>
);

function Overview({ days, onOpen }) {
  const [rows, error] = useLoad(() => getOverview(days), [days]);
  if (!rows) return <Status error={error} />;

  const list = rows.map((r) => ({ ...r, pct: pctChange(r.total, r.prev_total) }))
    .sort((a, b) => (b.pct ?? -999) - (a.pct ?? -999));
  const total = list.reduce((a, r) => a + (r.total || 0), 0);
  const flagged = list.filter((r) => r.pct !== null && r.pct > ALERT_PCT).length;
  const accounts = list.reduce((a, r) => a + r.accounts, 0);

  return (
    <>
      <div className="kpis">
        <Kpi label={`Total spend, last ${days} days`} value={usd(total)} note={`${list.length} clients, ${accounts} accounts`} />
        <Kpi label="Clients with a spend increase" value={flagged} note={`More than ${ALERT_PCT}% vs previous ${days} days`} tone={flagged ? "up" : ""} />
      </div>
      <div className="card">
        <h3>Clients</h3>
        <div className="scroll">
          <table>
            <thead>
              <tr><th>Client</th><th className="r">Accounts</th><th className="r">Spend</th><th className="r">Previous</th><th className="r">Change</th></tr>
            </thead>
            <tbody>
              {list.map((r) => (
                <tr key={r.customer_code} className="click" tabIndex={0}
                    onClick={() => onOpen(r.customer_code)}
                    onKeyDown={(e) => e.key === "Enter" && onOpen(r.customer_code)}>
                  <td className="code">{r.customer_code}</td>
                  <td className="r">{r.accounts}</td>
                  <td className="r">{r.total == null ? "—" : usd(r.total)}</td>
                  <td className="r">{r.prev_total == null ? "—" : usd(r.prev_total)}</td>
                  <td className="r">
                    {r.total == null ? <span className="pill pending">Not connected</span> : <Flag pct={r.pct} />}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

function Dashboard({ customer, days }) {
  const [data, error] = useLoad(() => getCosts(customer.code, days), [customer.code, days]);

  if (customer.status !== "active")
    return <div className="card empty">This client isn't connected yet. Finish onboarding to see costs.</div>;
  if (!data) return <Status error={error} />;

  const total = data.daily.reduce((a, d) => a + d.cost, 0);
  const avg = total / days;
  const pct = pctChange(total, data.prevTotal);
  const top = data.byService[0];

  return (
    <>
      <div className="kpis">
        <Kpi label={`Spend, last ${days} days`} value={usd(total)}
             note={pct === null ? "No previous-period data" : `${pct >= 0 ? "▲" : "▼"} ${Math.abs(pct).toFixed(1)}% vs previous period`}
             tone={pct > 0 ? "up" : pct < 0 ? "down" : ""} />
        <Kpi label="Average per day" value={usd(avg)} note="Unblended cost" />
        <Kpi label="Projected next 30 days" value={usd(avg * 30)} note="Based on current daily average" />
        <Kpi label="Accounts" value={data.byAccount.length} note={top ? `Top service: ${top.service.replace("Amazon ", "")}` : ""} />
      </div>

      <div className="grid">
        <div className="card">
          <h3>Daily spend</h3>
          <ResponsiveContainer width="100%" height={260}>
            <AreaChart data={data.daily} margin={{ left: -10, right: 8, top: 8 }}>
              <defs>
                <linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#2563eb" stopOpacity={0.25} />
                  <stop offset="100%" stopColor="#2563eb" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="#e5e9f0" vertical={false} />
              <XAxis dataKey="date" tick={{ fontSize: 12 }} tickLine={false} axisLine={false} interval="preserveStartEnd" />
              <YAxis tick={{ fontSize: 12 }} tickLine={false} axisLine={false} tickFormatter={(v) => `$${v}`} />
              <Tooltip formatter={(v) => usd(v)} />
              <Area type="monotone" dataKey="cost" stroke="#2563eb" strokeWidth={2} fill="url(#g)" />
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <div className="card">
          <h3>Spend by service</h3>
          <ResponsiveContainer width="100%" height={260}>
            <PieChart>
              <Pie data={data.byService} dataKey="cost" nameKey="service" innerRadius={60} outerRadius={95} paddingAngle={2}>
                {data.byService.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
              </Pie>
              <Tooltip formatter={(v) => usd(v)} />
            </PieChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="card">
        <h3>Spend by account</h3>
        <div className="scroll">
          <table>
            <thead><tr><th>Account</th><th>Account ID</th><th className="r">Cost</th><th className="r">Share</th></tr></thead>
            <tbody>
              {data.byAccount.map((a) => (
                <tr key={a.account_id}>
                  <td>{a.account_name || "—"}</td>
                  <td>{a.account_id}</td>
                  <td className="r">{usd(a.cost)}</td>
                  <td className="r">{((a.cost / total) * 100).toFixed(1)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3>Service breakdown</h3>
        <div className="scroll">
          <table>
            <thead><tr><th>Service</th><th className="r">Cost</th><th className="r">Share</th></tr></thead>
            <tbody>
              {data.byService.map((s, i) => (
                <tr key={s.service}>
                  <td><span className="dot" style={{ background: COLORS[i % COLORS.length] }} />{s.service}</td>
                  <td className="r">{usd(s.cost)}</td>
                  <td className="r">{((s.cost / total) * 100).toFixed(1)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

function Accounts({ customers }) {
  return (
    <div className="card">
      <h3>Connected clients</h3>
      <div className="scroll">
        <table>
          <thead><tr><th>Client</th><th className="r">Accounts</th><th className="r">Active</th><th>Status</th><th>Last sync</th></tr></thead>
          <tbody>
            {customers.map((c) => (
              <tr key={c.code}>
                <td className="code">{c.code}</td>
                <td className="r">{c.accounts}</td>
                <td className="r">{c.active_accounts}</td>
                <td><span className={`pill ${c.status}`}>{c.status}</span></td>
                <td>{c.last_sync ? new Date(c.last_sync).toLocaleString() : "Never"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function App() {
  const [page, setPage] = useState("Overview");
  const [customers, setCustomers] = useState([]);
  const [code, setCode] = useState(null);
  const [days, setDays] = useState(30);
  const [error, setError] = useState("");

  useEffect(() => {
    getCustomers()
      .then((c) => { setCustomers(c); setCode(c[0]?.code ?? null); })
      .catch((e) => setError(e.message));
  }, []);

  const customer = customers.find((c) => c.code === code);
  const open = (c) => { setCode(c); setPage("Dashboard"); };

  let body;
  if (error) body = <Status error={error} />;
  else if (!customer) body = <Status />;
  else if (page === "Overview") body = <Overview days={days} onOpen={open} />;
  else if (page === "Dashboard") body = <Dashboard customer={customer} days={days} />;
  else if (page === "Accounts") body = <Accounts customers={customers} />;
  else body = <div className="card empty">{page} is planned for a later phase.</div>;

  return (
    <div className="shell">
      <aside>
        <div className="brand">Minfy FinOps</div>
        <nav>
          {NAV.map((n) => (
            <button key={n} className={n === page ? "on" : ""} onClick={() => setPage(n)}>{n}</button>
          ))}
        </nav>
      </aside>
      <main>
        <header>
          <h2>{page}</h2>
          <div className="controls">
            {page === "Dashboard" && (
              <select value={code ?? ""} onChange={(e) => setCode(e.target.value)} aria-label="Client">
                {customers.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
              </select>
            )}
            <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Date range">
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
              <option value={90}>Last 90 days</option>
            </select>
          </div>
        </header>
        {body}
      </main>
    </div>
  );
}

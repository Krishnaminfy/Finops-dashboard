import { useCallback, useEffect, useState } from "react";
import {
  AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid,
  PieChart, Pie, Cell,
} from "recharts";
import { getAccounts, getCosts, getCustomers, getOverview, getPmos, getSummary, setScope } from "./apiExtra";
import ClientBoxes from "./components/ClientBoxes";
import ViewSwitcher from "./components/ViewSwitcher";
import Onboarding from "./components/Onboarding";
import CostExplorer from "./components/CostExplorer";
import Security from "./components/Security";
import Recommendations from "./components/Recommendations";
import Inventory from "./components/Inventory";
import Budgets from "./components/Budgets";
import { COLORS, Kpi, Status, usd, useLoad } from "./components/ui";


import ChatWidget from "./components/ChatWidget";

const ALERT_PCT = 10; // flag clients whose spend rose more than this
const NAV = ["Overview", "Dashboard", "Cost explorer", "Accounts", "Inventory", "Security", "Recommendations", "Budgets", "Onboarding"];
const DATE_PAGES = ["Overview", "Dashboard", "Accounts"]; // pages that use the date-range selector
const pctChange = (cur, prev) => (cur == null || !prev ? null : ((cur - prev) / prev) * 100);

function Flag({ pct }) {
  if (pct === null) return <span className="muted">n/a</span>;
  const cls = pct > ALERT_PCT ? "high" : pct > 0 ? "up" : "down";
  return (
    <span className={`flag ${cls}`}>
      {pct > 0 ? "▲" : "▼"} {Math.abs(pct).toFixed(1)}%{pct > ALERT_PCT ? " ⚑" : ""}
    </span>
  );
}

function Overview({ days, onOpen }) {
  const [rows, error] = useLoad(() => getOverview(days), [days]);
  const [sum] = useLoad(() => getSummary(), []);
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
        {sum && <Kpi label="Avg security score" value={sum.avg_security_score ?? "—"}
                     note={`${sum.accounts_scanned} of ${sum.accounts_total} accounts scanned · ${sum.critical_high_open} critical/high open`}
                     tone={sum.avg_security_score != null && sum.avg_security_score < 60 ? "up" : ""} />}
        {sum && <Kpi label="Savings opportunity / month" value={usd(sum.monthly_savings)}
                     note="Unattached EBS, idle Elastic IPs" tone={sum.monthly_savings ? "down" : ""} />}
        {sum && <Kpi label="Budgets over / at risk" value={sum.budgets_over + sum.budgets_at_risk}
                     note={`${sum.budgets_set} budgets set`} tone={sum.budgets_over + sum.budgets_at_risk ? "up" : ""} />}
      </div>
      <div className="card">
        <h3>Clients</h3>
        <div className="scroll">
          <table>
            <thead>
              <tr><th>Client</th><th>PMO</th><th className="r">Accounts</th><th className="r">Spend</th><th className="r">Previous</th><th className="r">Change</th></tr>
            </thead>
            <tbody>
              {list.map((r) => (
                <tr key={r.customer_code} className="click" tabIndex={0}
                    onClick={() => onOpen(r.customer_code)}
                    onKeyDown={(e) => e.key === "Enter" && onOpen(r.customer_code)}>
                  <td className="code">{r.customer_code}</td>
                  <td>{r.pmo_name || "Unassigned"}</td>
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

function Dashboard({ customer, days, onOnboard }) {
  const [data, error] = useLoad(() => getCosts(customer.code, days), [customer.code, days]);

  if (customer.status !== "active")
    return (
      <div className="card empty">
        This client isn't connected yet. Finish onboarding to see costs.{" "}
        {onOnboard && <button onClick={onOnboard}>Go to Onboarding</button>}
      </div>
    );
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

function Accounts({ days }) {
  const [rows, error] = useLoad(() => getAccounts(days), [days]);
  if (!rows) return <Status error={error} />;
  const total = rows.reduce((a, r) => a + (r.cost || 0), 0);
  return (
    <div className="card">
      <h3>AWS accounts <span className="muted">· last {days} days · {usd(total)}</span></h3>
      <div className="scroll">
        <table>
          <thead>
            <tr><th>Account</th><th>Account ID</th><th>Client</th><th>PMO</th><th>Status</th><th className="r">Spend</th><th>Last sync</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.account_id}>
                <td>{r.account_name || "—"}</td>
                <td>{r.account_id}</td>
                <td className="code">{r.customer_code}</td>
                <td>{r.pmo_name || "Unassigned"}</td>
                <td><span className={`pill ${r.status}`}>{r.status}</span></td>
                <td className="r">{r.cost == null ? "—" : usd(r.cost)}</td>
                <td>{r.last_sync ? new Date(r.last_sync).toLocaleString() : "Never"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const VIEW_KEY = "finops-view";
const loadView = () => {
  try {
    const v = JSON.parse(localStorage.getItem(VIEW_KEY));
    if (v && ["finops", "management", "pmo"].includes(v.role)) return { role: v.role, pmos: Array.isArray(v.pmos) ? v.pmos : [] };
  } catch { /* no saved view */ }
  return { role: "finops", pmos: [] };
};

export default function App() {
  const [page, setPage] = useState("Overview");
  const [view, setView] = useState(loadView); // {role: finops | management | pmo, pmos: [emails]}
  const [pmos, setPmos] = useState([]);
  const [customers, setCustomers] = useState([]);
  const [client, setClient] = useState(null);  // client opened from the Dashboard boxes
  const [days, setDays] = useState(30);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);

  // PMO view filter: sent with every API call. Set during render so it is in place before any page loads data.
  const scope = view.role === "pmo" ? (view.pmos.length ? view.pmos.join(",") : "__none__") : "";
  setScope(scope);

  useEffect(() => { try { localStorage.setItem(VIEW_KEY, JSON.stringify(view)); } catch { /* ignore */ } }, [view]);
  useEffect(() => { getPmos().then(setPmos).catch(() => {}); }, [view.role]);

  // reusable, so Onboarding can refresh the client list after a sync finishes
  const loadCustomers = useCallback(
    () =>
      getCustomers()
        .then((c) => {
          setCustomers(c);
          setClient((prev) => (prev && c.some((x) => x.code === prev) ? prev : null));
          setLoaded(true);
        })
        .catch((e) => setError(e.message)),
    []
  );
  const refresh = () => { loadCustomers(); getPmos().then(setPmos).catch(() => {}); };
  useEffect(() => { setError(""); loadCustomers(); }, [loadCustomers, scope]);

  // Only the FinOps team onboards clients. (UI only for now; the server will enforce it with the login page.)
  const canOnboard = view.role === "finops";
  const nav = canOnboard ? NAV : NAV.filter((n) => n !== "Onboarding");
  useEffect(() => { if (page === "Onboarding" && !canOnboard) setPage("Overview"); }, [canOnboard, page]);

  const customer = customers.find((c) => c.code === client);
  const open = (c) => { setClient(c); setPage("Dashboard"); };
  const goPage = (n) => { setPage(n); if (n === "Dashboard") setClient(null); };

  let body;
  if (error) body = <Status error={error} />;
  else if (!loaded) body = <Status />;
  else if (page === "Onboarding") body = <Onboarding customers={customers} onDone={refresh} />;
  else if (!customers.length) body = (
    <div className="card empty">
      {view.role === "pmo"
        ? (view.pmos.length ? "The selected PMO(s) have no clients yet." : "Select one or more PMOs in the View selector to see their clients.")
        : <>No clients yet. {canOnboard && <button onClick={() => setPage("Onboarding")}>Connect your first account</button>}</>}
    </div>
  );
  else if (page === "Overview") body = <Overview days={days} onOpen={open} />;
  else if (page === "Dashboard") body = customer ? (
    <>
      <div className="card">
        <button onClick={() => setClient(null)}>← All clients</button>{" "}
        <b className="code">{customer.code}</b> <span className="muted">PMO: {customer.pmo_name || "Unassigned"}</span>
      </div>
      <Dashboard customer={customer} days={days} onOnboard={canOnboard ? () => setPage("Onboarding") : null} />
    </>
  ) : <ClientBoxes days={days} onOpen={open} />;
  else if (page === "Accounts") body = <Accounts days={days} />;
  else if (page === "Cost explorer") body = <CostExplorer customers={customers} />;
  else if (page === "Inventory") body = <Inventory customers={customers} />;
  else if (page === "Security") body = <Security customers={customers} />;
  else if (page === "Recommendations") body = <Recommendations goTo={goPage} />;
  else if (page === "Budgets") body = <Budgets canEdit={view.role === "finops"} />;
  else body = <div className="card empty">{page} is planned for a later phase.</div>;

  return (
    <div className="shell">
      <aside>
        <div className="brand">FinOps and Security</div>
        <nav>
          {nav.map((n) => (
            <button key={n} className={n === page ? "on" : ""} onClick={() => goPage(n)}>{n}</button>
          ))}
        </nav>
      </aside>
      <main>
        <header>
          <h2>{page}</h2>
          <div className="controls">
            <ViewSwitcher view={view} setView={setView} pmos={pmos} />
            {DATE_PAGES.includes(page) && (
              <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Date range">
                <option value={7}>Last 7 days</option>
                <option value={30}>Last 30 days</option>
                <option value={90}>Last 90 days</option>
              </select>
            )}
          </div>
        </header>
        {/* the key remounts the page when the view changes, so it reloads with the new filter */}
        <div key={`${view.role}|${scope}`}>{body}</div>
      </main>
      <ChatWidget />
    </div>
  );
}
import { useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { getSecurityDetail, getSecurityOverview } from "../apiExtra";
import { Kpi, ScoreBar, Sev, Status, ago, scoreColor, useLoad } from "./ui";
import { useScan } from "./useScan";

const CHECK_TEXT = { pass: "✓ Pass", fail: "✗ Fail", skipped: "Skipped (permission missing)", na: "Not applicable" };

function SecurityDetail({ accountId, onClose, onChanged }) {
  const [tick, setTick] = useState(0);
  const [d, error] = useLoad(() => getSecurityDetail(accountId), [accountId, tick]);
  const scan = useScan(accountId, () => { setTick((t) => t + 1); onChanged(); });

  if (!d) return <Status error={error} />;
  const L = d.latest;
  const title = `${d.account.account_name || d.account.account_id} · ${d.account.customer_code}`;

  return (
    <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <h3 style={{ margin: 0 }}>{title}</h3>
        <div>
          <button onClick={scan.start} disabled={scan.running || !d.account.connected}
                  title={d.account.connected ? "" : "Demo account: connect it through Onboarding to run real scans"}>
            {scan.running ? "Scanning…" : "Run fresh scan"}
          </button>{" "}
          <button onClick={onClose}>Close</button>
        </div>
      </div>
      {scan.running && <p className="muted">Scanning the account's regions. This usually takes 1 to 3 minutes.</p>}
      {(scan.error || scan.run?.status === "failed") && <p style={{ color: "crimson" }}>{scan.error || scan.run.error}</p>}

      {d.scan_note && (
        <p className="muted">
          Scan note: {d.scan_note}. If this mentions AccessDenied or Unauthorized, update the role's permissions policy in that AWS account.
        </p>
      )}

      {!L ? <p className="muted">This account has not been scanned yet.</p> : (
        <>
          <p className="muted">
            Last scan {ago(L.scanned_at)}. Score = severity-weighted share of resources passing the checks below
            ({L.checks_passed} of {L.checks_total} checks fully passing).
          </p>

          {d.history.length > 1 && (
            <ResponsiveContainer width="100%" height={180}>
              <LineChart data={d.history.map((h) => ({ ...h, label: new Date(h.scanned_at).toLocaleDateString() }))}
                         margin={{ left: -10, right: 8, top: 8 }}>
                <CartesianGrid stroke="#e5e9f0" vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 12 }} tickLine={false} axisLine={false} />
                <YAxis domain={[0, 100]} tick={{ fontSize: 12 }} tickLine={false} axisLine={false} />
                <Tooltip />
                <Line type="monotone" dataKey="score" stroke={scoreColor(L.score)} strokeWidth={2} dot />
              </LineChart>
            </ResponsiveContainer>
          )}

          <h4>Checks</h4>
          <div className="scroll">
            <table>
              <thead><tr><th>Check</th><th>Severity</th><th>Result</th><th className="r">Failing / checked</th></tr></thead>
              <tbody>
                {L.checks.map((c) => (
                  <tr key={c.check_id}>
                    <td>{c.title}</td>
                    <td><Sev level={c.severity} /></td>
                    <td style={{ color: c.status === "fail" ? "#b91c1c" : c.status === "pass" ? "#15803d" : undefined }}>{CHECK_TEXT[c.status]}</td>
                    <td className="r">{c.status === "skipped" || c.status === "na" ? "—" : `${c.failed} / ${c.total}`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h4>AWS Security Hub</h4>
          {L.hub_enabled === true && (
            <p>
              Control score <b>{L.hub_score ?? "n/a"}</b> (approximate) · open failed findings: {" "}
              <Sev level="critical" /> {L.hub_critical} · <Sev level="high" /> {L.hub_high} · <Sev level="medium" /> {L.hub_medium} · <Sev level="low" /> {L.hub_low}
            </p>
          )}
          {L.hub_enabled !== true && <p className="muted">{L.hub_note || "Security Hub status is unknown."}</p>}
          {L.hub_enabled === true && L.hub_note && <p className="muted">{L.hub_note}</p>}

          <h4>Open findings ({d.findings.length})</h4>
          {d.findings.length === 0 ? <p className="muted">No failing resources found.</p> : (
            <div className="scroll">
              <table>
                <thead><tr><th>Severity</th><th>Issue</th><th>Resource</th><th>Region</th><th>Detail</th><th>First seen</th></tr></thead>
                <tbody>
                  {d.findings.slice(0, 100).map((f) => (
                    <tr key={`${f.check_id}${f.region}${f.resource_id}`}>
                      <td><Sev level={f.severity} /></td>
                      <td>{f.title}</td>
                      <td>{f.resource_id}</td>
                      <td>{f.region}</td>
                      <td>{f.detail}</td>
                      <td>{ago(f.first_seen)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {d.findings.length > 100 && <p className="muted">Showing the 100 most severe findings.</p>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function Security({ customers = [] }) {
  const [client, setClient] = useState("");
  const [tick, setTick] = useState(0);
  const [open, setOpen] = useState(null);
  const [rows, error] = useLoad(() => getSecurityOverview(client), [client, tick]);
  if (!rows) return <Status error={error} />;

  const scanned = rows.filter((r) => r.score != null);
  const avg = scanned.length ? Math.round(scanned.reduce((a, r) => a + r.score, 0) / scanned.length) : null;
  const crit = rows.reduce((a, r) => a + (r.critical || 0), 0);
  const high = rows.reduce((a, r) => a + (r.high || 0), 0);
  const weakest = [...scanned].sort((a, b) => a.score - b.score)[0];
  const sorted = [...rows].sort((a, b) => (a.score ?? 999) - (b.score ?? 999));

  return (
    <>
      <div className="card">
        <label>
          <span className="muted">Client </span>
          <select value={client} onChange={(e) => { setClient(e.target.value); setOpen(null); }} aria-label="Client">
            <option value="">All clients</option>
            {customers.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
          </select>
        </label>
      </div>

      <div className="kpis">
        <Kpi label="Average security score" value={avg == null ? "—" : avg} tone={avg != null && avg < 60 ? "up" : ""}
             note={`${scanned.length} of ${rows.length} accounts scanned`} />
        <Kpi label="Critical findings" value={crit} tone={crit ? "up" : ""} note="Failing resources, all accounts" />
        <Kpi label="High findings" value={high} tone={high ? "up" : ""} note="Failing resources, all accounts" />
        <Kpi label="Weakest account" value={weakest ? weakest.score : "—"}
             note={weakest ? `${weakest.account_name || weakest.account_id} · ${weakest.customer_code}` : "No scans yet"} />
      </div>

      <div className="card">
        <h3>Accounts</h3>
        <p className="muted">Click an account for its checks, findings and score trend.</p>
        <div className="scroll">
          <table>
            <thead>
              <tr><th>Account</th><th>Client</th><th>PMO</th><th>Score</th><th className="r">Critical</th><th className="r">High</th>
                  <th className="r">Medium</th><th className="r">Low</th><th>Security Hub</th><th>Last scan</th></tr>
            </thead>
            <tbody>
              {sorted.map((r) => (
                <tr key={r.account_id} className="click" tabIndex={0} onClick={() => setOpen(r.account_id)}
                    onKeyDown={(e) => e.key === "Enter" && setOpen(r.account_id)}>
                  <td>{r.account_name || r.account_id}</td>
                  <td className="code">{r.customer_code}</td>
                  <td>{r.pmo_name || "Unassigned"}</td>
                  <td><ScoreBar score={r.score} /></td>
                  <td className="r">{r.critical}</td><td className="r">{r.high}</td>
                  <td className="r">{r.medium}</td><td className="r">{r.low}</td>
                  <td>{r.hub_enabled === true ? `On${r.hub_score != null ? ` · ${r.hub_score}` : ""}` : r.hub_enabled === false ? "Off" : "—"}</td>
                  <td>{ago(r.scanned_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {open && <SecurityDetail accountId={open} onClose={() => setOpen(null)} onChanged={() => setTick((t) => t + 1)} />}
    </>
  );
}
import { useState } from "react";
import { getAccounts, getRecommendationsMulti } from "../apiExtra";
import { Kpi, ScoreBar, Status, ago, usd2, useLoad } from "./ui";
import { useScans } from "./useScan";

function Results({ accounts, goTo }) {
  const ids = accounts.map((a) => a.account_id);
  const connected = accounts.filter((a) => a.connected).map((a) => a.account_id);
  const demoCount = ids.length - connected.length;
  const [tick, setTick] = useState(0);
  const [answered, setAnswered] = useState(false); // has the user answered "fresh check?" yet
  const scans = useScans(connected, () => setTick((t) => t + 1));
  const [rec, error] = useLoad(() => getRecommendationsMulti(ids), [ids.join(","), tick]);

  const yes = () => { setAnswered(true); scans.start(); };
  const many = ids.length === 1 ? "this account" : `these ${ids.length} accounts`;

  const prompt = !scans.running && !answered && (
    <div className="card">
      <h3>Run a fresh check for {many}?</h3>
      <p className="muted">
        A fresh check reads each account with the read-only role and refreshes the savings opportunities and the
        security score (about 1 to 3 minutes per account; several run at once). If you choose No, the results from the
        last check are shown.
      </p>
      <button onClick={yes} disabled={!connected.length}>
        Yes, run a fresh check{connected.length > 1 ? ` (${connected.length} accounts)` : ""}
      </button>{" "}
      <button onClick={() => setAnswered(true)}>No, show last results</button>
      {demoCount > 0 && (
        <p className="muted">
          {demoCount === ids.length
            ? "These are demo accounts with no AWS role, so a fresh check is not available. Connect real accounts through Onboarding."
            : `${demoCount} demo account${demoCount === 1 ? " has" : "s have"} no AWS role and will be skipped.`}
        </p>
      )}
    </div>
  );

  const running = scans.running && (
    <div className="card">
      <h3>Checking the accounts… {scans.finished} of {scans.total} finished</h3>
      <p className="muted">Looking for unattached EBS volumes, idle Elastic IPs and security gaps across all regions. You can leave this page open.</p>
    </div>
  );

  const failures = (scans.error || scans.failed.length > 0) && (
    <div className="card err">
      {scans.error && <p style={{ color: "crimson" }}>{scans.error}</p>}
      {scans.failed.map((r) => <p key={r.account_id} style={{ color: "crimson" }}>Account {r.account_id}: {r.error}</p>)}
      <button onClick={scans.start}>Try again</button>
    </div>
  );

  if (!rec) return <>{prompt}{running}{failures}<Status error={error} /></>;

  const byCheck = {};
  rec.items.forEach((i) => {
    const g = (byCheck[i.check_id] ||= { title: i.title, count: 0, total: 0 });
    g.count += 1;
    g.total += i.monthly_savings || 0;
  });
  const scored = rec.accounts.filter((a) => a.score != null);
  const avg = scored.length ? Math.round(scored.reduce((s, a) => s + a.score, 0) / scored.length) : null;

  return (
    <>
      {prompt}{running}{failures}
      {!scans.running && answered && (
        <p className="muted">
          {rec.scanned_accounts} of {ids.length} account{ids.length === 1 ? "" : "s"} checked.{" "}
          <button onClick={yes} disabled={!connected.length}>Run a fresh check</button>
        </p>
      )}

      {rec.scanned_accounts > 0 && (
        <>
          <div className="kpis">
            <Kpi label="Potential savings per month" value={usd2(rec.total_monthly)} tone={rec.total_monthly ? "down" : ""} note="Estimated at list prices" />
            <Kpi label="Potential savings per year" value={usd2(rec.total_monthly * 12)} note={`${rec.items.length} opportunities`} />
            <div className="card kpi">
              <span className="muted">Average security score</span>
              <strong>{avg == null ? "—" : <ScoreBar score={avg} />}</strong>
              <span className="note"><button onClick={() => goTo("Security")}>Open Security</button></span>
            </div>
          </div>

          <div className="card">
            <h3>By account</h3>
            <div className="scroll">
              <table>
                <thead>
                  <tr><th>Account</th><th>Client</th><th>Last checked</th><th>Security score</th><th className="r">Opportunities</th><th className="r">Est. saving / month</th></tr>
                </thead>
                <tbody>
                  {rec.accounts.map((a) => (
                    <tr key={a.account_id}>
                      <td>{a.account_name || a.account_id} <span className="muted">({a.account_id})</span></td>
                      <td className="code">{a.customer_code}</td>
                      <td>
                        {a.scanned_at ? ago(a.scanned_at) : <span className="muted">Not checked yet</span>}
                        {a.note && <span title={a.note} style={{ color: "#b45309" }}> ⚠</span>}
                      </td>
                      <td><ScoreBar score={a.score} /></td>
                      <td className="r">{a.scanned_at ? a.items : "—"}</td>
                      <td className="r">{a.scanned_at ? usd2(a.monthly_savings) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted">⚠ means the last check was partial (for example a missing permission). Hover it for the reason.</p>
          </div>

          {rec.items.length === 0 ? (
            <div className="card empty">No savings opportunities found in the last check.</div>
          ) : (
            <>
              <div className="card">
                <h3>By type</h3>
                <div className="scroll">
                  <table>
                    <thead><tr><th>Opportunity</th><th className="r">Resources</th><th className="r">Est. saving / month</th></tr></thead>
                    <tbody>
                      {Object.entries(byCheck).map(([k, g]) => (
                        <tr key={k}><td>{g.title}</td><td className="r">{g.count}</td><td className="r">{usd2(g.total)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
              <div className="card">
                <h3>Resources to clean up</h3>
                <div className="scroll">
                  <table>
                    <thead><tr><th>Account</th><th>Opportunity</th><th>Resource</th><th>Region</th><th>Detail</th><th>Open for</th><th className="r">Est. saving / month</th></tr></thead>
                    <tbody>
                      {rec.items.map((i) => (
                        <tr key={`${i.account_id}${i.check_id}${i.region}${i.resource_id}`}>
                          <td>{i.account_name || i.account_id}</td><td>{i.title}</td><td>{i.resource_id}</td><td>{i.region}</td>
                          <td>{i.detail}</td><td>{ago(i.first_seen).replace(" ago", "")}</td>
                          <td className="r">{usd2(i.monthly_savings)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {rec.truncated && <p className="muted">Showing the 1,000 largest opportunities.</p>}
                <p className="muted">Savings are estimates from list prices (us-east-1). Always check a volume or IP is truly unused before deleting it.</p>
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}

export default function Recommendations({ goTo }) {
  const [accounts, error] = useLoad(() => getAccounts(30), []);
  const [client, setClient] = useState("");      // filter for the list below ("" = all clients)
  const [selected, setSelected] = useState([]);  // ticked account ids
  const [active, setActive] = useState(null);    // ids the user confirmed with the button
  if (!accounts) return <Status error={error} />;

  const clients = [...new Set(accounts.map((a) => a.customer_code))];
  const inView = accounts.filter((a) => !client || a.customer_code === client);
  const toggle = (id) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const chosen = active ? accounts.filter((a) => active.includes(a.account_id)) : [];

  return (
    <>
      <div className="card">
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
          <label>
            <span className="muted">Client </span>
            <select value={client} onChange={(e) => setClient(e.target.value)} aria-label="Client">
              <option value="">All clients</option>
              {clients.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <span>
            <button onClick={() => setSelected((s) => [...new Set([...s, ...inView.map((a) => a.account_id)])])}>Select all shown</button>{" "}
            <button onClick={() => setSelected([])} disabled={!selected.length}>Clear</button>
          </span>
          <span className="muted">{selected.length} account{selected.length === 1 ? "" : "s"} selected</span>
        </div>

        <div style={{ maxHeight: 200, overflow: "auto", marginTop: 10, display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(300px,1fr))", gap: 4 }}>
          {inView.map((a) => (
            <label key={a.account_id} style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <input type="checkbox" checked={selected.includes(a.account_id)} onChange={() => toggle(a.account_id)} />
              <span>
                {a.account_name || a.account_id} <span className="muted">({a.account_id}){!client ? ` · ${a.customer_code}` : ""}{a.connected ? "" : " · demo"}</span>
              </span>
            </label>
          ))}
        </div>

        <div style={{ marginTop: 12 }}>
          <button disabled={!selected.length} onClick={() => setActive([...selected])}>
            Show recommendations for {selected.length || ""} account{selected.length === 1 ? "" : "s"}
          </button>
        </div>
      </div>

      {chosen.length > 0
        ? <Results key={chosen.map((a) => a.account_id).join(",")} accounts={chosen} goTo={goTo} />
        : <div className="card empty">Tick one or more accounts, then choose "Show recommendations".</div>}
    </>
  );
}
import { useEffect, useState } from "react";

const API = import.meta.env.VITE_API_URL || "http://localhost:8000";

async function api(path, options) {
  let res;
  try {
    res = await fetch(`${API}${path}`, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
  } catch {
    throw new Error(
      `Cannot reach the API at ${API}. Check that the backend is running (and restarted after the latest main.py) and that CORS allows POST.`
    );
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

const json = (o) => JSON.stringify(o, null, 2);
const STEPS = ["ask", "name", "policy", "accounts", "sync"];
const LABELS = ["Start", "Client", "Create role", "Accounts", "Fetch data"];

function CopyBlock({ label, value }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value); // needs HTTPS or localhost
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* user can still select the text manually */
    }
  };
  return (
    <div style={{ marginBottom: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <b>{label}</b>
        <button onClick={copy}>{copied ? "Copied" : "Copy"}</button>
      </div>
      <pre style={{ background: "#0f172a", color: "#e2e8f0", padding: 12, borderRadius: 8,
                    overflow: "auto", fontSize: 12, margin: "8px 0 0" }}>{value}</pre>
    </div>
  );
}

export default function Onboarding({ customers = [], onDone }) {
  const [step, setStep] = useState("ask");
  const [name, setName] = useState("");
  const [existing, setExisting] = useState("");
  const [pmoName, setPmoName] = useState("");
  const [pmoEmail, setPmoEmail] = useState("");
  const [client, setClient] = useState(null);
  const [idsText, setIdsText] = useState("");
  const [results, setResults] = useState(null);
  const [rows, setRows] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const ids = [...new Set(idsText.split(/[\s,;]+/).filter(Boolean))];
  const canNext = name.trim() && pmoName.trim() && /\S+@\S+\.\S+/.test(pmoEmail);
  const base = client ? `/api/onboarding/clients/${encodeURIComponent(client.customer_code)}` : "";

  const run = async (fn) => {
    setError("");
    setBusy(true);
    try { await fn(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  };

  const startClient = (n, pmo = {}) => run(async () => {
    const c = await api("/api/onboarding/clients", { method: "POST", body: JSON.stringify({ name: n, ...pmo }) });
    setClient(c);
    setStep("policy");
  });

  const check = () => run(async () => {
    const r = await api(`${base}/verify`, { method: "POST", body: JSON.stringify({ account_ids: ids }) });
    setResults(r.results);
  });

  const connect = () => run(async () => {
    const r = await api(`${base}/connect`, { method: "POST", body: JSON.stringify({ account_ids: ids }) });
    setRows(r.results.filter((x) => x.ok).map((x) => ({ account_id: x.account_id, sync_status: "pending" })));
    setStep("sync");
  });

  // poll sync progress
  useEffect(() => {
    if (step !== "sync" || !client) return;
    let stop = false;
    const tick = async () => {
      try {
        const r = await api(`${base}/status`);
        if (stop) return;
        setRows(r.accounts);
        if (r.accounts.every((a) => ["active", "failed"].includes(a.sync_status))) {
          clearInterval(timer);
          onDone?.();
        }
      } catch (e) {
        setError(e.message);
      }
    };
    const timer = setInterval(tick, 3000);
    tick();
    return () => { stop = true; clearInterval(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  const allOk = results && results.length > 0 && results.every((r) => r.ok);
  const someOk = results && results.some((r) => r.ok);
  const reset = () => {
    setStep("ask"); setName(""); setExisting(""); setClient(null); setPmoName(""); setPmoEmail("");
    setIdsText(""); setResults(null); setRows([]); setError("");
  };

  return (
    <div className="card" style={{ maxWidth: 760 }}>
      <p className="muted">Step {STEPS.indexOf(step) + 1} of {STEPS.length}: {LABELS[STEPS.indexOf(step)]}</p>

      {step === "ask" && (
        <>
          <h3>Do you want to onboard a new client?</h3>
          <button onClick={() => setStep("name")}>Yes, onboard a new client</button>
          {customers.length > 0 && (
            <div style={{ marginTop: 20 }}>
              <p className="muted">Or add more AWS accounts to an existing client:</p>
              <select value={existing} onChange={(e) => setExisting(e.target.value)}>
                <option value="">Select client</option>
                {customers.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
              </select>{" "}
              <button disabled={!existing || busy} onClick={() => startClient(existing)}>Continue</button>
            </div>
          )}
        </>
      )}

      {step === "name" && (
        <>
          <h3>New client</h3>
          <label>Client name</label>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Acme Corp"
                 style={{ width: "100%", marginBottom: 4 }} autoFocus />
          <p className="muted" style={{ marginTop: 0 }}>Saved as a lowercase code, e.g. "Acme Corp" becomes acme-corp.</p>
          <label>PMO (account manager) name</label>
          <input value={pmoName} onChange={(e) => setPmoName(e.target.value)} placeholder="e.g. Priya Sharma"
                 style={{ width: "100%", marginBottom: 12 }} />
          <label>PMO email</label>
          <input type="email" value={pmoEmail} onChange={(e) => setPmoEmail(e.target.value)}
                 placeholder="priya@company.com" style={{ width: "100%", marginBottom: 12 }} />
          <button disabled={!canNext || busy}
                  onClick={() => startClient(name, { pmo_name: pmoName, pmo_email: pmoEmail })}>
            {busy ? "Creating..." : "Next"}
          </button>
        </>
      )}

      {step === "policy" && client && (
        <>
          <h3>Create a read-only role in {client.customer_code}'s AWS account</h3>
          <p className="muted">
            Send these steps to the client's AWS admin. Their ExternalId is unique to them; keep it private.
          </p>
          <ol>
            <li>Sign in to the client's AWS account and open <b>IAM → Policies → Create policy → JSON</b>.
                Paste the <b>Permissions policy</b> below and name it <code>MinfyFinOpsReadPolicy</code>.</li>
            <li>Open <b>IAM → Roles → Create role → Custom trust policy</b>.
                Paste the <b>Trust policy</b> below.</li>
            <li>Attach <code>MinfyFinOpsReadPolicy</code> to the role.</li>
            <li>Name the role exactly <code>{client.role_name}</code> and create it.</li>
            <li>If Cost Explorer was never used in this account, open <b>Billing → Cost Explorer</b> once to
                enable it (data can take up to 24 hours to appear).</li>
            <li>Repeat in every AWS account to be monitored (same ExternalId, same role name).</li>
          </ol>
          <CopyBlock label="Trust policy" value={json(client.trust_policy)} />
          <CopyBlock label="Permissions policy" value={json(client.permissions_policy)} />
          <button onClick={() => setStep("accounts")}>I've created the role</button>
        </>
      )}

      {step === "accounts" && client && (
        <>
          <h3>AWS account IDs</h3>
          <p className="muted">
            Enter the 12-digit account IDs where the role was created (comma, space or one per line).
            We'll check the connection for each.
          </p>
          <textarea rows={4} value={idsText}
                    onChange={(e) => { setIdsText(e.target.value); setResults(null); }}
                    placeholder="123456789012&#10;210987654321" style={{ width: "100%" }} />
          <p className="muted">{ids.length} account{ids.length === 1 ? "" : "s"} entered</p>
          <button disabled={!ids.length || busy} onClick={check}>
            {busy && !results ? "Checking..." : "Check connection"}
          </button>{" "}
          <button onClick={() => setStep("policy")}>Back</button>

          {results && (
            <div className="scroll" style={{ marginTop: 16 }}>
              <table>
                <thead><tr><th>Account</th><th>Result</th></tr></thead>
                <tbody>
                  {results.map((r) => (
                    <tr key={r.account_id}>
                      <td>{r.account_id}</td>
                      <td>{r.ok ? "✓ Connected" : `✗ ${r.error}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div style={{ marginTop: 12 }}>
                <button disabled={!someOk || busy} onClick={connect}>
                  {allOk ? "Fetch data" : `Fetch data for connected accounts (${results.filter((r) => r.ok).length})`}
                </button>
                {!allOk && <span className="muted"> Fix the failed accounts and check again, or continue without them.</span>}
              </div>
            </div>
          )}
        </>
      )}

      {step === "sync" && (
        <>
          <h3>Fetching cost data</h3>
          <p className="muted">Pulling the last 3 months of daily cost. This can take a few minutes.</p>
          <div className="scroll">
            <table>
              <thead><tr><th>Account</th><th>Status</th><th>Details</th></tr></thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.account_id}>
                    <td>{a.account_id}</td>
                    <td><span className={`pill ${a.sync_status}`}>{a.sync_status}</span></td>
                    <td>{a.sync_error || ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > 0 && rows.every((a) => ["active", "failed"].includes(a.sync_status)) && (
            <p style={{ marginTop: 12 }}>
              Finished. <button onClick={reset}>Onboard another client</button>
            </p>
          )}
        </>
      )}

      {error && <p style={{ color: "crimson" }}>{error}</p>}
    </div>
  );
}
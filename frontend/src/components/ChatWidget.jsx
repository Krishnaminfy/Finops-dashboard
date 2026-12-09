import { useEffect, useRef, useState } from "react";
import "./ChatWidget.css";

const API = import.meta.env.VITE_API_URL || "http://localhost:8000";

const SUGGESTIONS = [
  "Compare last month's spend with the month before, by client",
  "What are the potential savings by client?",
  "List the top waste resources",
  "Show critical and high security findings by client",
];

const fmt = (v) =>
  v === null || v === undefined ? "–" : typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(v);

function inline(s) {
  return s.split(/(\*\*[^*]+\*\*)/g).map((p, i) =>
    p.length > 4 && p.startsWith("**") && p.endsWith("**") ? <strong key={i}>{p.slice(2, -2)}</strong> : p
  );
}

function RichText({ text }) {
  const blocks = [];
  let list = [];
  const flush = () => {
    if (list.length) blocks.push(<ul key={`u${blocks.length}`}>{list}</ul>);
    list = [];
  };
  text.split("\n").forEach((line, i) => {
    const m = line.match(/^\s*[-*•]\s+(.*)/);
    if (m) list.push(<li key={i}>{inline(m[1])}</li>);
    else {
      flush();
      if (line.trim()) blocks.push(<p key={`p${i}`}>{inline(line)}</p>);
    }
  });
  flush();
  return <>{blocks}</>;
}

function downloadCsv(table) {
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const csv = [table.columns, ...table.rows].map((r) => r.map(esc).join(",")).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = "finops-chat-result.csv";
  a.click();
  URL.revokeObjectURL(a.href);
}

function DataTable({ table }) {
  if (!table || (table.rows.length === 1 && table.columns.length === 1)) return null;
  return (
    <div className="fb-data">
      <div className="fb-scroll">
        <table>
          <thead>
            <tr>{table.columns.map((c) => <th key={c}>{c}</th>)}</tr>
          </thead>
          <tbody>
            {table.rows.map((r, i) => (
              <tr key={i}>{r.map((v, j) => <td key={j} className={typeof v === "number" ? "num" : ""}>{fmt(v)}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="fb-foot">
        <span>{table.rows.length}{table.truncated ? "+" : ""} rows</span>
        <button onClick={() => downloadCsv(table)}>Download CSV</button>
      </div>
    </div>
  );
}

function SqlToggle({ queries }) {
  const [open, setOpen] = useState(false);
  if (!queries?.length) return null;
  return (
    <div className="fb-sql">
      <button onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"} SQL used ({queries.length})</button>
      {open && queries.map((q, i) => (
        <pre key={i} className={q.ok ? "" : "bad"}>{q.sql}{q.error ? `\n-- error: ${q.error}` : ""}</pre>
      ))}
    </div>
  );
}

export default function ChatWidget() {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const endRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy, open]);
  useEffect(() => { if (open) inputRef.current?.focus(); }, [open]);

  async function send(text) {
    const q = (text ?? input).trim();
    if (!q || busy) return;
    const history = msgs.filter((m) => !m.error).slice(-6).map((m) => ({ role: m.role, text: m.text }));
    setMsgs((m) => [...m, { role: "user", text: q }]);
    setInput("");
    setBusy(true);
    try {
      const res = await fetch(`${API}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: q, history }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `Request failed (${res.status})`);
      setMsgs((m) => [...m, { role: "assistant", text: j.answer, table: j.table, queries: j.queries, tokens: j.tokens }]);
    } catch (e) {
      setMsgs((m) => [...m, { role: "assistant", text: e.message, error: true }]);
    }
    setBusy(false);
  }

  return (
    <>
      {open && (
        <div className="fb-panel" role="dialog" aria-label="FinOps assistant">
          <div className="fb-head">
            <div>
              <b>FinOps Assistant</b>
              <small>Ask about spend, savings, waste &amp; security</small>
            </div>
            <div className="fb-head-btns">
              {msgs.length > 0 && <button title="Clear chat" onClick={() => setMsgs([])}>Clear</button>}
              <button title="Close" onClick={() => setOpen(false)}>✕</button>
            </div>
          </div>

          <div className="fb-body">
            {msgs.length === 0 && (
              <div className="fb-welcome">
                <div className="fb-bubble bot"><p>Hi! Ask me anything about client spend, potential savings, waste resources or security findings.</p></div>
                {SUGGESTIONS.map((s) => <button key={s} className="fb-chip" onClick={() => send(s)}>{s}</button>)}
              </div>
            )}
            {msgs.map((m, i) => (
              <div key={i} className={`fb-row ${m.role === "user" ? "me" : "bot"}`}>
                <div className={`fb-bubble ${m.role === "user" ? "me" : "bot"} ${m.error ? "err" : ""}`}>
                  {m.role === "user" ? <p>{m.text}</p> : <RichText text={m.text} />}
                  {m.table && <DataTable table={m.table} />}
                  {m.queries && <SqlToggle queries={m.queries} />}
                  {m.tokens && <div className="fb-tok">{m.tokens.in}/{m.tokens.out} tokens</div>}
                </div>
              </div>
            ))}
            {busy && <div className="fb-row bot"><div className="fb-bubble bot"><span className="fb-dots"><i /><i /><i /></span></div></div>}
            <div ref={endRef} />
          </div>

          <form className="fb-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
            <input ref={inputRef} value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask a question…" maxLength={1000} />
            <button type="submit" disabled={busy || !input.trim()} aria-label="Send">➤</button>
          </form>
        </div>
      )}

      <button className="fb-fab" onClick={() => setOpen(!open)} aria-label={open ? "Close assistant" : "Open FinOps assistant"}>
        {open ? (
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
        ) : (
          <svg width="26" height="26" viewBox="0 0 24 24" fill="currentColor"><path d="M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" /></svg>
        )}
      </button>
    </>
  );
}

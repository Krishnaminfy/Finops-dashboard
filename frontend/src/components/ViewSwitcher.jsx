// frontend/src/components/ViewSwitcher.jsx - "View as" selector: FinOps team / Management / PMO (one or many)
import { useEffect, useRef, useState } from "react";

export const ROLES = [["finops", "FinOps team"], ["management", "Management"], ["pmo", "PMO"]];

function PmoPicker({ pmos, value, onChange }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);

  useEffect(() => {
    const close = (e) => { if (box.current && !box.current.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const toggle = (email) => onChange(value.includes(email) ? value.filter((x) => x !== email) : [...value, email]);
  const label = value.length === 0 ? "Select PMO…"
    : value.length === 1 ? (pmos.find((p) => p.email === value[0])?.name || value[0])
    : `${value.length} PMOs selected`;

  return (
    <span ref={box} style={{ position: "relative", display: "inline-block" }}>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-label="PMO filter" aria-expanded={open}>{label} ▾</button>
      {open && (
        <div style={{ position: "absolute", right: 0, top: "110%", zIndex: 20, minWidth: 240, maxHeight: 320, overflow: "auto",
                      background: "#fff", color: "#0f172a", border: "1px solid #d5dbe5", borderRadius: 8, padding: 10,
                      boxShadow: "0 8px 24px rgba(15,23,42,.15)" }}>
          <div style={{ marginBottom: 6 }}>
            <button type="button" onClick={() => onChange(pmos.map((p) => p.email))}>Select all</button>{" "}
            <button type="button" onClick={() => onChange([])} disabled={!value.length}>Clear</button>
          </div>
          {pmos.length === 0 && <div className="muted">No PMOs yet. Add one when onboarding a client.</div>}
          {pmos.map((p) => (
            <label key={p.email} style={{ display: "flex", gap: 8, alignItems: "center", padding: "3px 0" }}>
              <input type="checkbox" checked={value.includes(p.email)} onChange={() => toggle(p.email)} />
              <span>{p.name} <span className="muted">({p.clients} client{p.clients === 1 ? "" : "s"})</span></span>
            </label>
          ))}
        </div>
      )}
    </span>
  );
}

export default function ViewSwitcher({ view, setView, pmos }) {
  return (
    <span style={{ display: "inline-flex", gap: 8, alignItems: "center" }}>
      <span className="muted">View as</span>
      <select value={view.role} aria-label="View as" onChange={(e) => setView((v) => ({ ...v, role: e.target.value }))}>
        {ROLES.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
      </select>
      {view.role === "pmo" && (
        <PmoPicker pmos={pmos} value={view.pmos} onChange={(list) => setView((v) => ({ ...v, pmos: list }))} />
      )}
    </span>
  );
}

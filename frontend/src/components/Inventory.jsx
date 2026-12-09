import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { getInventory } from "../apiExtra";
import { Kpi, Status, useLoad } from "./ui";

const TYPES = [
  ["ec2_running", "EC2 running"], ["ec2_stopped", "EC2 stopped"], ["ebs_volumes", "EBS volumes"],
  ["ebs_unattached", "Unattached EBS"], ["elastic_ips", "Elastic IPs"], ["rds_instances", "RDS databases"],
  ["s3_buckets", "S3 buckets"], ["lambda_functions", "Lambda functions"], ["load_balancers", "Load balancers"],
  ["nat_gateways", "NAT gateways"],
];
const COLS = ["ec2_running", "ebs_volumes", "ebs_unattached", "elastic_ips", "rds_instances", "s3_buckets", "lambda_functions", "load_balancers"];

export default function Inventory({ customers = [] }) {
  const [client, setClient] = useState("");
  const [d, error] = useLoad(() => getInventory({ customerCode: client }), [client]);

  const picker = (
    <div className="card">
      <label>
        <span className="muted">Client </span>
        <select value={client} onChange={(e) => setClient(e.target.value)} aria-label="Client">
          <option value="">All clients</option>
          {customers.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
        </select>
      </label>
    </div>
  );

  if (!d) return <>{picker}<Status error={error} /></>;
  if (!d.scanned_accounts)
    return <>{picker}<div className="card empty">No inventory yet. Run a fresh check from the Recommendations page.</div></>;

  return (
    <>
      {picker}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(170px,1fr))", gap: 16 }}>
        {TYPES.map(([k, label]) => (
          <Kpi key={k} label={label} value={(d.types[k] ?? 0).toLocaleString()}
               tone={k === "ebs_unattached" && d.types[k] ? "up" : ""}
               note={k === "ebs_unattached" ? "Paying for nothing" : `${d.scanned_accounts} accounts`} />
        ))}
      </div>

      {d.regions.length > 0 && (
        <div className="card">
          <h3>Compute and database resources by region</h3>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={d.regions} margin={{ left: -10, right: 8, top: 8 }}>
              <CartesianGrid stroke="#e5e9f0" vertical={false} />
              <XAxis dataKey="region" tick={{ fontSize: 12 }} tickLine={false} axisLine={false} />
              <YAxis tick={{ fontSize: 12 }} tickLine={false} axisLine={false} />
              <Tooltip />
              <Bar dataKey="count" fill="#2563eb" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      <div className="card">
        <h3>By account</h3>
        <div className="scroll">
          <table>
            <thead>
              <tr><th>Account</th><th>Client</th>{COLS.map((k) => <th key={k} className="r">{TYPES.find((t) => t[0] === k)[1]}</th>)}</tr>
            </thead>
            <tbody>
              {d.accounts.map((a) => (
                <tr key={a.account_id}>
                  <td>{a.account_name || a.account_id}</td>
                  <td className="code">{a.customer_code}</td>
                  {COLS.map((k) => <td key={k} className="r">{a.counts[k] ?? 0}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
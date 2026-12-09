// frontend/src/apiExtra.js - every API call the portal makes (replaces api.js)
const API = import.meta.env.VITE_API_URL || "http://localhost:8000";

// PMO view filter. "" = no filter (FinOps / Management see every client). Otherwise a comma list of
// PMO emails ("__none__" = nobody). It is added to every GET call, so every page respects it.
// Until the login page exists this is a view filter, not security: the server will enforce it later.
let scope = "";
export const setScope = (s) => { scope = s || ""; };

async function call(path, options) {
  const isGet = !options || !options.method || options.method === "GET";
  if (isGet && scope) path += `${path.includes("?") ? "&" : "?"}pmo=${encodeURIComponent(scope)}`;
  let res;
  try {
    res = await fetch(`${API}${path}`, { headers: { "Content-Type": "application/json" }, ...options });
  } catch {
    throw new Error(`Cannot reach the API at ${API}`);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

const qs = (o) => {
  const p = new URLSearchParams();
  Object.entries(o).forEach(([k, v]) => v && p.set(k, v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

// ---- clients, overview, cost
export const getCustomers = () => call("/api/customers");
export const getOverview = (days) => call(`/api/overview?days=${days}`);
export const getCosts = (code, days) => call(`/api/costs?customer_code=${encodeURIComponent(code)}&days=${days}`);
export const getClients = (days) => call(`/api/clients?days=${days}`); // one summary per client (Dashboard boxes)
export const getPmos = () => call("/api/pmos");
export const getAccounts = (days = 30) => call(`/api/accounts?days=${days}`);

// accountIds: array of ids (empty = every account in scope); groupBy: "service" | "account"
export const getMonthly = ({ customerCode, accountIds = [], groupBy = "service" } = {}) =>
  call(`/api/costs/monthly${qs({ customer_code: customerCode, account_ids: accountIds.join(","), group_by: groupBy })}`);

export const getSummary = () => call("/api/summary");

// ---- fresh checks (scans)
export const startScan = (accountId) => call(`/api/scan/${accountId}`, { method: "POST" });
export const getScanStatus = (accountId) => call(`/api/scan/${accountId}`);
export const startScans = (accountIds) => call("/api/scans", { method: "POST", body: JSON.stringify({ account_ids: accountIds }) });
export const getScans = (accountIds) => call(`/api/scans?account_ids=${accountIds.join(",")}`);

// ---- security, recommendations, inventory, budgets
export const getSecurityOverview = (customerCode) => call(`/api/security/overview${qs({ customer_code: customerCode })}`);
export const getSecurityDetail = (accountId) => call(`/api/security/${accountId}`);
export const getRecommendationsMulti = (accountIds) => call(`/api/recommendations?account_ids=${accountIds.join(",")}`);
export const getInventory = ({ customerCode } = {}) => call(`/api/inventory${qs({ customer_code: customerCode })}`);
export const getBudgets = () => call("/api/budgets");
export const saveBudget = (customerCode, amount) =>
  call(`/api/budgets/${encodeURIComponent(customerCode)}`, { method: "PUT", body: JSON.stringify({ monthly_amount: amount }) });
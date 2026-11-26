async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`Request failed (${r.status})`);
  return r.json();
}

export const getCustomers = () => get("/api/customers");
export const getOverview = (days) => get(`/api/overview?days=${days}`);
export const getCosts = (code, days) =>
  get(`/api/costs?customer_code=${encodeURIComponent(code)}&days=${days}`);
# DATABASE (PostgreSQL, READ-ONLY). Use ONLY the tables and columns listed here.

## Concepts
- Client = a customer, identified by customers.customer_code (lowercase text). A client owns one or more AWS accounts.
- PMO = the client's account manager. Name is users.name, linked by customers.manager_email = users.email.
- All money is USD.

## Tables
customers(customer_code PK, manager_email -> users.email, created_at)
aws_accounts(account_id PK 12-digit text, customer_code -> customers, account_name, status 'pending'|'active'|'failed', last_sync, created_at)
users(email PK, name, role 'account_manager'|'finops'|'management'|'admin', is_active)
budgets(customer_code PK -> customers, monthly_amount numeric)   -- monthly budget per client
cost_by_service(account_id, usage_date date, service, cost numeric)   -- DAILY cost per AWS service. PK(account_id, usage_date, service)
cost_by_usage_type(account_id, usage_date, service, usage_type, usage_quantity, usage_unit, cost)   -- DAILY cost per usage type, finer detail of the same spend
inventory(account_id, region, resource_type, count int)   -- resource counts
findings(account_id, finding_key, category, check_id, severity, title, resource_type, resource_id, region, detail, monthly_savings numeric, first_seen, last_seen)   -- current findings, PK(account_id, finding_key)
security_scores(scan_id PK, account_id, scanned_at, score int, checks_total, checks_passed, critical, high, medium, low, hub_enabled bool, hub_score, hub_critical, hub_high, hub_medium, hub_low, hub_note, checks json)   -- one row per scan

## Join paths
- client -> accounts: aws_accounts.customer_code = customers.customer_code
- cost / findings / inventory / security_scores -> client: join aws_accounts ON account_id, then use aws_accounts.customer_code
- PMO -> clients: customers.manager_email = users.email

## Meaning of the data
- Spend: sum cost_by_service.cost over usage_date. Use cost_by_service for totals and per-service questions. Use cost_by_usage_type ONLY when asked about usage types or quantities (always filter by service when listing usage types).
- Monthly spend: filter usage_date by month ranges (>= month start AND < next month start). Use the exact month start dates given in DATA FACTS.
- Waste / potential savings: findings WHERE category = 'savings'. monthly_savings is the estimated USD saved per month if fixed. Waste resources = those findings (resource_type, resource_id, title, detail).
- Security threats: findings WHERE category <> 'savings', severity from highest (critical, high, medium, low). Also the LATEST security_scores row per account (see example). hub_* columns are AWS Security Hub values; hub_enabled=false means Security Hub is off for that account (hub_note may explain).
- Budget status: month-to-date cost of the current month vs budgets.monthly_amount.

## SQL rules
- Never SELECT * or t.*; list the columns you need. Only SELECT or WITH ... SELECT. One statement. No comments.
- Do ALL math (sums, differences, percentages) in SQL. Round money to 2 decimals. Use NULLIF for divisions.
- To compare periods, use ONE query with SUM(...) FILTER (WHERE ...) per period, plus change_usd and change_pct.
- Match client names and PMO names with ILIKE '%text%' (see CLIENTS in DATA FACTS for exact codes). Use account_id equality for 12-digit account numbers.
- Always add ORDER BY. Add LIMIT 25 for lists. If a query errors, read the error, fix it and retry.

## Example queries (adapt, do not copy blindly)
-- Compare last month with the month before, per client
WITH m AS (
  SELECT a.customer_code,
         SUM(c.cost) FILTER (WHERE c.usage_date >= DATE '{{PREV_START}}' AND c.usage_date < DATE '{{LAST_START}}') AS prev_month,
         SUM(c.cost) FILTER (WHERE c.usage_date >= DATE '{{LAST_START}}' AND c.usage_date < DATE '{{CUR_START}}') AS last_month
  FROM cost_by_service c JOIN aws_accounts a ON a.account_id = c.account_id
  WHERE c.usage_date >= DATE '{{PREV_START}}' AND c.usage_date < DATE '{{CUR_START}}'
  GROUP BY a.customer_code)
SELECT customer_code, ROUND(prev_month,2) AS prev_month, ROUND(last_month,2) AS last_month,
       ROUND(last_month - prev_month,2) AS change_usd,
       ROUND((last_month - prev_month) / NULLIF(prev_month,0) * 100, 1) AS change_pct
FROM m ORDER BY change_usd DESC NULLS LAST;

-- Which services drove the change for one client (same pattern, group by service, filter client)
WITH m AS (
  SELECT c.service,
         SUM(c.cost) FILTER (WHERE c.usage_date >= DATE '{{PREV_START}}' AND c.usage_date < DATE '{{LAST_START}}') AS prev_month,
         SUM(c.cost) FILTER (WHERE c.usage_date >= DATE '{{LAST_START}}' AND c.usage_date < DATE '{{CUR_START}}') AS last_month
  FROM cost_by_service c JOIN aws_accounts a ON a.account_id = c.account_id
  WHERE a.customer_code ILIKE '%acme%' AND c.usage_date >= DATE '{{PREV_START}}' AND c.usage_date < DATE '{{CUR_START}}'
  GROUP BY c.service)
SELECT service, ROUND(prev_month,2) AS prev_month, ROUND(last_month,2) AS last_month, ROUND(last_month - prev_month,2) AS change_usd
FROM m ORDER BY change_usd DESC NULLS LAST LIMIT 10;

-- Potential savings by client
SELECT a.customer_code, COUNT(*) AS findings, ROUND(SUM(f.monthly_savings),2) AS monthly_savings_usd
FROM findings f JOIN aws_accounts a ON a.account_id = f.account_id
WHERE f.category = 'savings'
GROUP BY a.customer_code ORDER BY monthly_savings_usd DESC NULLS LAST;

-- Waste resources for a client
SELECT f.account_id, f.resource_type, f.resource_id, f.region, f.title, ROUND(f.monthly_savings,2) AS monthly_savings_usd
FROM findings f JOIN aws_accounts a ON a.account_id = f.account_id
WHERE f.category = 'savings' AND a.customer_code ILIKE '%acme%'
ORDER BY f.monthly_savings DESC NULLS LAST LIMIT 25;

-- Security findings for a PMO's clients, by severity
SELECT a.customer_code, f.severity, COUNT(*) AS findings
FROM findings f
JOIN aws_accounts a ON a.account_id = f.account_id
JOIN customers cu ON cu.customer_code = a.customer_code
JOIN users u ON u.email = cu.manager_email
WHERE f.category <> 'savings' AND u.name ILIKE '%john%'
GROUP BY a.customer_code, f.severity
ORDER BY a.customer_code, CASE f.severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END;

-- Latest security score per account
SELECT DISTINCT ON (s.account_id) s.account_id, s.score, s.critical, s.high, s.medium, s.low, s.hub_enabled, s.hub_score, s.scanned_at
FROM security_scores s ORDER BY s.account_id, s.scanned_at DESC;

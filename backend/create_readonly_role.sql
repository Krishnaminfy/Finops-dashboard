-- Run once as the owner (finops) or postgres. Change the password.
CREATE ROLE finops_ro LOGIN PASSWORD 'krish123';
GRANT CONNECT ON DATABASE finops TO finops_ro;
GRANT USAGE ON SCHEMA public TO finops_ro;

-- full tables the bot may read
GRANT SELECT ON cost_by_service, cost_by_usage_type, inventory, findings, security_scores, budgets TO finops_ro;

-- column-level grants: secrets stay hidden (role_arn, sync_error, external_id)
GRANT SELECT (account_id, customer_code, account_name, status, last_sync, created_at) ON aws_accounts TO finops_ro;
GRANT SELECT (customer_code, manager_email, created_at) ON customers TO finops_ro;
GRANT SELECT (email, name, role, is_active) ON users TO finops_ro;

-- guard rails at role level
ALTER ROLE finops_ro SET default_transaction_read_only = on;
ALTER ROLE finops_ro SET statement_timeout = '10s';

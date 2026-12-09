"""
backend/jobs/sync.py - one entry point for Cost Explorer sync (uses your ORM models).

Usage (run from backend/):
  python jobs/sync.py --mode onboarding --account-id 123456789012
  python jobs/sync.py --mode daily                      # all accounts, last 7 days, then cleanup
  python jobs/sync.py --mode daily --account-id 1234... # one account only
  python jobs/sync.py --mode cleanup                    # retention delete only
  python jobs/sync.py --mode daily --today 2026-11-05   # test date logic
"""
import argparse
import logging
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))  # so `from models import ...` works when run as a script

import boto3
from dotenv import load_dotenv
from sqlalchemy import create_engine, delete, insert, select, update
from sqlalchemy.orm import Session

from models import AwsAccount, CostByService, Customer

load_dotenv(BACKEND_DIR / ".env", override=True)
engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)

LAG_DAYS = 2          # Cost Explorer needs ~2 days to settle (same as DATA_LAG_DAYS in main.py)
DAILY_WINDOW = 7      # days refreshed by the daily job
RETAIN_MONTHS = 3     # keep current month + previous 3 full months

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sync")


# ---------- date logic ----------
def month_start_back(d, months):
    y, m = d.year, d.month - months
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1)


def onboarding_window(today):
    # 26/11/2026 -> (2026-08-01, 2026-11-24)
    return month_start_back(today, RETAIN_MONTHS), today - timedelta(days=LAG_DAYS)


def daily_window(today):
    # 5th -> 28th..3rd
    end = today - timedelta(days=LAG_DAYS)
    return end - timedelta(days=DAILY_WINDOW - 1), end


def retention_cutoff(today):
    # 02/12/2026 -> 2026-09-01
    return month_start_back(today, RETAIN_MONTHS)


def month_chunks(start, end):
    """Split [start, end] inclusive into per-month chunks (easier to retry)."""
    cur = start
    while cur <= end:
        nxt = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
        yield cur, min(end, nxt - timedelta(days=1))
        cur = nxt


# ---------- AWS ----------
def assume(account, duration=900):
    return boto3.client("sts").assume_role(
        RoleArn=account["role_arn"],
        RoleSessionName="cost-sync",
        ExternalId=account["external_id"],
        DurationSeconds=duration,
    )["Credentials"]


def fetch_costs(creds, start, end_incl):
    ce = boto3.client(
        "ce", region_name="us-east-1",
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )
    rows, token = [], None
    while True:
        kw = dict(
            TimePeriod={"Start": start.isoformat(),
                        "End": (end_incl + timedelta(days=1)).isoformat()},  # End is exclusive
            Granularity="DAILY",
            Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )
        if token:
            kw["NextPageToken"] = token
        r = ce.get_cost_and_usage(**kw)
        for day in r["ResultsByTime"]:
            for g in day["Groups"]:
                rows.append({
                    "usage_date": date.fromisoformat(day["TimePeriod"]["Start"]),
                    "service": g["Keys"][0],
                    "cost": float(g["Metrics"]["UnblendedCost"]["Amount"]),
                })
        token = r.get("NextPageToken")
        if not token:
            return rows


# ---------- DB (ORM) ----------
def replace_range(account_id, start, end_incl, rows):
    """Delete + insert in ONE transaction. Call only after the fetch succeeded."""
    with Session(engine) as s, s.begin():
        s.execute(delete(CostByService).where(
            CostByService.account_id == account_id,
            CostByService.usage_date.between(start, end_incl)))
        if rows:
            s.execute(insert(CostByService),
                      [{"account_id": account_id, **r} for r in rows])


def set_account(account_id, **values):
    with Session(engine) as s, s.begin():
        s.execute(update(AwsAccount).where(AwsAccount.account_id == account_id).values(**values))


def load_accounts(account_id=None):
    # accounts without a role_arn (e.g. seeded demo data) are skipped
    q = select(AwsAccount.account_id, AwsAccount.role_arn, Customer.external_id)\
        .join(Customer, Customer.customer_code == AwsAccount.customer_code)\
        .where(AwsAccount.role_arn.is_not(None))
    if account_id:  # one id, or a list of ids
        q = q.where(AwsAccount.account_id.in_(list(account_id)) if isinstance(account_id, (list, tuple, set))
                    else AwsAccount.account_id == account_id)
    with Session(engine) as s:
        return [{"account_id": a, "role_arn": r, "external_id": x} for a, r, x in s.execute(q)]


# ---------- modes ----------
def sync_account(account, start, end_incl):
    creds = assume(account)
    all_rows = []
    for s, e in month_chunks(start, end_incl):      # fetch everything first
        all_rows += fetch_costs(creds, s, e)
    replace_range(account["account_id"], start, end_incl, all_rows)  # then replace
    set_account(account["account_id"], status="active",
                last_sync=datetime.now(timezone.utc), sync_error=None)
    log.info("account=%s synced %s..%s rows=%d",
             account["account_id"], start, end_incl, len(all_rows))


def run_cleanup(today):
    cutoff = retention_cutoff(today)
    with Session(engine) as s, s.begin():
        res = s.execute(delete(CostByService).where(CostByService.usage_date < cutoff))
    log.info("cleanup: deleted rows before %s (%s rows)", cutoff, res.rowcount)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", required=True, choices=["onboarding", "daily", "cleanup"])
    p.add_argument("--account-id")
    p.add_argument("--today", help="override date YYYY-MM-DD (for testing)")
    args = p.parse_args()

    today = date.fromisoformat(args.today) if args.today else date.today()

    if args.mode == "cleanup":
        return run_cleanup(today)

    if args.mode == "onboarding":
        if not args.account_id:
            p.error("--account-id is required for onboarding")
        start, end = onboarding_window(today)
    else:
        start, end = daily_window(today)

    accounts = load_accounts(args.account_id)
    if not accounts:
        log.error("no matching accounts found (accounts need a role_arn)")
        raise SystemExit(1)

    failed = 0
    for acc in accounts:                              # one failure must not stop the rest
        try:
            sync_account(acc, start, end)
        except Exception as e:
            failed += 1
            log.exception("account=%s FAILED", acc["account_id"])
            try:
                set_account(acc["account_id"], sync_error=str(e)[:500])
            except Exception:
                pass

    if args.mode == "daily":
        run_cleanup(today)

    if failed:
        raise SystemExit(1)                           # non-zero exit so cron/monitoring notices


if __name__ == "__main__":
    main()
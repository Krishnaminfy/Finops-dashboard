"""Seed fake data for LOCAL testing only. Safe to re-run. Never run against production."""
import os
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, delete, insert
from sqlalchemy.orm import Session

from models import AwsAccount, CostByService, CostByUsageType, Customer

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)
engine = create_engine(os.environ["DATABASE_URL"])
random.seed(42)

CUSTOMERS = {
    "minfy": [f"10000000000{i}" for i in range(1, 7)],   # 6 accounts
    "google": [f"20000000000{i}" for i in range(1, 6)],  # 5 accounts
    "amazon": [f"30000000000{i}" for i in range(1, 5)],  # 4 accounts
    "acme": ["400000000001"],                            # pending, no cost data
}

# (service, usage_type, unit, base daily cost, quantity per $1)
USAGE = [
    ("Amazon Elastic Compute Cloud - Compute", "BoxUsage:t3.medium", "Hrs", 35, 24),
    ("Amazon Elastic Compute Cloud - Compute", "BoxUsage:m5.large", "Hrs", 60, 10),
    ("Amazon Elastic Compute Cloud - Compute", "EBS:VolumeUsage.gp3", "GB-Mo", 12, 12),
    ("Amazon Relational Database Service", "InstanceUsage:db.r5.large", "Hrs", 55, 4),
    ("Amazon Relational Database Service", "RDS:GP2-Storage", "GB-Mo", 10, 8),
    ("Amazon Simple Storage Service", "TimedStorage-ByteHrs", "GB-Mo", 14, 43),
    ("Amazon Simple Storage Service", "Requests-Tier1", "Requests", 3, 200000),
    ("AWS Lambda", "Lambda-GB-Second", "Lambda-GB-Second", 6, 60000),
    ("Amazon CloudFront", "DataTransfer-Out-Bytes", "GB", 9, 12),
    ("Amazon CloudWatch", "MetricMonitorUsage", "Metrics", 4, 3.3),
]

today = date.today()
y, m = today.year, today.month - 3
if m < 1:
    y, m = y - 1, m + 12
START = date(y, m, 1)               # first day of the month 3 months back
END = today - timedelta(days=1)     # yesterday


def trend(code, d):
    """google rises over the last 30 days, amazon falls, others stay flat."""
    days_ago = (today - d).days
    if days_ago < 30:
        if code == "google":
            return 1 + 0.5 * (30 - days_ago) / 30
        if code == "amazon":
            return 1 - 0.15 * (30 - days_ago) / 30
    return 1.0


def dec(x):
    return Decimal(str(round(x, 6)))


svc_rows, use_rows = [], []
for code, accts in CUSTOMERS.items():
    if code == "acme":
        continue
    for acct in accts:
        scale = random.uniform(0.5, 2.5)
        d = START
        while d <= END:
            f = trend(code, d) * (0.9 if d.weekday() >= 5 else 1.0)
            totals = {}
            for svc, utype, unit, base, qpd in USAGE:
                cost = round(base * scale * f * random.uniform(0.9, 1.1), 6)
                totals[svc] = totals.get(svc, 0) + cost
                use_rows.append(dict(
                    account_id=acct, usage_date=d, service=svc, usage_type=utype,
                    usage_quantity=dec(cost * qpd), usage_unit=unit, cost=dec(cost)))
            for svc, c in totals.items():
                svc_rows.append(dict(account_id=acct, usage_date=d, service=svc, cost=dec(c)))
            d += timedelta(days=1)


def bulk(s, model, rows, n=5000):
    for i in range(0, len(rows), n):
        s.execute(insert(model), rows[i:i + n])


with Session(engine) as s, s.begin():
    all_accts = [a for v in CUSTOMERS.values() for a in v]
    s.execute(delete(CostByUsageType).where(CostByUsageType.account_id.in_(all_accts)))
    s.execute(delete(CostByService).where(CostByService.account_id.in_(all_accts)))
    s.execute(delete(AwsAccount).where(AwsAccount.account_id.in_(all_accts)))
    s.execute(delete(Customer).where(Customer.customer_code.in_(list(CUSTOMERS))))

    for code in CUSTOMERS:
        s.execute(insert(Customer).values(customer_code=code, external_id=f"{code}-seed-test"))

    now = datetime.now(timezone.utc)
    for code, accts in CUSTOMERS.items():
        for i, a in enumerate(accts, 1):
            pending = code == "acme"
            s.execute(insert(AwsAccount).values(
                account_id=a, customer_code=code, account_name=f"{code}-acct-{i}",
                status="pending" if pending else "active",
                last_sync=None if pending else now))

    bulk(s, CostByService, svc_rows)
    bulk(s, CostByUsageType, use_rows)

print(f"Seeded {START} to {END}: {len(svc_rows)} service rows, {len(use_rows)} usage rows")
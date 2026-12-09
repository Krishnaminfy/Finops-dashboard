"""
backend/seed_insights.py - DEMO DATA ONLY.

Fills security scores (6 weekly scans), savings findings and inventory for accounts that have
no role_arn (the seeded demo accounts). Real, onboarded accounts are never touched.
Safe to run again: it replaces the demo rows each time.

  python seed_insights.py
"""
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from jobs import scan, sync
from models import AwsAccount, Finding, InventoryItem, ScanRun, SecurityScore

REGIONS = ["us-east-1", "us-west-2", "ap-south-1", "eu-west-1"]
rng = random.Random(7)


def fake_evals():
    """Random pass/fail resources for every check, so scan.evaluate() scores them like a real scan."""
    evals = []
    for cid in scan.CHECKS:
        n = rng.randint(3, 25)
        bad_rate = {"critical": 0.15, "high": 0.2, "medium": 0.3}.get(scan.CHECKS[cid][0], 0.2)
        for i in range(n):
            evals.append({"check_id": cid, "resource_type": "resource", "resource_id": f"{cid.lower()}-{i:03d}",
                          "region": rng.choice(REGIONS), "passed": rng.random() > bad_rate,
                          "detail": "demo data"})
    return evals


def main():
    now = datetime.now(timezone.utc)
    with Session(sync.engine) as s, s.begin():
        accounts = s.scalars(select(AwsAccount).where(AwsAccount.role_arn.is_(None))).all()
        for acc in accounts:
            aid = acc.account_id
            for model in (Finding, InventoryItem, SecurityScore, ScanRun):
                s.execute(delete(model).where(model.account_id == aid))

            # six weekly scans, oldest first, so the trend chart has a shape
            base = rng.randint(45, 80)
            for week in range(5, -1, -1):
                at = now - timedelta(weeks=week, hours=rng.randint(0, 6))
                run = ScanRun(account_id=aid, status="done", started_at=at, finished_at=at)
                s.add(run)
                s.flush()
                evals = fake_evals()
                checks, score, counts, total, passed = scan.evaluate(evals, set())
                score = min(100, max(20, base + (5 - week) * rng.randint(0, 3) + rng.randint(-4, 4)))
                hub_on = rng.random() < 0.6
                s.add(SecurityScore(
                    scan_id=run.id, account_id=aid, scanned_at=at, score=score, checks_total=total,
                    checks_passed=passed, critical=counts["critical"], high=counts["high"],
                    medium=counts["medium"], low=counts["low"], checks=checks,
                    hub_enabled=hub_on, hub_score=min(100, score + rng.randint(-8, 8)) if hub_on else None,
                    hub_critical=rng.randint(0, 3) if hub_on else None, hub_high=rng.randint(0, 12) if hub_on else None,
                    hub_medium=rng.randint(2, 40) if hub_on else None, hub_low=rng.randint(0, 30) if hub_on else None,
                    hub_note="Security Hub enabled (demo data)" if hub_on else "Security Hub is not enabled (demo data)"))
            latest_evals = [e for e in evals if not e["passed"]]

            now_ = datetime.now(timezone.utc)
            for e in latest_evals[:40]:
                sev, title = scan.CHECKS[e["check_id"]]
                s.add(Finding(account_id=aid, finding_key=f"{e['check_id']}|{e['region']}|{e['resource_id']}",
                              category="security", check_id=e["check_id"], severity=sev, title=title,
                              resource_type=e["resource_type"], resource_id=e["resource_id"], region=e["region"],
                              detail="demo data", first_seen=now_ - timedelta(days=rng.randint(1, 60)), last_seen=now_))

            for i in range(rng.randint(2, 9)):  # unattached EBS volumes
                size, vtype = rng.choice([50, 100, 200, 500, 1000]), rng.choice(["gp3", "gp2", "io1"])
                s.add(Finding(account_id=aid, finding_key=f"EBS_UNATTACHED|us-east-1|vol-demo{i:04d}",
                              category="savings", check_id="EBS_UNATTACHED", severity="info",
                              title="Unattached EBS volume", resource_type="ebs_volume",
                              resource_id=f"vol-demo{i:04d}", region=rng.choice(REGIONS),
                              detail=f"{size} GiB {vtype}, not attached to any instance (demo data)",
                              monthly_savings=round(size * scan.EBS_PRICE[vtype], 2),
                              first_seen=now_ - timedelta(days=rng.randint(5, 120)), last_seen=now_))
            for i in range(rng.randint(1, 5)):  # unassociated Elastic IPs
                s.add(Finding(account_id=aid, finding_key=f"EIP_UNASSOCIATED|us-east-1|eipalloc-demo{i:03d}",
                              category="savings", check_id="EIP_UNASSOCIATED", severity="info",
                              title="Unassociated Elastic IP", resource_type="elastic_ip",
                              resource_id=f"eipalloc-demo{i:03d}", region=rng.choice(REGIONS),
                              detail="Allocated but not attached to anything (demo data)",
                              monthly_savings=scan.EIP_MONTHLY,
                              first_seen=now_ - timedelta(days=rng.randint(5, 90)), last_seen=now_))

            for region in rng.sample(REGIONS, rng.randint(1, 3)):
                for rtype, lo, hi in (("ec2_running", 2, 60), ("ec2_stopped", 0, 8), ("ebs_volumes", 5, 120),
                                      ("rds_instances", 0, 6), ("lambda_functions", 0, 80),
                                      ("load_balancers", 0, 5), ("nat_gateways", 0, 3),
                                      ("elastic_ips", 0, 8), ("security_groups", 4, 40), ("vpcs", 1, 3)):
                    s.add(InventoryItem(account_id=aid, region=region, resource_type=rtype, count=rng.randint(lo, hi)))
            s.add(InventoryItem(account_id=aid, region="global", resource_type="s3_buckets", count=rng.randint(3, 60)))
        print(f"demo insights written for {len(accounts)} account(s) without a role")


if __name__ == "__main__":
    main()
"""
backend/jobs/scan.py - "fresh check" of an AWS account using the read-only role.

One pass over the account produces three things:
  1. Security score   (portal baseline checks + a Security Hub summary when it is enabled)
  2. Savings findings (unattached EBS volumes, unassociated Elastic IPs)
  3. Inventory        (resource counts per region)

CLI (run from backend/):
  python jobs/scan.py --account-id 123456789012
  python jobs/scan.py --all                          # weekly cron

Env (optional):
  SCAN_REGIONS   comma list to limit regions, e.g. us-east-1,ap-south-1 (default: all enabled)
  SCAN_WORKERS   regions scanned in parallel (default 6)
"""
import argparse
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from jobs import sync
from models import Finding, InventoryItem, ScanRun, SecurityScore

log = logging.getLogger("scan")
engine = sync.engine

WORKERS = int(os.getenv("SCAN_WORKERS", "6"))                  # regions in parallel, per account
ACCOUNT_WORKERS = int(os.getenv("SCAN_ACCOUNT_WORKERS", "3"))  # accounts in parallel
HOME_REGION = "us-east-1"
MAX_FINDINGS = 500          # stored per account (worst first)
HUB_MAX_FINDINGS = 3000     # Security Hub findings read per region

# Estimated list prices (USD, us-east-1). Other regions differ a little, so the portal says "est.".
EBS_PRICE = {"gp3": 0.08, "gp2": 0.10, "io1": 0.125, "io2": 0.125,
             "st1": 0.045, "sc1": 0.015, "standard": 0.05}   # per GiB-month
EIP_MONTHLY = round(0.005 * 730, 2)                            # $0.005 per hour

SEV_ORDER = ["critical", "high", "medium", "low"]
SEV_WEIGHT = {"critical": 5, "high": 3, "medium": 2, "low": 1}
ADMIN_PORTS = (22, 3389)
# Review this list against AWS Lambda's current runtime deprecation schedule.
DEPRECATED_LAMBDA_RUNTIMES = {
    "python3.8",
    "python3.9",
    "nodejs16.x",
    "nodejs18.x",
    "nodejs14.x",
    "nodejs12.x",
    "dotnet6",
    "dotnetcore3.1",
    "go1.x",
    "ruby2.7",
}

# check_id -> (severity, title)
CHECKS = {
    "IAM_ROOT_MFA":     ("critical", "Root account has MFA enabled"),
    "SG_OPEN_ADMIN":    ("high",     "No security group exposes SSH/RDP or all traffic to the internet"),
    "RDS_PUBLIC":       ("high",     "RDS instances are not publicly accessible"),
    "S3_PUBLIC_BLOCK":  ("high",     "S3 buckets have a public access block"),
    "EBS_UNENCRYPTED":  ("medium",   "EBS volumes are encrypted"),
    "RDS_UNENCRYPTED":  ("medium",   "RDS storage is encrypted"),
    "EC2_IMDSV2":       ("medium",   "EC2 instances require IMDSv2"),
        "RDS_BACKUP_RETENTION": (
        "high", "RDS instances have automated backups enabled"
    ),
    "RDS_DELETE_PROTECTION": (
        "medium", "RDS instances have deletion protection enabled"
    ),
    "LAMBDA_RUNTIME": (
        "medium", "Lambda functions use supported runtimes"
    ),
}
DENIED = ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AllAccessDisabled")


def _code(e):
    if isinstance(e, ClientError):
        return e.response.get("Error", {}).get("Code", "ClientError")
    return type(e).__name__


def _now():
    return datetime.now(timezone.utc)


def paged(client, op, key, **kw):
    for page in client.get_paginator(op).paginate(**kw):
        yield from page.get(key, [])


def _creds_kwargs(creds, region):
    return dict(aws_access_key_id=creds["AccessKeyId"], aws_secret_access_key=creds["SecretAccessKey"],
                aws_session_token=creds["SessionToken"], region_name=region)


# ------------------------------------------------------------------ one region
def _sg_open_admin(g):
    """Returns a short reason if the group exposes SSH/RDP (or everything) to the world, else ''."""
    for p in g.get("IpPermissions", []):
        world = any(r.get("CidrIp") == "0.0.0.0/0" for r in p.get("IpRanges", [])) or \
                any(r.get("CidrIpv6") == "::/0" for r in p.get("Ipv6Ranges", []))
        if not world:
            continue
        proto = p.get("IpProtocol")
        if proto == "-1":
            return "all traffic open to the internet"
        if proto not in ("tcp", "6"):
            continue
        lo, hi = p.get("FromPort"), p.get("ToPort")
        if lo is None or hi is None:
            continue
        for port in ADMIN_PORTS:
            if lo <= port <= hi:
                return f"port {port} open to the internet"
    return ""


def hub_region(sh):
    """Security Hub summary for one region. `sh` is a securityhub client (or a test double).
    Score is approximate: share of enabled controls without an active failed finding."""
    try:
        sh.describe_hub()
    except ClientError as e:
        if _code(e) in ("InvalidAccessException", "ResourceNotFoundException"):
            return {"enabled": False}
        raise

    controls = set()
    for st in sh.get_enabled_standards().get("StandardsSubscriptions", []):
        token = None
        while True:
            kw = {"StandardsSubscriptionArn": st["StandardsSubscriptionArn"]}
            if token:
                kw["NextToken"] = token
            r = sh.describe_standards_controls(**kw)
            controls.update(c["ControlId"] for c in r.get("Controls", []) if c.get("ControlStatus") == "ENABLED")
            token = r.get("NextToken")
            if not token:
                break

    counts, failed, seen, token = {k: 0 for k in SEV_ORDER}, set(), 0, None
    filters = {"RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}],
               "ComplianceStatus": [{"Value": "FAILED", "Comparison": "EQUALS"}],
               "WorkflowStatus": [{"Value": "SUPPRESSED", "Comparison": "NOT_EQUALS"}]}
    while seen < HUB_MAX_FINDINGS:
        kw = {"Filters": filters, "MaxResults": 100}
        if token:
            kw["NextToken"] = token
        r = sh.get_findings(**kw)
        for f in r.get("Findings", []):
            seen += 1
            sev = ((f.get("Severity") or {}).get("Label") or "").lower()
            if sev in counts:
                counts[sev] += 1
            failed.add((f.get("Compliance") or {}).get("SecurityControlId") or f.get("GeneratorId"))
        token = r.get("NextToken")
        if not token:
            break

    total = len(controls)
    score = max(0, round(100 * (total - len(failed)) / total)) if total else None
    return {"enabled": True, "score": score, "truncated": bool(token), **counts}


def scan_region(creds, region):
    s = boto3.Session(**_creds_kwargs(creds, region))
    out = {"region": region, "inventory": {}, "evals": [], "savings": [], "errors": [], "hub": None}

    def ev(check, rtype, rid, passed, detail=""):
        out["evals"].append({"check_id": check, "resource_type": rtype, "resource_id": rid,
                             "region": region, "passed": passed, "detail": detail})

    def save(check, title, rtype, rid, monthly, detail):
        out["savings"].append({"check_id": check, "title": title, "resource_type": rtype,
                               "resource_id": rid, "region": region, "severity": "info",
                               "detail": detail, "monthly_savings": round(monthly, 2)})

    def step(name, fn):
        try:
            fn()
        except Exception as e:  # one failing call or region must not kill the whole scan
            out["errors"].append(f"{region}/{name}: {_code(e)}")
            log.warning("scan %s/%s failed: %s", region, name, e)

    ec2 = s.client("ec2")

    def security_groups():
        n = 0
        for g in paged(ec2, "describe_security_groups", "SecurityGroups"):
            n += 1
            why = _sg_open_admin(g)
            ev("SG_OPEN_ADMIN", "security_group", g["GroupId"], not why,
               f"{g.get('GroupName', '')}: {why}" if why else g.get("GroupName", ""))
        out["inventory"]["security_groups"] = n

    def volumes():
        n = unattached = 0
        for v in paged(ec2, "describe_volumes", "Volumes"):
            n += 1
            vid, size, vtype = v["VolumeId"], v.get("Size", 0), v.get("VolumeType", "gp2")
            ev("EBS_UNENCRYPTED", "ebs_volume", vid, bool(v.get("Encrypted")), f"{size} GiB {vtype}")
            if v.get("State") == "available":
                unattached += 1
                created = v.get("CreateTime")
                created = created.strftime("%Y-%m-%d") if created else "unknown date"
                save("EBS_UNATTACHED", "Unattached EBS volume", "ebs_volume", vid,
                     size * EBS_PRICE.get(vtype, 0.10),
                     f"{size} GiB {vtype}, created {created}, not attached to any instance")
                        # Potential savings: gp2 -> gp3
            if vtype == "gp2":
                estimated_saving = size * (
                    EBS_PRICE["gp2"] - EBS_PRICE["gp3"]
                )

                if estimated_saving > 0:
                    save(
                        "EBS_GP2_TO_GP3",
                        "Potential gp2 to gp3 migration",
                        "ebs_volume",
                        vid,
                        estimated_saving,
                        (
                            f"{size} GiB gp2 volume. gp3 may reduce "
                            f"storage cost; verify IOPS and throughput "
                            f"requirements before migration."
                        )
                    )
        out["inventory"]["ebs_volumes"] = n
        out["inventory"]["ebs_unattached"] = unattached

    def addresses():
        addrs = ec2.describe_addresses().get("Addresses", [])
        out["inventory"]["elastic_ips"] = len(addrs)
        for a in addrs:
            if not (a.get("AssociationId") or a.get("InstanceId") or a.get("NetworkInterfaceId")):
                save("EIP_UNASSOCIATED", "Unassociated Elastic IP", "elastic_ip",
                     a.get("AllocationId") or a.get("PublicIp"), EIP_MONTHLY,
                     f"{a.get('PublicIp')} is allocated but not attached to anything")

    def instances():
        running = stopped = 0
        for r in paged(ec2, "describe_instances", "Reservations"):
            for i in r.get("Instances", []):
                state = i.get("State", {}).get("Name")
                if state in ("terminated", "shutting-down"):
                    continue
                running += state == "running"
                stopped += state == "stopped"
                ev("EC2_IMDSV2", "ec2_instance", i["InstanceId"],
                   i.get("MetadataOptions", {}).get("HttpTokens") == "required",
                   f"{i.get('InstanceType', '')} ({state})")
        out["inventory"]["ec2_running"] = running
        out["inventory"]["ec2_stopped"] = stopped

    def nat():
        out["inventory"]["nat_gateways"] = sum(
            1 for n in paged(ec2, "describe_nat_gateways", "NatGateways")
            if n.get("State") in ("available", "pending"))

    def vpcs():
        out["inventory"]["vpcs"] = len(ec2.describe_vpcs().get("Vpcs", []))

    def snapshots():
        out["inventory"]["snapshots"] = sum(1 for _ in paged(ec2, "describe_snapshots", "Snapshots", OwnerIds=["self"]))

    def load_balancers():
        out["inventory"]["load_balancers"] = sum(
            1 for _ in paged(s.client("elbv2"), "describe_load_balancers", "LoadBalancers"))

    def rds():
        n = 0
        for d in paged(s.client("rds"), "describe_db_instances", "DBInstances"):
            n += 1
            rid = d["DBInstanceIdentifier"]
            ev("RDS_PUBLIC", "rds_instance", rid, not d.get("PubliclyAccessible"), d.get("Engine", ""))
            ev("RDS_UNENCRYPTED", "rds_instance", rid, bool(d.get("StorageEncrypted")), d.get("Engine", ""))
                        # Automated backup retention
            backup_days = d.get("BackupRetentionPeriod", 0)

            ev(
                "RDS_BACKUP_RETENTION",
                "rds_instance",
                rid,
                backup_days > 0,
                f"Automated backup retention: {backup_days} day(s)"
            )

            # Deletion protection
            deletion_protection = d.get("DeletionProtection", False)

            ev(
                "RDS_DELETE_PROTECTION",
                "rds_instance",
                deletion_protection,
                f"Deletion protection enabled: {deletion_protection}"
            )
        out["inventory"]["rds_instances"] = n

    def functions():
        client = s.client("lambda")
        total = 0

        for fn in paged(client, "list_functions", "Functions"):
            total += 1

            function_name = fn["FunctionName"]
            runtime = fn.get("Runtime")

            # Runtime can be absent for some container-image functions.
            if runtime:
                supported = runtime not in DEPRECATED_LAMBDA_RUNTIMES

                ev(
                    "LAMBDA_RUNTIME",
                    "lambda_function",
                    function_name,
                    supported,
                    f"Runtime: {runtime}"
                )

        out["inventory"]["lambda_functions"] = total

    for name, fn in (("security_groups", security_groups), ("volumes", volumes), ("addresses", addresses),
                     ("instances", instances), ("nat_gateways", nat), ("vpcs", vpcs),
                     ("snapshots", snapshots), ("load_balancers", load_balancers),
                     ("rds", rds), ("lambda", functions)):
        step(name, fn)

    try:
        out["hub"] = hub_region(s.client("securityhub"))
    except Exception as e:
        out["hub"] = {"enabled": None, "error": _code(e)}
    return out


# ------------------------------------------------------------------ account-wide (S3, IAM)
def scan_global(creds):
    s = boto3.Session(**_creds_kwargs(creds, HOME_REGION))
    out = {"inventory": {}, "evals": [], "skipped": set(), "errors": []}

    try:
        s3 = s.client("s3")
        buckets = s3.list_buckets().get("Buckets", [])
        out["inventory"]["s3_buckets"] = len(buckets)
        for b in buckets[:200]:
            name = b["Name"]
            try:
                cfg = s3.get_public_access_block(Bucket=name)["PublicAccessBlockConfiguration"]
                ok = all(cfg.get(k) for k in ("BlockPublicAcls", "IgnorePublicAcls",
                                              "BlockPublicPolicy", "RestrictPublicBuckets"))
                out["evals"].append({"check_id": "S3_PUBLIC_BLOCK", "resource_type": "s3_bucket",
                                     "resource_id": name, "region": "global", "passed": ok,
                                     "detail": "" if ok else "public access block is partly off"})
            except ClientError as e:
                code = _code(e)
                if code == "NoSuchPublicAccessBlockConfiguration":
                    out["evals"].append({"check_id": "S3_PUBLIC_BLOCK", "resource_type": "s3_bucket",
                                         "resource_id": name, "region": "global", "passed": False,
                                         "detail": "no bucket-level public access block"})
                elif code in DENIED:
                    out["skipped"].add("S3_PUBLIC_BLOCK")  # role lacks s3:GetBucketPublicAccessBlock
                    break
                else:
                    out["errors"].append(f"s3/{name}: {code}")
    except Exception as e:
        out["errors"].append(f"s3: {_code(e)}")

    try:
        summary = s.client("iam").get_account_summary()["SummaryMap"]
        out["evals"].append({"check_id": "IAM_ROOT_MFA", "resource_type": "iam_account",
                             "resource_id": "root", "region": "global",
                             "passed": summary.get("AccountMFAEnabled", 0) == 1,
                             "detail": "root user has no MFA device"})
    except ClientError as e:
        if _code(e) in DENIED:
            out["skipped"].add("IAM_ROOT_MFA")  # role lacks iam:GetAccountSummary
        else:
            out["errors"].append(f"iam: {_code(e)}")
    except Exception as e:
        out["errors"].append(f"iam: {_code(e)}")
    return out


# ------------------------------------------------------------------ scoring
def evaluate(evals, skipped):
    """Score = severity-weighted share of resources that pass, over the checks that apply.
    Each check earns partial credit (e.g. 98 of 100 volumes encrypted = 98% of that check),
    so one bad resource does not zero a whole check. Failing resources are still listed as findings."""
    checks, counts = [], {k: 0 for k in SEV_ORDER}
    earned = possible = 0.0
    for cid, (sev, title) in CHECKS.items():
        rows = [e for e in evals if e["check_id"] == cid]
        failed = sum(1 for e in rows if not e["passed"])
        status = "skipped" if cid in skipped else "na" if not rows else "fail" if failed else "pass"
        if status == "fail":
            counts[sev] += failed
        if status in ("pass", "fail"):
            possible += SEV_WEIGHT[sev]
            earned += SEV_WEIGHT[sev] * (len(rows) - failed) / len(rows)
        checks.append({"check_id": cid, "title": title, "severity": sev, "status": status,
                       "failed": failed, "total": len(rows)})
    applicable = [c for c in checks if c["status"] in ("pass", "fail")]
    score = int(100 * earned / possible + 1e-9) if possible else None  # floor: 100 = no failures
    return checks, score, counts, len(applicable), sum(1 for c in applicable if c["status"] == "pass")


def combine_hub(items):
    on = [h for h in items if h.get("enabled")]
    if on:
        scores = [h["score"] for h in on if h.get("score") is not None]
        note = f"Security Hub enabled in {len(on)} region(s); findings are summed across regions."
        if any(h.get("truncated") for h in on):
            note += f" Only the first {HUB_MAX_FINDINGS} findings per region were read."
        return {"enabled": True, "score": round(sum(scores) / len(scores)) if scores else None,
                **{k: sum(h.get(k, 0) for h in on) for k in SEV_ORDER}, "note": note}
    if items and all(h.get("enabled") is False for h in items):
        return {"enabled": False, "note": "Security Hub is not enabled in any scanned region."}
    errs = sorted({h.get("error") for h in items if h.get("error")})
    return {"enabled": None, "note": f"Could not read Security Hub ({', '.join(errs) or 'unknown'})."}


# ------------------------------------------------------------------ persistence
def start_scan(account_id):
    with Session(engine) as s, s.begin():
        run = ScanRun(account_id=account_id, status="running")
        s.add(run)
        s.flush()
        return run.id


def finish_scan(scan_id, status, error=None):
    with Session(engine) as s, s.begin():
        s.execute(update(ScanRun).where(ScanRun.id == scan_id)
                  .values(status=status, finished_at=_now(), error=error))


def save_results(account_id, scan_id, inventory, security_findings, savings, checks, score, counts,
                 total, passed, hub):
    now = _now()
    with Session(engine) as s, s.begin():
        s.execute(delete(InventoryItem).where(InventoryItem.account_id == account_id))
        if inventory:
            s.execute(insert(InventoryItem), [
                {"account_id": account_id, "region": r, "resource_type": t, "count": n}
                for (r, t), n in inventory.items()])

        first_seen = dict(s.execute(select(Finding.finding_key, Finding.first_seen)
                                    .where(Finding.account_id == account_id)).all())
        s.execute(delete(Finding).where(Finding.account_id == account_id))
        rows = []
        for category, items in (("security", security_findings), ("savings", savings)):
            for f in items:
                key = f"{f['check_id']}|{f['region']}|{f['resource_id']}"
                rows.append({"account_id": account_id, "finding_key": key[:300], "category": category,
                             "check_id": f["check_id"], "severity": f["severity"], "title": f["title"][:200],
                             "resource_type": f["resource_type"], "resource_id": f["resource_id"][:200],
                             "region": f["region"], "detail": f.get("detail"),
                             "monthly_savings": f.get("monthly_savings"),
                             "first_seen": first_seen.get(key[:300], now), "last_seen": now})
        if rows:
            s.execute(insert(Finding), rows)

        s.execute(insert(SecurityScore).values(
            scan_id=scan_id, account_id=account_id, scanned_at=now, score=score, checks_total=total,
            checks_passed=passed, critical=counts["critical"], high=counts["high"],
            medium=counts["medium"], low=counts["low"], checks=checks,
            hub_enabled=hub["enabled"], hub_score=hub.get("score"),
            hub_critical=hub.get("critical"), hub_high=hub.get("high"),
            hub_medium=hub.get("medium"), hub_low=hub.get("low"), hub_note=hub.get("note")))


# ------------------------------------------------------------------ orchestration
def list_regions(creds):
    env = os.getenv("SCAN_REGIONS")
    if env:
        return [r.strip() for r in env.split(",") if r.strip()]
    ec2 = boto3.Session(**_creds_kwargs(creds, HOME_REGION)).client("ec2")
    return sorted(r["RegionName"] for r in ec2.describe_regions()["Regions"])


def scan_account(account, scan_id=None):
    """Full scan of one account. Never raises; returns True on success."""
    account_id = account["account_id"]
    scan_id = scan_id or start_scan(account_id)
    try:
        creds = sync.assume(account, duration=3600)
        regions = list_regions(creds)
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            results = list(ex.map(lambda r: scan_region(creds, r), regions))
        glob = scan_global(creds)

        inventory, evals, savings, errors = {}, list(glob["evals"]), [], list(glob["errors"])
        for r in results:
            for t, n in r["inventory"].items():
                inventory[(r["region"], t)] = n
            evals += r["evals"]
            savings += r["savings"]
            errors += r["errors"]
        for t, n in glob["inventory"].items():
            inventory[("global", t)] = n

        checks, score, counts, total, passed = evaluate(evals, glob["skipped"])
        sec_findings = []
        for e in evals:
            if not e["passed"]:
                sev, title = CHECKS[e["check_id"]]
                sec_findings.append({"check_id": e["check_id"], "severity": sev, "title": title,
                                     "resource_type": e["resource_type"], "resource_id": e["resource_id"],
                                     "region": e["region"], "detail": e["detail"]})
        sec_findings.sort(key=lambda f: SEV_ORDER.index(f["severity"]))
        savings.sort(key=lambda f: -f["monthly_savings"])

        hub = combine_hub([r["hub"] for r in results if r["hub"]])
        save_results(account_id, scan_id, inventory, sec_findings[:MAX_FINDINGS], savings[:MAX_FINDINGS],
                     checks, score, counts, total, passed, hub)
        finish_scan(scan_id, "done", f"partial: {'; '.join(errors[:5])}" if errors else None)
        log.info("account=%s scan done score=%s savings=%d findings=%d errors=%d",
                 account_id, score, len(savings), len(sec_findings), len(errors))
        return True
    except Exception as e:
        log.exception("account=%s scan FAILED", account_id)
        finish_scan(scan_id, "failed", f"{type(e).__name__}: {e}"[:500])
        return False


def scan_many(items):
    """items = [(account, scan_id), ...]. Scans several accounts in parallel; never raises."""
    with ThreadPoolExecutor(max_workers=ACCOUNT_WORKERS) as ex:
        return list(ex.map(lambda it: scan_account(it[0], it[1]), items))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--account-id")
    p.add_argument("--all", action="store_true")
    args = p.parse_args()
    if not (args.account_id or args.all):
        p.error("use --account-id <id> or --all")
    accounts = sync.load_accounts(None if args.all else args.account_id)
    if not accounts:
        log.error("no matching accounts (accounts need a role_arn)")
        raise SystemExit(1)
    failed = sum(not scan_account(a) for a in accounts)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
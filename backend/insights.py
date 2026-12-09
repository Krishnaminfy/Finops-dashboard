"""
backend/insights.py (FastAPI router) - security score, recommendations, inventory, budgets, summary.

Read endpoints only query the database. The only thing that talks to AWS is POST /api/scan/{id},
which starts a background scan (jobs/scan.py).
"""
import calendar
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common import DATA_LAG_DAYS, num, scope_codes
from jobs import scan, sync
from models import (AwsAccount, Budget, CostByService, Customer, Finding, InventoryItem,
                    ScanRun, SecurityScore, User)

router = APIRouter(prefix="/api", tags=["insights"])

STALE_SCAN = timedelta(minutes=30)  # a 'running' scan older than this is treated as dead
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def get_db():
    with Session(sync.engine) as session:
        yield session


def iso(dt):
    return dt.isoformat() if dt else None


def aware(dt):
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def latest_scores(db, codes=None):
    """account_id -> its most recent SecurityScore row (optionally only for these client codes)."""
    newest = select(func.max(SecurityScore.scan_id)).group_by(SecurityScore.account_id)
    q = select(SecurityScore).where(SecurityScore.scan_id.in_(newest))
    if codes is not None:
        q = q.join(AwsAccount, AwsAccount.account_id == SecurityScore.account_id) \
             .where(AwsAccount.customer_code.in_(codes))
    return {r.account_id: r for r in db.scalars(q).all()}


def get_account(db, account_id):
    acc = db.scalar(select(AwsAccount).where(AwsAccount.account_id == account_id))
    if not acc:
        raise HTTPException(404, "Unknown account")
    return acc


# ------------------------------------------------------------------ scans
def run_dict(run):
    status, error = run.status, run.error
    if status == "running" and aware(run.started_at) < datetime.now(timezone.utc) - STALE_SCAN:
        status, error = "failed", "The scan did not finish (the server may have restarted). Run it again."
    return {"id": run.id, "account_id": run.account_id, "status": status, "error": error,
            "started_at": iso(run.started_at), "finished_at": iso(run.finished_at)}


@router.post("/scan/{account_id}", status_code=202)
def start_scan(account_id: str, bg: BackgroundTasks, db: Session = Depends(get_db)):
    get_account(db, account_id)
    accounts = sync.load_accounts(account_id)
    if not accounts:
        raise HTTPException(400, "This account is not connected (no role). Onboard it first.")
    current = db.scalar(select(ScanRun).where(ScanRun.account_id == account_id, ScanRun.status == "running")
                        .order_by(ScanRun.id.desc()).limit(1))
    if current and run_dict(current)["status"] == "running":
        return run_dict(current)  # a scan is already in progress; just follow it
    scan_id = scan.start_scan(account_id)
    bg.add_task(scan.scan_account, accounts[0], scan_id)
    return run_dict(db.get(ScanRun, scan_id) or ScanRun(id=scan_id, status="running",
                                                        started_at=datetime.now(timezone.utc)))


MAX_BATCH = 50


def parse_ids(text):
    out = []
    for a in (text or "").split(","):
        a = a.strip()
        if a and a not in out:
            out.append(a)
    return out


class ScansIn(BaseModel):
    account_ids: list[str]


@router.post("/scans", status_code=202)
def start_scans(body: ScansIn, bg: BackgroundTasks, db: Session = Depends(get_db)):
    """Fresh check for several accounts at once. Demo accounts (no role) are skipped, not failed."""
    ids = parse_ids(",".join(body.account_ids))
    if not ids:
        raise HTTPException(400, "Choose at least one account.")
    if len(ids) > MAX_BATCH:
        raise HTTPException(400, f"Choose at most {MAX_BATCH} accounts at a time.")
    known = set(db.scalars(select(AwsAccount.account_id).where(AwsAccount.account_id.in_(ids))))
    connected = {a["account_id"]: a for a in sync.load_accounts(ids)}
    running = {}
    for r in db.scalars(select(ScanRun).where(ScanRun.account_id.in_(ids), ScanRun.status == "running")
                        .order_by(ScanRun.id)):
        if run_dict(r)["status"] == "running":
            running[r.account_id] = r
    runs, skipped, todo = [], [], []
    for aid in ids:
        if aid not in known:
            skipped.append({"account_id": aid, "reason": "Unknown account"})
        elif aid not in connected:
            skipped.append({"account_id": aid, "reason": "Demo account (no AWS role)"})
        elif aid in running:  # already being scanned: just follow it
            runs.append(run_dict(running[aid]))
        else:
            scan_id = scan.start_scan(aid)
            todo.append((connected[aid], scan_id))
            runs.append({"id": scan_id, "account_id": aid, "status": "running", "error": None,
                         "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None})
    if todo:
        bg.add_task(scan.scan_many, todo)
    return {"runs": runs, "skipped": skipped}


@router.get("/scans")
def scans_status(account_ids: str, db: Session = Depends(get_db)):
    """Latest scan run per account, for following a batch."""
    ids = parse_ids(account_ids)
    if not ids:
        return {"runs": []}
    newest = select(func.max(ScanRun.id)).where(ScanRun.account_id.in_(ids)).group_by(ScanRun.account_id)
    return {"runs": [run_dict(r) for r in db.scalars(select(ScanRun).where(ScanRun.id.in_(newest)))]}


@router.get("/scan/{account_id}")
def scan_status(account_id: str, db: Session = Depends(get_db)):
    run = db.scalar(select(ScanRun).where(ScanRun.account_id == account_id).order_by(ScanRun.id.desc()).limit(1))
    return run_dict(run) if run else {"status": "none"}


# ------------------------------------------------------------------ security
def score_row(sc):
    return {"score": sc.score, "checks_total": sc.checks_total, "checks_passed": sc.checks_passed,
            "critical": sc.critical, "high": sc.high, "medium": sc.medium, "low": sc.low,
            "hub_enabled": sc.hub_enabled, "hub_score": sc.hub_score, "hub_critical": sc.hub_critical,
            "hub_high": sc.hub_high, "hub_medium": sc.hub_medium, "hub_low": sc.hub_low,
            "scanned_at": iso(sc.scanned_at)}


@router.get("/security/overview")
def security_overview(customer_code: str | None = None, pmo: str | None = None,
                      db: Session = Depends(get_db)):
    q = (select(AwsAccount.account_id, AwsAccount.account_name, AwsAccount.customer_code,
                AwsAccount.role_arn, User.name)
         .select_from(AwsAccount)
         .join(Customer, Customer.customer_code == AwsAccount.customer_code)
         .outerjoin(User, User.email == Customer.manager_email)
         .order_by(AwsAccount.customer_code, AwsAccount.account_id))
    if customer_code:
        q = q.where(AwsAccount.customer_code == customer_code)
    codes = scope_codes(db, pmo)
    if codes is not None:
        q = q.where(AwsAccount.customer_code.in_(codes))
    scores = latest_scores(db)
    out = []
    for acc, name, cust, role, pmo in db.execute(q):
        sc = scores.get(acc)
        base = {"account_id": acc, "account_name": name, "customer_code": cust, "pmo_name": pmo,
                "connected": role is not None}
        out.append({**base, **(score_row(sc) if sc else {"score": None, "scanned_at": None,
                                                          "critical": 0, "high": 0, "medium": 0, "low": 0,
                                                          "hub_enabled": None, "hub_score": None})})
    return out


@router.get("/security/{account_id}")
def security_detail(account_id: str, db: Session = Depends(get_db)):
    acc = get_account(db, account_id)
    hist = list(reversed(db.scalars(select(SecurityScore).where(SecurityScore.account_id == account_id)
                                    .order_by(SecurityScore.scan_id.desc()).limit(26)).all()))
    latest = hist[-1] if hist else None
    findings = db.scalars(select(Finding).where(Finding.account_id == account_id,
                                                Finding.category == "security")).all()
    findings.sort(key=lambda f: (SEV_RANK.get(f.severity, 9), f.check_id, f.resource_id))
    last_run = db.scalar(select(ScanRun).where(ScanRun.account_id == account_id, ScanRun.status == "done")
                         .order_by(ScanRun.id.desc()).limit(1))
    return {
        "scan_note": last_run.error if last_run else None,
        "account": {"account_id": acc.account_id, "account_name": acc.account_name,
                    "customer_code": acc.customer_code, "connected": acc.role_arn is not None},
        "history": [{"scanned_at": iso(h.scanned_at), "score": h.score} for h in hist],
        "latest": {**score_row(latest), "checks": latest.checks or [], "hub_note": latest.hub_note} if latest else None,
        "findings": [{"severity": f.severity, "check_id": f.check_id, "title": f.title,
                      "resource_type": f.resource_type, "resource_id": f.resource_id,
                      "region": f.region, "detail": f.detail, "first_seen": iso(f.first_seen)}
                     for f in findings],
    }


# ------------------------------------------------------------------ recommendations (savings)
def recommendations_one(account_id, db):
    get_account(db, account_id)
    items = db.scalars(select(Finding).where(Finding.account_id == account_id,
                                             Finding.category == "savings")).all()
    items.sort(key=lambda f: -float(f.monthly_savings or 0))
    last = db.scalar(select(ScanRun).where(ScanRun.account_id == account_id, ScanRun.status == "done")
                     .order_by(ScanRun.id.desc()).limit(1))
    total = sum(float(f.monthly_savings or 0) for f in items)
    return {"scanned_at": iso(last.finished_at) if last else None, "note": last.error if last else None,
            "total_monthly": round(total, 2),
            "items": [{"check_id": f.check_id, "title": f.title, "resource_type": f.resource_type,
                       "resource_id": f.resource_id, "region": f.region, "detail": f.detail,
                       "monthly_savings": num(f.monthly_savings), "first_seen": iso(f.first_seen)}
                      for f in items]}


@router.get("/recommendations")
def recommendations_multi(account_ids: str | None = None, customer_code: str | None = None,
                          db: Session = Depends(get_db)):
    """Savings opportunities for one or more accounts, with a per-account summary."""
    ids = parse_ids(account_ids)
    if not ids and not customer_code:
        raise HTTPException(400, "Choose at least one account.")
    q = select(AwsAccount.account_id, AwsAccount.account_name, AwsAccount.customer_code, AwsAccount.role_arn)
    if ids:
        q = q.where(AwsAccount.account_id.in_(ids))
    if customer_code:
        q = q.where(AwsAccount.customer_code == customer_code)
    accts = db.execute(q.order_by(AwsAccount.customer_code, AwsAccount.account_id)).all()
    acc_ids = [a[0] for a in accts]
    if not acc_ids:
        return {"accounts": [], "items": [], "total_monthly": 0, "scanned_accounts": 0, "truncated": False}

    newest = (select(func.max(ScanRun.id)).where(ScanRun.account_id.in_(acc_ids), ScanRun.status == "done")
              .group_by(ScanRun.account_id))
    last = {r.account_id: r for r in db.scalars(select(ScanRun).where(ScanRun.id.in_(newest)))}
    scores = latest_scores(db)
    finds = db.scalars(select(Finding).where(Finding.account_id.in_(acc_ids), Finding.category == "savings")).all()
    finds.sort(key=lambda f: -float(f.monthly_savings or 0))

    per = {}
    for f in finds:
        p = per.setdefault(f.account_id, [0, 0.0])
        p[0] += 1
        p[1] += float(f.monthly_savings or 0)
    names = {a: (n, c) for a, n, c, _ in accts}
    return {
        "accounts": [{"account_id": a, "account_name": n, "customer_code": c, "connected": role is not None,
                      "scanned_at": iso(last[a].finished_at) if a in last else None,
                      "note": last[a].error if a in last else None,
                      "items": per.get(a, [0, 0])[0], "monthly_savings": round(per.get(a, [0, 0.0])[1], 2),
                      "score": scores[a].score if a in scores else None}
                     for a, n, c, role in accts],
        "scanned_accounts": len(last),
        "total_monthly": round(sum(v[1] for v in per.values()), 2),
        "truncated": len(finds) > 1000,
        "items": [{"account_id": f.account_id, "account_name": names[f.account_id][0],
                   "customer_code": names[f.account_id][1], "check_id": f.check_id, "title": f.title,
                   "resource_id": f.resource_id, "region": f.region, "detail": f.detail,
                   "monthly_savings": num(f.monthly_savings), "first_seen": iso(f.first_seen)}
                  for f in finds[:1000]],
    }


@router.get("/recommendations/{account_id}")
def recommendations(account_id: str, db: Session = Depends(get_db)):
    return recommendations_one(account_id, db)


# ------------------------------------------------------------------ inventory
@router.get("/inventory")
def inventory(customer_code: str | None = None, account_ids: str | None = None,
              pmo: str | None = None, db: Session = Depends(get_db)):
    q = (select(InventoryItem.account_id, InventoryItem.region, InventoryItem.resource_type,
                InventoryItem.count, AwsAccount.account_name, AwsAccount.customer_code)
         .join(AwsAccount, AwsAccount.account_id == InventoryItem.account_id))
    if customer_code:
        q = q.where(AwsAccount.customer_code == customer_code)
    ids = [a.strip() for a in (account_ids or "").split(",") if a.strip()]
    if ids:
        q = q.where(InventoryItem.account_id.in_(ids))
    codes = scope_codes(db, pmo)
    if codes is not None:
        q = q.where(AwsAccount.customer_code.in_(codes))
    types, regions, accounts = {}, {}, {}
    for acc, region, rtype, n, name, cust in db.execute(q):
        types[rtype] = types.get(rtype, 0) + n
        if region != "global" and rtype in ("ec2_running", "ec2_stopped", "ebs_volumes", "rds_instances",
                                            "lambda_functions", "load_balancers", "nat_gateways"):
            regions[region] = regions.get(region, 0) + n
        a = accounts.setdefault(acc, {"account_id": acc, "account_name": name,
                                      "customer_code": cust, "counts": {}})
        a["counts"][rtype] = a["counts"].get(rtype, 0) + n
    return {"types": types,
            "regions": sorted(({"region": r, "count": n} for r, n in regions.items()), key=lambda x: -x["count"]),
            "accounts": sorted(accounts.values(), key=lambda a: (a["customer_code"], a["account_id"])),
            "scanned_accounts": len(accounts)}


# ------------------------------------------------------------------ budgets
def compute_budgets(db, codes=None):
    """Budget vs actual for the month of the latest data day (data lags about 2 days).
    codes: only these clients (None = all)."""
    end = date.today() - timedelta(days=DATA_LAG_DAYS)
    start = end.replace(day=1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end.replace(day=1)
    cur = func.sum(CostByService.cost).filter(CostByService.usage_date.between(start, end))
    prev = func.sum(CostByService.cost).filter(CostByService.usage_date.between(prev_start, prev_end))
    rows = db.execute(
        select(Customer.customer_code, User.name, Budget.monthly_amount, cur, prev)
        .select_from(Customer)
        .join(AwsAccount, AwsAccount.customer_code == Customer.customer_code)
        .outerjoin(User, User.email == Customer.manager_email)
        .outerjoin(Budget, Budget.customer_code == Customer.customer_code)
        .outerjoin(CostByService, CostByService.account_id == AwsAccount.account_id)
        .group_by(Customer.customer_code, User.name, Budget.monthly_amount)
        .order_by(Customer.customer_code)).all()
    days_in_month = calendar.monthrange(end.year, end.month)[1]
    out = []
    for code, pmo, budget, mtd, prv in rows:
        if codes is not None and code not in codes:
            continue
        mtd, budget = float(mtd or 0), None if budget is None else float(budget)
        forecast = mtd / end.day * days_in_month
        status = ("no_budget" if budget is None else "over" if mtd > budget
                  else "at_risk" if forecast > budget else "on_track")
        out.append({"customer_code": code, "pmo_name": pmo, "budget": budget, "mtd": round(mtd, 2),
                    "forecast": round(forecast, 2), "previous_month": num(prv), "status": status,
                    "pct_used": round(100 * mtd / budget, 1) if budget else None,
                    "month": start.strftime("%B %Y"), "days_elapsed": end.day, "days_in_month": days_in_month})
    return out


@router.get("/budgets")
def budgets(pmo: str | None = None, db: Session = Depends(get_db)):
    return compute_budgets(db, scope_codes(db, pmo))


class BudgetIn(BaseModel):
    monthly_amount: float = Field(ge=0)  # 0 removes the budget


@router.put("/budgets/{customer_code}")
def set_budget(customer_code: str, body: BudgetIn, db: Session = Depends(get_db)):
    if not db.get(Customer, customer_code):
        raise HTTPException(404, "Unknown client")
    row = db.get(Budget, customer_code)
    if body.monthly_amount == 0:
        if row:
            db.delete(row)
    elif row:
        row.monthly_amount = body.monthly_amount
    else:
        db.add(Budget(customer_code=customer_code, monthly_amount=body.monthly_amount))
    db.commit()
    return {"customer_code": customer_code, "monthly_amount": body.monthly_amount}


# ------------------------------------------------------------------ executive summary
@router.get("/summary")
def summary(pmo: str | None = None, db: Session = Depends(get_db)):
    codes = scope_codes(db, pmo)
    scores = latest_scores(db, codes)
    values = [s.score for s in scores.values() if s.score is not None]
    savings_q = select(func.sum(Finding.monthly_savings)).where(Finding.category == "savings")
    accounts_q = select(func.count()).select_from(AwsAccount)
    if codes is not None:
        savings_q = savings_q.join(AwsAccount, AwsAccount.account_id == Finding.account_id) \
                             .where(AwsAccount.customer_code.in_(codes))
        accounts_q = accounts_q.where(AwsAccount.customer_code.in_(codes))
    bud = compute_budgets(db, codes)
    return {"avg_security_score": round(sum(values) / len(values)) if values else None,
            "accounts_scanned": len(scores),
            "accounts_total": db.scalar(accounts_q),
            "critical_high_open": sum(s.critical + s.high for s in scores.values()),
            "monthly_savings": num(db.scalar(savings_q)) or 0,
            "budgets_over": sum(b["status"] == "over" for b in bud),
            "budgets_at_risk": sum(b["status"] == "at_risk" for b in bud),
            "budgets_set": sum(b["budget"] is not None for b in bud)}


# ------------------------------------------------------------------ PMOs (for the view filter)
@router.get("/pmos")
def pmos(db: Session = Depends(get_db)):
    rows = db.execute(
        select(User.email, User.name, func.count(Customer.customer_code))
        .select_from(User).outerjoin(Customer, Customer.manager_email == User.email)
        .where(User.role == "account_manager", User.is_active.is_(True))
        .group_by(User.email, User.name).order_by(User.name)).all()
    return [{"email": e, "name": n, "clients": c} for e, n, c in rows]
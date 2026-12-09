import calendar
import logging
import os
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, extract, func, select
from sqlalchemy.orm import Session


from chat import router as chat_router




from models import AwsAccount, CostByService, Customer, Finding, User
from common import DATA_LAG_DAYS, num, periods, prev_is_complete, scope_codes
from insights import compute_budgets, latest_scores, router as insights_router
from onboarding import router as onboarding_router

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)
engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)

log = logging.getLogger("api")
app = FastAPI(title="Minfy FinOps API")


@app.middleware("http")
async def surface_errors(request, call_next):
    """Turn crashes into JSON 500s. This must be added BEFORE the CORS middleware so CORS
    headers are still attached; otherwise the browser hides the real error behind
    'Failed to fetch'. (Dev convenience: hide the detail text before real customers.)"""
    try:
        return await call_next(request)
    except Exception as e:
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": f"Server error: {type(e).__name__}: {str(e)[:300]}"},
                            status_code=500)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST", "PUT"],  # POST: onboarding + scans, PUT: budgets
    allow_headers=["*"],
)
app.include_router(onboarding_router)
app.include_router(insights_router)
app.include_router(chat_router)

def get_db():
    with Session(engine) as session:
        yield session


def pmo_map(db: Session):
    """customer_code -> PMO (account manager) name."""
    rows = db.execute(select(Customer.customer_code, User.name).select_from(Customer)
                      .outerjoin(User, User.email == Customer.manager_email)).all()
    return dict(rows)


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok"}


@app.get("/api/customers")
def customers(pmo: str | None = None, db: Session = Depends(get_db)):
    active = func.count().filter(AwsAccount.status == "active")
    rows = db.execute(
        select(AwsAccount.customer_code, func.count(), active, func.max(AwsAccount.last_sync))
        .group_by(AwsAccount.customer_code).order_by(AwsAccount.customer_code)
    ).all()
    codes = scope_codes(db, pmo)
    if codes is not None:
        rows = [r for r in rows if r[0] in codes]
    pmos = pmo_map(db)
    return [{"code": c, "accounts": n, "active_accounts": a,
             "status": "active" if a else "pending", "pmo_name": pmos.get(c),
             "last_sync": ls.isoformat() if ls else None} for c, n, a, ls in rows]


@app.get("/api/overview")
def overview(days: int = Query(30, ge=1, le=90), pmo: str | None = None, db: Session = Depends(get_db)):
    start, end, p_start, p_end = periods(days)
    cur = func.sum(CostByService.cost).filter(CostByService.usage_date.between(start, end))
    prev = func.sum(CostByService.cost).filter(CostByService.usage_date.between(p_start, p_end))
    rows = db.execute(
        select(AwsAccount.customer_code, func.count(func.distinct(AwsAccount.account_id)), cur, prev)
        .select_from(AwsAccount)
        .outerjoin(CostByService, CostByService.account_id == AwsAccount.account_id)
        .group_by(AwsAccount.customer_code).order_by(AwsAccount.customer_code)
    ).all()
    ok = prev_is_complete(db, p_start)
    codes = scope_codes(db, pmo)
    if codes is not None:
        rows = [r for r in rows if r[0] in codes]
    pmos = pmo_map(db)
    return [{"customer_code": c, "accounts": n, "total": num(t), "pmo_name": pmos.get(c),
             "prev_total": num(p) if ok else None} for c, n, t, p in rows]


@app.get("/api/clients")
def clients(days: int = Query(30, ge=1, le=90), pmo: str | None = None, db: Session = Depends(get_db)):
    """One summary per client for the Dashboard boxes: spend, trend, PMO, security, savings, budget."""
    start, end, p_start, p_end = periods(days)
    cur = func.sum(CostByService.cost).filter(CostByService.usage_date.between(start, end))
    prev = func.sum(CostByService.cost).filter(CostByService.usage_date.between(p_start, p_end))
    n_active = func.count(func.distinct(AwsAccount.account_id)).filter(AwsAccount.status == "active")
    rows = db.execute(
        select(AwsAccount.customer_code, func.count(func.distinct(AwsAccount.account_id)), n_active, cur, prev)
        .select_from(AwsAccount)
        .outerjoin(CostByService, CostByService.account_id == AwsAccount.account_id)
        .group_by(AwsAccount.customer_code).order_by(AwsAccount.customer_code)).all()
    codes = scope_codes(db, pmo)
    if codes is not None:
        rows = [r for r in rows if r[0] in codes]

    daily = db.execute(
        select(AwsAccount.customer_code, CostByService.usage_date, func.sum(CostByService.cost))
        .select_from(CostByService).join(AwsAccount, AwsAccount.account_id == CostByService.account_id)
        .where(CostByService.usage_date.between(start, end))
        .group_by(AwsAccount.customer_code, CostByService.usage_date)).all()
    by_client = {}
    for code, d, c in daily:
        by_client.setdefault(code, {})[d] = float(c)
    day_list = [start + timedelta(days=i) for i in range(days)]

    acct_client = dict(db.execute(select(AwsAccount.account_id, AwsAccount.customer_code)).all())
    sec = {}
    for aid, sc in latest_scores(db).items():
        s = sec.setdefault(acct_client.get(aid), {"scores": [], "ch": 0, "scanned": 0})
        s["scanned"] += 1
        s["ch"] += sc.critical + sc.high
        if sc.score is not None:
            s["scores"].append(sc.score)
    savings = dict(db.execute(
        select(AwsAccount.customer_code, func.sum(Finding.monthly_savings)).select_from(Finding)
        .join(AwsAccount, AwsAccount.account_id == Finding.account_id)
        .where(Finding.category == "savings").group_by(AwsAccount.customer_code)).all())
    budgets = {b["customer_code"]: b for b in compute_budgets(db)}
    pmos, ok = pmo_map(db), prev_is_complete(db, p_start)

    out = []
    for code, n, a, t, p in rows:
        s = sec.get(code, {"scores": [], "ch": 0, "scanned": 0})
        b = budgets.get(code, {})
        out.append({
            "customer_code": code, "pmo_name": pmos.get(code), "accounts": n, "active_accounts": a,
            "total": num(t), "prev_total": num(p) if ok else None,
            "trend": [round(by_client.get(code, {}).get(d, 0.0), 2) for d in day_list],
            "security_score": round(sum(s["scores"]) / len(s["scores"])) if s["scores"] else None,
            "security_scanned": s["scanned"], "critical_high": s["ch"],
            "monthly_savings": num(savings.get(code)) or 0,
            "budget": b.get("budget"), "budget_status": b.get("status", "no_budget"), "budget_pct": b.get("pct_used"),
        })
    return out


@app.get("/api/costs")
def costs(customer_code: str, days: int = Query(30, ge=1, le=90), db: Session = Depends(get_db)):
    if not db.scalar(select(AwsAccount.account_id).where(AwsAccount.customer_code == customer_code).limit(1)):
        raise HTTPException(404, "Unknown customer")
    start, end, p_start, p_end = periods(days)
    base = (select().select_from(CostByService)
            .join(AwsAccount, AwsAccount.account_id == CostByService.account_id)
            .where(AwsAccount.customer_code == customer_code))
    in_cur = CostByService.usage_date.between(start, end)

    daily = db.execute(base.add_columns(CostByService.usage_date, func.sum(CostByService.cost))
                       .where(in_cur).group_by(CostByService.usage_date)
                       .order_by(CostByService.usage_date)).all()
    by_service = db.execute(base.add_columns(CostByService.service, func.sum(CostByService.cost).label("c"))
                            .where(in_cur).group_by(CostByService.service)
                            .order_by(func.sum(CostByService.cost).desc())).all()
    by_account = db.execute(base.add_columns(AwsAccount.account_id, AwsAccount.account_name,
                                             func.sum(CostByService.cost).label("c"))
                            .where(in_cur).group_by(AwsAccount.account_id, AwsAccount.account_name)
                            .order_by(func.sum(CostByService.cost).desc())).all()
    prev_total = None
    if prev_is_complete(db, p_start):
        prev_total = num(db.scalar(base.add_columns(func.sum(CostByService.cost))
                                   .where(CostByService.usage_date.between(p_start, p_end))))
    return {
        "daily": [{"date": d.strftime("%m-%d"), "cost": num(c)} for d, c in daily],
        "byService": [{"service": s, "cost": num(c)} for s, c in by_service],
        "byAccount": [{"account_id": a, "account_name": n, "cost": num(c)} for a, n, c in by_account],
        "prevTotal": prev_total,
    }


@app.get("/api/accounts")
def accounts(days: int = Query(30, ge=1, le=90), pmo: str | None = None, db: Session = Depends(get_db)):
    """Account list with client, PMO and spend for the last N days."""
    start, end, _, _ = periods(days)
    cost = func.sum(CostByService.cost).filter(CostByService.usage_date.between(start, end))
    rows = db.execute(
        select(AwsAccount.account_id, AwsAccount.account_name, AwsAccount.customer_code,
               AwsAccount.status, AwsAccount.last_sync, User.name, AwsAccount.role_arn, cost)
        .select_from(AwsAccount)
        .join(Customer, Customer.customer_code == AwsAccount.customer_code)
        .outerjoin(User, User.email == Customer.manager_email)
        .outerjoin(CostByService, CostByService.account_id == AwsAccount.account_id)
        .group_by(AwsAccount.account_id, AwsAccount.account_name, AwsAccount.customer_code,
                  AwsAccount.status, AwsAccount.last_sync, User.name, AwsAccount.role_arn)
        .order_by(AwsAccount.customer_code, AwsAccount.account_id)
    ).all()
    codes = scope_codes(db, pmo)
    if codes is not None:
        rows = [r for r in rows if r[2] in codes]
    return [{"account_id": a, "account_name": n, "customer_code": c, "status": st,
             "last_sync": ls.isoformat() if ls else None, "pmo_name": p,
             "connected": role is not None, "cost": num(t)}
            for a, n, c, st, ls, p, role, t in rows]


@app.get("/api/costs/monthly")
def costs_monthly(customer_code: str | None = None, account_ids: str | None = None,
                  group_by: str = "service", pmo: str | None = None, db: Session = Depends(get_db)):
    """Month-wise cost (like Cost Explorer), summed from the daily rows.
    Scope: all accounts, one client (customer_code), and/or specific accounts (comma list).
    group_by: 'service' or 'account'. The current month is month-to-date."""
    if group_by not in ("service", "account"):
        raise HTTPException(400, "group_by must be 'service' or 'account'")
    ids = [a.strip() for a in (account_ids or "").split(",") if a.strip()]
    y, m = extract("year", CostByService.usage_date), extract("month", CostByService.usage_date)
    grp = CostByService.service if group_by == "service" else CostByService.account_id
    q = (select(y, m, grp, func.sum(CostByService.cost)).select_from(CostByService)
         .join(AwsAccount, AwsAccount.account_id == CostByService.account_id))
    if customer_code:
        q = q.where(AwsAccount.customer_code == customer_code)
    if ids:
        q = q.where(CostByService.account_id.in_(ids))
    codes = scope_codes(db, pmo)
    if codes is not None:
        q = q.where(AwsAccount.customer_code.in_(codes))
    rows = db.execute(q.group_by(y, m, grp)).all()

    names = dict(db.execute(select(AwsAccount.account_id, AwsAccount.account_name)).all()) \
        if group_by == "account" else {}
    totals, per_group = {}, {}
    for yy, mm, g, c in rows:
        key = f"{int(yy)}-{int(mm):02d}"
        totals[key] = totals.get(key, 0.0) + float(c)
        per_group.setdefault(g, {})[key] = float(c)

    last_data_day = date.today() - timedelta(days=DATA_LAG_DAYS)
    cur_key = f"{last_data_day.year}-{last_data_day.month:02d}"
    partial = last_data_day.day < calendar.monthrange(last_data_day.year, last_data_day.month)[1]
    keys = sorted(totals)
    months = [{"month": k, "label": date(int(k[:4]), int(k[5:]), 1).strftime("%b %Y"),
               "cost": round(totals[k], 2), "partial": k == cur_key and partial} for k in keys]

    ranked = sorted(per_group.items(), key=lambda kv: -sum(kv[1].values()))
    top, rest = ranked[:12], ranked[12:]

    def label(g):
        return g if group_by == "service" else f"{names.get(g) or g} ({g})"

    groups = [{"key": g, "label": label(g), "total": round(sum(v.values()), 2),
               "months": {k: round(v.get(k, 0.0), 2) for k in keys}} for g, v in top]
    if rest:
        groups.append({"key": "_other", "label": "Other", "total": round(sum(sum(v.values()) for _, v in rest), 2),
                       "months": {k: round(sum(v.get(k, 0.0) for _, v in rest), 2) for k in keys}})
    return {"months": months, "groups": groups, "group_by": group_by, "total": round(sum(totals.values()), 2)}
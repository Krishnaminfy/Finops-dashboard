import os
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from models import AwsAccount, CostByService

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)
engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)

app = FastAPI(title="Minfy FinOps API")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"],
                   allow_methods=["GET"], allow_headers=["*"])


def get_db():
    with Session(engine) as session:
        yield session


def periods(days: int):
    """Current period = the last N full days (ending yesterday); previous = the N days before."""
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return start, end, prev_start, prev_end


def prev_is_complete(db: Session, prev_start: date) -> bool:
    """Only compare when we hold data for the whole previous period (retention is ~4 months)."""
    earliest = db.scalar(select(func.min(CostByService.usage_date)))
    return earliest is not None and earliest <= prev_start


def num(x):
    return None if x is None else round(float(x), 2)


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok"}


@app.get("/api/customers")
def customers(db: Session = Depends(get_db)):
    active = func.count().filter(AwsAccount.status == "active")
    rows = db.execute(
        select(AwsAccount.customer_code, func.count(), active, func.max(AwsAccount.last_sync))
        .group_by(AwsAccount.customer_code).order_by(AwsAccount.customer_code)
    ).all()
    return [{"code": c, "accounts": n, "active_accounts": a,
             "status": "active" if a else "pending",
             "last_sync": ls.isoformat() if ls else None} for c, n, a, ls in rows]


@app.get("/api/overview")
def overview(days: int = Query(30, ge=1, le=90), db: Session = Depends(get_db)):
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
    return [{"customer_code": c, "accounts": n, "total": num(t),
             "prev_total": num(p) if ok else None} for c, n, t, p in rows]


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
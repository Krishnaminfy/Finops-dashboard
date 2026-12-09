"""backend/common.py - helpers shared by main.py and insights.py."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobs import sync
from models import CostByService, Customer

DATA_LAG_DAYS = sync.LAG_DAYS  # Cost Explorer needs ~2 days to settle


def num(x):
    return None if x is None else round(float(x), 2)


def periods(days: int):
    """Current period = the last N days ending DATA_LAG_DAYS ago; previous = the N days before."""
    end = date.today() - timedelta(days=DATA_LAG_DAYS)
    start = end - timedelta(days=days - 1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return start, end, prev_start, prev_end


def prev_is_complete(db: Session, prev_start: date) -> bool:
    """Only compare when we hold data for the whole previous period (retention is ~4 months)."""
    earliest = db.scalar(select(func.min(CostByService.usage_date)))
    return earliest is not None and earliest <= prev_start


def scope_codes(db: Session, pmo: str | None):
    """PMO view filter (until real login exists).
    pmo=None   -> no filter (FinOps / Management see every client): returns None
    pmo='a@x.com,b@x.com' -> customer codes managed by those PMOs
    pmo='__none__' (or any unknown email) -> empty list: nothing is visible"""
    if pmo is None:
        return None
    emails = [e.strip().lower() for e in pmo.split(",") if e.strip()]
    return list(db.scalars(select(Customer.customer_code).where(Customer.manager_email.in_(emails))))
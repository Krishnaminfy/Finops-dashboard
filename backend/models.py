from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric,
    String, Text, func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------- people
class User(Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(200), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, server_default="account_manager")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("role IN ('account_manager','finops','management','admin')", name="ck_user_role"),
    )


class Customer(Base):
    __tablename__ = "customers"

    customer_code: Mapped[str] = mapped_column(String(50), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    manager_email: Mapped[str | None] = mapped_column(
        String(200), ForeignKey("users.email", ondelete="SET NULL"), index=True)
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("customer_code ~ '^[a-z0-9_-]+$'", name="ck_customer_code_format"),
    )


class AwsAccount(Base):
    __tablename__ = "aws_accounts"

    account_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    customer_code: Mapped[str] = mapped_column(
        String(50), ForeignKey("customers.customer_code", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    account_name: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="pending")
    last_sync = mapped_column(DateTime(timezone=True))
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    role_arn: Mapped[str | None] = mapped_column(String(300))
    sync_error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("account_id ~ '^[0-9]{12}$'", name="ck_account_id_12_digits"),
        CheckConstraint("status IN ('pending','active','failed')", name="ck_account_status"),
    )


# --------------------------------------------------------------------------- cost
class CostByService(Base):
    __tablename__ = "cost_by_service"

    account_id: Mapped[str] = mapped_column(
        String(12), ForeignKey("aws_accounts.account_id", ondelete="RESTRICT"), primary_key=True)
    usage_date: Mapped[date] = mapped_column(Date, primary_key=True)
    service: Mapped[str] = mapped_column(String(200), primary_key=True)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (Index("ix_cost_by_service_date", "usage_date"),)


class CostByUsageType(Base):
    __tablename__ = "cost_by_usage_type"

    account_id: Mapped[str] = mapped_column(
        String(12), ForeignKey("aws_accounts.account_id", ondelete="RESTRICT"), primary_key=True)
    usage_date: Mapped[date] = mapped_column(Date, primary_key=True)
    service: Mapped[str] = mapped_column(String(200), primary_key=True)
    usage_type: Mapped[str] = mapped_column(String(300), primary_key=True)
    usage_quantity: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    usage_unit: Mapped[str | None] = mapped_column(String(50))
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (Index("ix_cost_by_usage_type_date", "usage_date"),)


# --------------------------------------------------------------------------- scans (security, savings, inventory)
class ScanRun(Base):
    """One 'fresh check' of an account. Also the 'last checked' marker shown in the UI."""
    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(
        String(12), ForeignKey("aws_accounts.account_id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="running")
    started_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)  # failure reason, or a 'partial: ...' note

    __table_args__ = (
        CheckConstraint("status IN ('running','done','failed')", name="ck_scan_status"),
    )


class SecurityScore(Base):
    """Security score history: one row per completed scan (kept, so we can chart the trend)."""
    __tablename__ = "security_scores"

    scan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("scan_runs.id", ondelete="CASCADE"), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(12), ForeignKey("aws_accounts.account_id", ondelete="CASCADE"), nullable=False)
    scanned_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    score: Mapped[int | None] = mapped_column(Integer)  # 0-100; NULL = nothing could be evaluated
    checks_total: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    checks_passed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    critical: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # failing resources
    high: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    medium: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    low: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    checks = mapped_column(JSON)  # per-check results: [{check_id,title,severity,status,failed,total}]
    hub_enabled: Mapped[bool | None] = mapped_column(Boolean)  # NULL = could not determine
    hub_score: Mapped[int | None] = mapped_column(Integer)
    hub_critical: Mapped[int | None] = mapped_column(Integer)
    hub_high: Mapped[int | None] = mapped_column(Integer)
    hub_medium: Mapped[int | None] = mapped_column(Integer)
    hub_low: Mapped[int | None] = mapped_column(Integer)
    hub_note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_security_scores_account_scanned", "account_id", "scanned_at"),)


class Finding(Base):
    """Current open findings per account (replaced on every scan). category = security | savings."""
    __tablename__ = "findings"

    account_id: Mapped[str] = mapped_column(
        String(12), ForeignKey("aws_accounts.account_id", ondelete="CASCADE"), primary_key=True)
    finding_key: Mapped[str] = mapped_column(String(300), primary_key=True)  # CHECK|region|resource
    category: Mapped[str] = mapped_column(String(10), nullable=False)
    check_id: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(200), nullable=False)
    region: Mapped[str] = mapped_column(String(30), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    monthly_savings: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    first_seen = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_findings_category", "category"),)


class InventoryItem(Base):
    """Resource counts per account / region / type (current snapshot, replaced on every scan)."""
    __tablename__ = "inventory"

    account_id: Mapped[str] = mapped_column(
        String(12), ForeignKey("aws_accounts.account_id", ondelete="CASCADE"), primary_key=True)
    region: Mapped[str] = mapped_column(String(30), primary_key=True)  # 'global' for S3
    resource_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class Budget(Base):
    """Monthly budget per client (set in the portal; compared with actual cost)."""
    __tablename__ = "budgets"

    customer_code: Mapped[str] = mapped_column(
        String(50), ForeignKey("customers.customer_code", ondelete="CASCADE"), primary_key=True)
    monthly_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
# from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
# from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"

    customer_code: Mapped[str] = mapped_column(String(50), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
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

    __table_args__ = (
        CheckConstraint("account_id ~ '^[0-9]{12}$'", name="ck_account_id_12_digits"),
        CheckConstraint("status IN ('pending','active','failed')", name="ck_account_status"),
    )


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
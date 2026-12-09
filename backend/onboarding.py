"""
backend/onboarding.py (FastAPI router) - guided onboarding wizard

  POST /clients                  create client, generate ExternalId, return trust policy
  POST /clients/{code}/verify    check AssumeRole + Cost Explorer per account ID
  POST /clients/{code}/connect   re-verify, save passing accounts, start 3-month pull
  GET  /clients/{code}/status    per-account sync status (polled by the UI)

Needs in models.py (Customer already exists; add to AwsAccount only):
  + role_arn, sync_error

Env (optional):
  PLATFORM_AWS_ACCOUNT_ID  AWS account that runs this portal (default: caller's account)
  CUSTOMER_ROLE_NAME       role name customers create (default MinfyFinOpsReadOnly)
"""
import os
import re
import secrets
from datetime import date, timedelta
from typing import Literal

import boto3
from botocore.exceptions import ClientError
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from jobs import sync  # needs backend/jobs/__init__.py
from models import AwsAccount, Customer, User

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])

ROLE_NAME = os.getenv("CUSTOMER_ROLE_NAME", "MinfyFinOpsReadOnly")
CODE_RE = re.compile(r"^[a-z0-9_-]{2,50}$")  # matches ck_customer_code_format
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# AwsAccount.status only allows pending / active / failed (ck_account_status)

PERMISSIONS_POLICY = {
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CostExplorerReadOnly",
      "Effect": "Allow",
      "Action": [
        "ce:GetCostAndUsage",
        "ce:GetDimensionValues",
        "ce:GetTags",
        "ce:GetCostForecast"
      ],
      "Resource": "*"
    },
    {
      "Sid": "InventoryReadOnly",
      "Effect": "Allow",
      "Action": [
        "ec2:DescribeRegions",
        "ec2:DescribeInstances",
        "ec2:DescribeInstanceStatus",
        "ec2:DescribeInstanceTypes",
        "ec2:DescribeVolumes",
        "ec2:DescribeSnapshots",
        "ec2:DescribeImages",
        "ec2:DescribeAddresses",
        "ec2:DescribeNatGateways",
        "ec2:DescribeVpcs",
        "ec2:DescribeSubnets",
        "ec2:DescribeSecurityGroups",
        "ec2:DescribeTags",
        "elasticloadbalancing:DescribeLoadBalancers",
        "elasticloadbalancing:DescribeTargetGroups",
        "elasticloadbalancing:DescribeTargetHealth",
        "elasticloadbalancing:DescribeListeners",
        "elasticloadbalancing:DescribeTags",
        "rds:DescribeDBInstances",
        "rds:DescribeDBClusters",
        "rds:DescribeDBSnapshots",
        "s3:ListAllMyBuckets",
        "s3:GetBucketLocation",
        "lambda:ListFunctions",
        "tag:GetResources",
        "cloudwatch:GetMetricData",
        "cloudwatch:GetMetricStatistics",
        "cloudwatch:ListMetrics"
      ],
      "Resource": "*"
    },
    {
      "Sid": "CostOptimizationHubReadOnly",
      "Effect": "Allow",
      "Action": [
        "cost-optimization-hub:ListEnrollmentStatuses",
        "cost-optimization-hub:ListRecommendations",
        "cost-optimization-hub:GetRecommendation",
        "cost-optimization-hub:ListRecommendationSummaries",
        "cost-optimization-hub:GetPreferences"
      ],
      "Resource": "*"
    },
    {
      "Sid": "SecurityHubReadOnly",
      "Effect": "Allow",
      "Action": [
        "securityhub:DescribeHub",
        "securityhub:GetFindings",
        "securityhub:GetInsights",
        "securityhub:GetInsightResults",
        "securityhub:GetEnabledStandards",
        "securityhub:DescribeStandards",
        "securityhub:DescribeStandardsControls",
        "securityhub:ListSecurityControlDefinitions",
        "securityhub:BatchGetSecurityControls"
      ],
      "Resource": "*"
    }
  ]
}


def platform_account_id():
    env = os.getenv("PLATFORM_AWS_ACCOUNT_ID")
    if env:
        return env
    try:
        return boto3.client("sts").get_caller_identity()["Account"]
    except Exception:
        # HTTPException keeps CORS headers, so the UI shows this message instead of "Failed to fetch"
        raise HTTPException(500, "Platform AWS account unknown. Set PLATFORM_AWS_ACCOUNT_ID "
                                 "in backend/.env or configure AWS credentials.")


def trust_policy(external_id):
    return {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"AWS": f"arn:aws:iam::{platform_account_id()}:root"},
            "Action": "sts:AssumeRole",
            "Condition": {"StringEquals": {"sts:ExternalId": external_id}},
        }],
    }


class ClientIn(BaseModel):
    name: str
    pmo_name: str | None = None   # required for a NEW client
    pmo_email: str | None = None


class AccountsIn(BaseModel):
    account_ids: list[str]


def get_external_id(code):
    with Session(sync.engine) as s:
        cust = s.get(Customer, code)
        if not cust:
            raise HTTPException(404, "Client not found. Start onboarding again.")
        return cust.external_id


def role_arn(account_id):
    return f"arn:aws:iam::{account_id}:role/{ROLE_NAME}"


# ---------- step 1: client + ExternalId + policies ----------
@router.post("/clients")
def create_client(body: ClientIn):
    # "Acme Corp" -> "acme-corp" (DB only allows lowercase letters, digits, _ and -)
    name = re.sub(r"[\s.]+", "-", body.name.strip().lower())
    if not CODE_RE.match(name):
        raise HTTPException(400, "Client name: 2-50 chars using letters, numbers, spaces, - or _")
    pmo_name = (body.pmo_name or "").strip()
    pmo_email = (body.pmo_email or "").strip().lower()
    with Session(sync.engine) as s, s.begin():
        cust = s.get(Customer, name)
        if cust is None:
            if not (pmo_name and pmo_email):
                raise HTTPException(400, "PMO name and PMO email are required for a new client.")
            cust = Customer(customer_code=name,
                            external_id="minfy-" + secrets.token_urlsafe(24))
            s.add(cust)
        if pmo_email:  # new client, or re-assigning the PMO of an existing one
            if not pmo_name or not EMAIL_RE.match(pmo_email):
                raise HTTPException(400, "Enter a valid PMO name and email.")
            if s.get(User, pmo_email) is None:  # same email = same person, keep first name
                s.add(User(email=pmo_email, name=pmo_name, role="account_manager"))
                s.flush()
            cust.manager_email = pmo_email
        ext = cust.external_id
    return {
        "customer_code": name,
        "external_id": ext,
        "role_name": ROLE_NAME,
        "trust_policy": trust_policy(ext),
        "permissions_policy": PERMISSIONS_POLICY,
    }


# ---------- step 2: verify ----------
def check_account(account_id, external_id):
    def result(ok, error=None):
        return {"account_id": account_id, "ok": ok, "error": error}

    if not re.fullmatch(r"\d{12}", account_id):
        return result(False, "Account ID must be exactly 12 digits.")

    acct = {"account_id": account_id, "role_arn": role_arn(account_id),
            "external_id": external_id}
    try:
        creds = sync.assume(acct)
    except ClientError:
        return result(False, f"Could not assume the role. Check the role is named "
                             f"{ROLE_NAME}, exists in this account, and its trust "
                             f"policy contains this client's ExternalId.")
    except Exception as e:
        return result(False, f"Connection error: {str(e)[:200]}")

    try:
        d = date.today() - timedelta(days=3)
        sync.fetch_costs(creds, d, d)  # tiny probe call (about $0.01)
    except ClientError:
        return result(False, "Role works, but Cost Explorer access failed. Attach the "
                             "permissions policy and make sure Cost Explorer is enabled "
                             "in this account.")
    except Exception as e:
        return result(False, f"Cost Explorer error: {str(e)[:200]}")
    return result(True)


def clean_ids(ids):
    seen, out = set(), []
    for i in ids:
        i = i.strip()
        if i and i not in seen:
            seen.add(i)
            out.append(i)
    return out


@router.post("/clients/{code}/verify")
def verify(code: str, body: AccountsIn):
    ext = get_external_id(code)
    return {"results": [check_account(a, ext) for a in clean_ids(body.account_ids)]}


# ---------- step 3: save + first data pull ----------
def run_sync(acct, mode):
    """Background job. Same code path as the cron job."""
    if mode == "onboarding":
        sync.set_account(acct["account_id"], status="pending", sync_error=None)
    try:
        today = date.today()
        start, end = (sync.onboarding_window(today) if mode == "onboarding"
                      else sync.daily_window(today))
        sync.sync_account(acct, start, end)  # sets status=active + last_sync
    except Exception as e:
        # a failed refresh of an already-working account must not hide its data
        values = {"sync_error": str(e)[:500]}
        if mode == "onboarding":
            values["status"] = "failed"
        sync.set_account(acct["account_id"], **values)


@router.post("/clients/{code}/connect", status_code=202)
def connect(code: str, body: AccountsIn, bg: BackgroundTasks):
    ext = get_external_id(code)
    results = []
    for account_id in clean_ids(body.account_ids):
        r = check_account(account_id, ext)  # never trust the UI: re-verify
        if r["ok"]:
            with Session(sync.engine) as s, s.begin():
                acc = s.scalar(select(AwsAccount).where(AwsAccount.account_id == account_id))
                if acc is not None and acc.customer_code not in (None, code):
                    r = {"account_id": account_id, "ok": False,
                         "error": f"Already connected to client {acc.customer_code}."}
                else:
                    if acc is None:
                        acc = AwsAccount(account_id=account_id,
                                         account_name=f"{code} {account_id[-4:]}")
                        s.add(acc)
                    acc.customer_code = code
                    acc.role_arn = role_arn(account_id)
                    acc.status = "pending"
                    acc.sync_error = None
            if r["ok"]:
                bg.add_task(run_sync, {"account_id": account_id,
                                       "role_arn": role_arn(account_id),
                                       "external_id": ext}, "onboarding")
        results.append(r)
    return {"results": results}


# ---------- step 4: progress ----------
@router.get("/clients/{code}/status")
def status(code: str):
    with Session(sync.engine) as s:
        rows = s.execute(
            select(AwsAccount.account_id, AwsAccount.status, AwsAccount.sync_error)
            .where(AwsAccount.customer_code == code).order_by(AwsAccount.account_id)).all()
    return {"accounts": [{"account_id": a, "sync_status": st, "sync_error": err}
                         for a, st, err in rows]}


# ---------- manual refresh (daily = last 7 days, onboarding = full re-pull) ----------
@router.post("/sync/{account_id}", status_code=202)
def manual_sync(account_id: str, bg: BackgroundTasks,
                mode: Literal["onboarding", "daily"] = "daily"):
    accounts = sync.load_accounts(account_id)  # 'cleanup' is never exposed to the UI
    if not accounts:
        raise HTTPException(404, "Account not found or has no role configured")
    bg.add_task(run_sync, accounts[0], mode)
    return {"account_id": account_id, "mode": mode, "status": "pending"}
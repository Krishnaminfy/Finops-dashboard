"""
backend/jobs/provision_roles.py - create the read-only role in many client AWS accounts at once.

You sign in with AWS SSO (one profile per account, e.g. minfy-L1-111122223333). For every account
in the config this script:
  1. checks the profile really points at that account (safety: never writes to the wrong account)
  2. creates or updates the permissions policy   (PERMISSIONS_POLICY from onboarding.py)
  3. creates or updates the role + trust policy  (your platform account + that client's ExternalId)
  4. attaches the policy to the role
Run it again any time: it updates what changed and skips what did not.

The client's ExternalId comes from the portal database, so create each client first
(Onboarding -> new client -> step 1). Then run this script, then use the portal's
"Check connection" and "Fetch data" for the accounts.

Config file: backend/provision_config.json   (copy provision_config.example.json)
  {
    "profile_prefix": "minfy-L1-",
    "clients": { "acme": ["111122223333", "444455556666"], "globex": ["777788889999"] }
  }
  Profile for an account = profile_prefix + account id (minfy-L1-111122223333).
  Optional: "profiles": {"111122223333": "some-other-profile"}   override one account
  Optional: "policy_name": "MinfyFinOpsReadPolicy"

Usage (from backend/):
  aws sso login --sso-session <name>          # one login covers every profile that shares the session
  python jobs/provision_roles.py --dry-run    # shows what would happen, changes nothing
  python jobs/provision_roles.py              # do it
  python jobs/provision_roles.py --only acme  # one client
  python jobs/provision_roles.py --accounts 111122223333,444455556666

Needs PLATFORM_AWS_ACCOUNT_ID in backend/.env (the AWS account that runs the portal).
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import boto3
from botocore.exceptions import (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound,
                                 SSOTokenLoadError, TokenRetrievalError, UnauthorizedSSOTokenError)
from sqlalchemy.orm import Session

import onboarding
from jobs import sync
from models import Customer

DEFAULT_CONFIG = BACKEND_DIR / "provision_config.json"
DEFAULT_POLICY_NAME = "MinfyFinOpsReadPolicy"
SSO_ERRORS = (SSOTokenLoadError, UnauthorizedSSOTokenError, TokenRetrievalError, NoCredentialsError)


# ------------------------------------------------------------------ config
def load_config(path):
    cfg = json.loads(Path(path).read_text())
    if not isinstance(cfg.get("clients"), dict) or not cfg["clients"]:
        raise ValueError('config needs a non-empty "clients" object: {"client-code": ["account-id", ...]}')
    cfg.setdefault("profile_prefix", "")
    cfg.setdefault("profiles", {})
    cfg.setdefault("policy_name", DEFAULT_POLICY_NAME)
    for client, ids in cfg["clients"].items():
        for a in ids:
            if not re.fullmatch(r"\d{12}", str(a)):
                raise ValueError(f"client {client}: '{a}' is not a 12-digit account id")
    return cfg


def targets(cfg, only=None, accounts=None):
    """[(client, account_id, profile)] after applying --only / --accounts."""
    wanted = {a.strip() for a in accounts.split(",")} if accounts else None
    out, seen = [], set()
    for client, ids in cfg["clients"].items():
        if only and client != only:
            continue
        for a in ids:
            if (wanted and a not in wanted) or a in seen:
                continue
            seen.add(a)
            out.append((client, a, cfg["profiles"].get(a) or f"{cfg['profile_prefix']}{a}"))
    return out


def external_id_for(client):
    with Session(sync.engine) as s:
        cust = s.get(Customer, client)
        return cust.external_id if cust else None


# ------------------------------------------------------------------ IAM steps (idempotent)
def _missing(e):
    return isinstance(e, ClientError) and e.response["Error"]["Code"] == "NoSuchEntity"


def ensure_policy(iam, account_id, name, document, dry):
    arn = f"arn:aws:iam::{account_id}:policy/{name}"
    try:
        pol = iam.get_policy(PolicyArn=arn)["Policy"]
    except ClientError as e:
        if not _missing(e):
            raise
        if not dry:
            iam.create_policy(PolicyName=name, PolicyDocument=json.dumps(document),
                              Description="Read-only access for the Minfy FinOps portal")
        return arn, "created"
    current = iam.get_policy_version(PolicyArn=arn, VersionId=pol["DefaultVersionId"])["PolicyVersion"]["Document"]
    if current == document:
        return arn, "unchanged"
    if not dry:
        versions = iam.list_policy_versions(PolicyArn=arn)["Versions"]
        if len(versions) >= 5:  # IAM keeps at most 5 versions: drop the oldest non-default one
            old = sorted((v for v in versions if not v["IsDefaultVersion"]), key=lambda v: v["CreateDate"])[0]
            iam.delete_policy_version(PolicyArn=arn, VersionId=old["VersionId"])
        iam.create_policy_version(PolicyArn=arn, PolicyDocument=json.dumps(document), SetAsDefault=True)
    return arn, "updated"


def ensure_role(iam, role_name, trust, client, dry):
    try:
        role = iam.get_role(RoleName=role_name)["Role"]
    except ClientError as e:
        if not _missing(e):
            raise
        if not dry:
            iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust),
                            Description="Read-only role used by the Minfy FinOps portal", MaxSessionDuration=3600,
                            Tags=[{"Key": "managed-by", "Value": "minfy-finops-portal"},
                                  {"Key": "client", "Value": client}])
        return "created"
    if role["AssumeRolePolicyDocument"] == trust:
        return "unchanged"
    if not dry:
        iam.update_assume_role_policy(RoleName=role_name, PolicyDocument=json.dumps(trust))
    return "updated"


def ensure_attached(iam, role_name, policy_arn, dry, role_exists):
    if role_exists:
        attached = {p["PolicyArn"] for p in iam.list_attached_role_policies(RoleName=role_name)["AttachedPolicies"]}
        if policy_arn in attached:
            return "unchanged"
    if not dry:
        iam.attach_role_policy(RoleName=role_name, PolicyArn=policy_arn)
    return "attached"


# ------------------------------------------------------------------ one account
def session_for(profile):
    return boto3.Session(profile_name=profile)


def provision_account(client, account_id, profile, ext, cfg, dry, make_session=session_for):
    r = {"client": client, "account_id": account_id, "profile": profile, "ok": False, "message": ""}
    try:
        iam_session = make_session(profile)
        actual = iam_session.client("sts").get_caller_identity()["Account"]
        if actual != account_id:
            r["message"] = f"profile {profile} is signed in to account {actual}, not {account_id}. Nothing was changed."
            return r
        iam = iam_session.client("iam")
        document = onboarding.PERMISSIONS_POLICY
        trust = onboarding.trust_policy(ext)
        policy_arn, p = ensure_policy(iam, account_id, cfg["policy_name"], document, dry)
        role_name = onboarding.ROLE_NAME
        ro = ensure_role(iam, role_name, trust, client, dry)
        a = ensure_attached(iam, role_name, policy_arn, dry, role_exists=ro != "created")
        r.update(ok=True, policy=p, role=ro, attached=a,
                 message=f"policy {p}, role {ro}, attachment {a}" + (" (dry run, nothing changed)" if dry else ""))
    except ProfileNotFound:
        r["message"] = f"profile {profile} not found in ~/.aws/config"
    except SSO_ERRORS:
        r["message"] = f"not signed in. Run: aws sso login --profile {profile}"
    except ClientError as e:
        code = e.response["Error"]["Code"]
        hint = " (the SSO role needs IAM permissions such as AdministratorAccess)" if "AccessDenied" in code else ""
        r["message"] = f"{code}: {e.response['Error'].get('Message', '')[:120]}{hint}"
    except BotoCoreError as e:
        r["message"] = f"{type(e).__name__}: {str(e)[:150]}"
    return r


# ------------------------------------------------------------------ main
def main(argv=None):
    p = argparse.ArgumentParser(description="Create the FinOps read-only role in many client accounts.")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    p.add_argument("--only", help="only this client code")
    p.add_argument("--accounts", help="only these account ids (comma separated)")
    args = p.parse_args(argv)

    if not os.getenv("PLATFORM_AWS_ACCOUNT_ID"):
        sys.exit("PLATFORM_AWS_ACCOUNT_ID is missing in backend/.env. It is the AWS account that runs the "
                 "portal, and the roles will trust it. (It is not read from your SSO login on purpose.)")
    cfg = load_config(args.config)
    todo = targets(cfg, args.only, args.accounts)
    if not todo:
        sys.exit("No accounts matched the config / filters.")

    results, ext_cache = [], {}
    for client, account_id, profile in todo:
        if client not in ext_cache:
            ext_cache[client] = external_id_for(client)
        ext = ext_cache[client]
        if not ext:
            res = {"client": client, "account_id": account_id, "profile": profile, "ok": False,
                   "message": f"client '{client}' is not in the portal yet. Create it first "
                              f"(Onboarding -> new client)."}
            results.append(res)
            print(f"FAIL {client:<14} {account_id}  {res['message']}")
            continue
        res = provision_account(client, account_id, profile, ext, cfg, args.dry_run)
        results.append(res)
        print(f"{'OK  ' if res['ok'] else 'FAIL'} {client:<14} {account_id}  {res['message']}")

    failed = [r for r in results if not r["ok"]]
    print(f"\n{len(results) - len(failed)} of {len(results)} accounts {'checked' if args.dry_run else 'done'}.")
    if failed:
        print("Failed:")
        for r in failed:
            print(f"  {r['client']} {r['account_id']}: {r['message']}")
    elif not args.dry_run:
        print("Next: in the portal open Onboarding -> add accounts to an existing client, paste the account IDs, "
              "then Check connection and Fetch data.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

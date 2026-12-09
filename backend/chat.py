"""FinOps chatbot: Bedrock text-to-SQL agent (read-only). Drop-in FastAPI router.

Flow: question -> Bedrock (tool: run_sql) -> validated read-only SQL -> rows -> Bedrock ... (max 5 calls) -> answer.
Safety layers: (1) DB role finops_ro with SELECT-only column grants, (2) validator: single SELECT/WITH only,
(3) every query runs in a READ ONLY session with a statement timeout and a row cap.
"""
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

log = logging.getLogger("chat")
router = APIRouter()

MAX_ROUNDS = 5          # max Bedrock calls per question
UI_ROWS = 100           # max rows returned to the UI
MODEL_ROWS = 40         # max rows shown to the model
HISTORY_MSGS = 6        # previous chat messages sent for context
SCHEMA_DOC = (Path(__file__).resolve().parent / "schema_context.md").read_text(encoding="utf-8")

ROLE_PROMPT = """You are the FinOps assistant for a cloud consulting team. Senior management asks you about AWS spend, savings, waste and security for client accounts.
You have one tool, run_sql, that runs a read-only PostgreSQL query and returns rows.
How to work:
1. Write ONE precise query that answers the question (use joins as needed). If it errors or returns nothing useful, fix it and retry. You have very few steps, so be efficient.
2. Answer ONLY from query results. Never invent numbers, clients, accounts or resources. If data is missing or empty, say so plainly.
3. Final answer: first sentence = the direct answer with exact figures. Then at most 6 short bullets (drivers, top items, caveats). Money as $1,234.56. Say which period you used, and mention if a month is partial. End with one short recommendation only when the question is about waste, savings or security.
4. No markdown tables, no headings, no SQL in the final answer (the UI shows the data table separately).
5. If the question is unrelated to this data, say you can only answer questions about spend, savings, waste, inventory and security from the FinOps data."""

TOOL_CONFIG = {"tools": [{"toolSpec": {
    "name": "run_sql",
    "description": "Run ONE read-only PostgreSQL SELECT (or WITH ... SELECT) query against the FinOps database and get the rows back as JSON.",
    "inputSchema": {"json": {"type": "object",
                             "properties": {"sql": {"type": "string", "description": "A single SELECT or WITH query. No semicolons or comments. No SELECT *."}},
                             "required": ["sql"]}}}}]}


# ------------------------------------------------------------------ lazy clients (env is loaded after imports in main.py)
@lru_cache(maxsize=1)
def _engine():
    url = os.environ.get("CHATBOT_DATABASE_URL")
    if not url:
        raise RuntimeError("CHATBOT_DATABASE_URL is not set in backend/.env (use the finops_ro read-only user).")
    return create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=2, future=True,
                         connect_args={"options": "-c default_transaction_read_only=on -c statement_timeout=10000"})


@lru_cache(maxsize=1)
def _bedrock():
    return boto3.client("bedrock-runtime", region_name=os.getenv("BEDROCK_REGION", "us-east-1"))


def _model_id():
    return os.getenv("BEDROCK_MODEL_ID", "amazon.nova-micro-v1:0")


# ------------------------------------------------------------------ SQL guard
_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|call|do|execute|prepare|set|reset|"
                        r"lock|vacuum|analyze|refresh|comment|listen|notify|into|merge|explain|show|begin|commit|rollback|"
                        r"savepoint|declare|fetch|cluster|reindex|import)\b", re.I)
_BLOCKED = re.compile(r"\b(pg_\w*|information_schema|dblink\w*|lo_\w+|set_config|current_setting|nextval|setval|txid_\w+)\b", re.I)
_STAR = re.compile(r"\bselect\s+(distinct\s+)?\*|,\s*\*|\b\w+\.\*", re.I)


def _validate(sql):
    """Return (clean_sql, error). Only a single SELECT / WITH statement passes."""
    s = (sql or "").strip()
    if s.endswith(";"):
        s = s[:-1].rstrip()
    if not s:
        return None, "Empty query."
    if len(s) > 4000:
        return None, "Query too long; simplify it."
    bare = re.sub(r"'(?:[^']|'')*'", "''", s)      # ignore string literals when checking keywords
    bare = re.sub(r'"[^"]*"', '""', bare)
    if ";" in bare:
        return None, "Only one statement is allowed."
    if "--" in bare or "/*" in bare or "$" in bare:
        return None, "Comments and $-quoting are not allowed."
    if not re.match(r"\s*(select|with)\b", bare, re.I):
        return None, "Only SELECT queries are allowed."
    if _STAR.search(bare):
        return None, "Do not use SELECT * or table.*; list the columns you need."
    m = _FORBIDDEN.search(bare) or _BLOCKED.search(bare)
    if m:
        return None, f"'{m.group(0)}' is not allowed in queries."
    return s, None


def _jsonable(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else round(float(v), 2)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _run_sql(sql):
    """Validate and run. Returns {'columns','rows','truncated'} or {'error'}."""
    clean, err = _validate(sql)
    if err:
        return {"error": err}
    wrapped = f"SELECT * FROM ({clean}) AS q LIMIT {UI_ROWS + 1}"
    wrapped = re.sub(r"(?<!:):(?!:)", r"\\:", wrapped)   # a bare ':' must not be read as a bind parameter
    try:
        with _engine().connect() as conn:
            res = conn.execute(text(wrapped))
            cols, rows = list(res.keys()), res.fetchall()
            conn.rollback()
    except SQLAlchemyError as e:
        msg = str(getattr(e, "orig", e)).strip().splitlines()
        return {"error": (msg[0] if msg else "Query failed")[:300]}
    truncated = len(rows) > UI_ROWS
    rows = [[_jsonable(v) for v in r] for r in rows[:UI_ROWS]]
    return {"columns": cols, "rows": rows, "truncated": truncated}


# ------------------------------------------------------------------ live context (dates, clients, enums)
_ctx = {"t": 0.0, "txt": ""}


def _q(conn, sql):
    return conn.execute(text(sql)).fetchall()


def _live_context():
    if _ctx["txt"] and time.time() - _ctx["t"] < 300:
        return _ctx["txt"]
    parts = []
    try:
        with _engine().connect() as conn:
            lo, hi = _q(conn, "SELECT MIN(usage_date), MAX(usage_date) FROM cost_by_service")[0]
            parts.append(f"Cost data covers {lo} to {hi}. " + (f"The first month ({lo}) is incomplete. " if lo and lo.day != 1 else ""))
            clients = _q(conn, "SELECT cu.customer_code, COALESCE(u.name,'-'), COUNT(a.account_id) FROM customers cu "
                               "LEFT JOIN users u ON u.email = cu.manager_email LEFT JOIN aws_accounts a ON a.customer_code = cu.customer_code "
                               "GROUP BY cu.customer_code, u.name ORDER BY cu.customer_code LIMIT 100")
            parts.append("CLIENTS (customer_code | PMO name | accounts):\n" + "\n".join(f"{c} | {p} | {n}" for c, p, n in clients))
            svc = [r[0] for r in _q(conn, "SELECT service FROM cost_by_service GROUP BY service ORDER BY SUM(cost) DESC LIMIT 30")]
            parts.append("TOP SERVICES (exact names in cost_by_service.service): " + "; ".join(svc))
            cats = [r[0] for r in _q(conn, "SELECT DISTINCT category FROM findings ORDER BY 1")]
            sev = [r[0] for r in _q(conn, "SELECT DISTINCT severity FROM findings ORDER BY 1")]
            rt = [r[0] for r in _q(conn, "SELECT DISTINCT resource_type FROM findings ORDER BY 1 LIMIT 40")]
            inv = [r[0] for r in _q(conn, "SELECT DISTINCT resource_type FROM inventory ORDER BY 1 LIMIT 40")]
            parts.append(f"findings.category values: {cats}\nfindings.severity values: {sev}\nfindings.resource_type values: {rt}\ninventory.resource_type values: {inv}")
    except SQLAlchemyError as e:
        log.warning("live context failed: %s", e)
        return ""
    _ctx.update(t=time.time(), txt="\n".join(parts))
    return _ctx["txt"]


def _system_prompt():
    today = date.today()
    cur = today.replace(day=1)
    last = (cur - timedelta(days=1)).replace(day=1)
    prev = (last - timedelta(days=1)).replace(day=1)
    doc = (SCHEMA_DOC.replace("{{CUR_START}}", cur.isoformat())
           .replace("{{LAST_START}}", last.isoformat()).replace("{{PREV_START}}", prev.isoformat()))
    facts = (f"## DATA FACTS\nToday is {today}. Current month starts {cur} (month-to-date, partial). "
             f"'Last month' = {last} to {cur} (exclusive). 'Month before last' / 'last to last month' = {prev} to {last} (exclusive).\n"
             + _live_context())
    return f"{ROLE_PROMPT}\n\n{doc}\n\n{facts}"


# ------------------------------------------------------------------ API
class Msg(BaseModel):
    role: str
    text: str


class ChatReq(BaseModel):
    message: str
    history: list[Msg] = []


def _compact(r):
    """Result as shown to the model: arrays not dicts, capped rows."""
    if "error" in r:
        return {"error": r["error"]}
    return {"columns": r["columns"], "rows": r["rows"][:MODEL_ROWS], "row_count": len(r["rows"]),
            "note": "more rows exist; aggregate or filter for exact totals" if r["truncated"] or len(r["rows"]) > MODEL_ROWS else ""}


@router.post("/api/chat")
def chat(req: ChatReq):
    question = req.message.strip()
    if not question:
        raise HTTPException(400, "Empty message")
    if len(question) > 1000:
        raise HTTPException(400, "Message too long (max 1000 characters)")
    try:
        system = _system_prompt()
    except RuntimeError as e:
        raise HTTPException(503, str(e))

    msgs, last = [], None
    for m in req.history[-HISTORY_MSGS:] + [Msg(role="user", text=question)]:
        if m.role not in ("user", "assistant") or not m.text.strip():
            continue
        if not msgs and m.role != "user":
            continue
        if m.role == last:
            msgs.pop()
        msgs.append({"role": m.role, "content": [{"text": m.text[:3000]}]})
        last = m.role

    queries, tok_in, tok_out, answer, t0 = [], 0, 0, "", time.time()
    for rnd in range(1, MAX_ROUNDS + 1):
        final = rnd == MAX_ROUNDS
        sys_text = system + ("\n\nFINAL STEP: tools are no longer available. Answer now using the results so far." if final else "")
        try:
            resp = _bedrock().converse(modelId=_model_id(), system=[{"text": sys_text}], messages=msgs, toolConfig=TOOL_CONFIG,
                                       inferenceConfig={"maxTokens": 1200, "temperature": 0})
        except (ClientError, BotoCoreError) as e:
            log.exception("Bedrock call failed")
            raise HTTPException(502, f"Bedrock error: {str(e)[:250]}")
        u = resp.get("usage", {})
        tok_in += u.get("inputTokens", 0)
        tok_out += u.get("outputTokens", 0)
        msg = resp["output"]["message"]
        if resp.get("stopReason") == "tool_use" and not final:
            msgs.append(msg)
            results = []
            for block in msg["content"]:
                if "toolUse" not in block:
                    continue
                tu = block["toolUse"]
                sql = (tu.get("input") or {}).get("sql", "")
                r = _run_sql(sql)
                queries.append({"sql": sql, "ok": "error" not in r, "rows": len(r.get("rows", [])), "error": r.get("error"), "_r": r})
                results.append({"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"text": json.dumps(_compact(r), default=str)}]}})
            msgs.append({"role": "user", "content": results})
            continue
        answer = "".join(b.get("text", "") for b in msg["content"])
        break

    answer = re.sub(r"<thinking>.*?</thinking>", "", answer, flags=re.S).strip()
    good = [q for q in queries if q["ok"] and q["rows"]]
    table = None
    if good:
        r = good[-1]["_r"]
        table = {"columns": r["columns"], "rows": r["rows"], "truncated": r["truncated"]}
    if not answer:
        answer = ("I ran out of steps before finishing. Here is the latest data I retrieved." if table
                  else "I couldn't answer that from the available data. Try rephrasing with a client, account or month.")
    log.info("chat q=%r rounds=%d queries=%d tokens=%d/%d %.1fs", question[:120], rnd, len(queries), tok_in, tok_out, time.time() - t0)
    for q in queries:
        q.pop("_r", None)
    return {"answer": answer, "table": table, "queries": queries, "rounds": rnd, "tokens": {"in": tok_in, "out": tok_out}}

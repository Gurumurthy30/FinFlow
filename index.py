"""
FinFlow v2 - adds login/auth, deeper analysis, and category customization
on top of the v1 base. See CODE_GUIDE.md for the full walkthrough.

Local dev:   uvicorn index:app --reload --env-file .env
Vercel:      auto-detected, same as v1 - no extra config needed.
"""

import os
import re
import tempfile
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, File, HTTPException, Response, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr

import auth
import db
from categorize import categorize
from parser import extract_account_info, parse_statement

ON_VERCEL = bool(os.environ.get("VERCEL"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ===================== auth =====================

class RegisterIn(BaseModel):
    name: str
    email: EmailStr
    password: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str

@app.get("/")
def root():
    return RedirectResponse("/index.html")

@app.post("/api/auth/register", status_code=201)
def register(data: RegisterIn, response: Response):
    if len(data.password) < 6:
        raise HTTPException(400, "Password must be at least 6 characters")

    if db.get_user_by_email(data.email):
        raise HTTPException(400, "An account with this email already exists")

    user_id = db.create_user(data.name.strip(), data.email.lower(), auth.hash_password(data.password))
    _set_session_cookie(response, user_id)
    return {"id": user_id, "name": data.name, "email": data.email}


@app.post("/api/auth/login")
def login(data: LoginIn, response: Response):
    user = db.get_user_by_email(data.email.lower())
    if not user or not auth.verify_password(data.password, user["password_hash"]):
        raise HTTPException(401, "Invalid email or password")

    _set_session_cookie(response, user["id"])
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE_NAME)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user_id: int = Depends(auth.get_current_user_id)):
    user = db.get_user_by_id(user_id)
    if not user:
        raise HTTPException(401, "User not found")
    return user


def _set_session_cookie(response: Response, user_id: int):
    token = auth.create_token(user_id)
    response.set_cookie(
        key=auth.COOKIE_NAME,
        value=token,
        httponly=True,
        secure=ON_VERCEL,  # browsers require secure cookies over HTTPS only; localhost is plain http
        samesite="lax",
        max_age=auth.TOKEN_EXPIRY_DAYS * 24 * 60 * 60,
    )


# ===================== accounts (require login) =====================

@app.get("/api/accounts")
def get_accounts(user_id: int = Depends(auth.get_current_user_id)):
    return db.list_accounts(user_id)


@app.delete("/api/accounts/{account_id}")
def remove_account(account_id: int, user_id: int = Depends(auth.get_current_user_id)):
    db.delete_account(account_id, user_id)
    return {"ok": True}


# ===================== statement upload =====================
# No "create an account" step at all - uploading a statement IS how an
# account comes to exist. The account's identity (bank + masked number)
# comes from the statement itself, matched against the user's existing
# accounts, rather than from anything typed in by hand.

@app.post("/api/statements/upload")
def upload_statement(file: UploadFile = File(...), user_id: int = Depends(auth.get_current_user_id)):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "only PDF files are supported")

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(file.file.read())
        tmp_path = tmp.name

    try:
        raw_transactions = parse_statement(tmp_path)
        detected = extract_account_info(tmp_path)
    except Exception as e:
        raise HTTPException(422, f"could not parse this PDF: {e}")
    finally:
        os.remove(tmp_path)

    account_id, created = db.find_or_create_account(
        user_id, detected.get("bank_name"), detected.get("account_number_masked")
    )

    custom_rules = db.list_category_rules(user_id)
    for t in raw_transactions:
        t["category"] = categorize(t["description"], t["type"], custom_rules)

    result = db.insert_transactions(account_id, raw_transactions)
    return {
        "account_id": account_id,
        "new_account": created,
        "detected_bank_name": detected.get("bank_name"),
        "detected_account_number": detected.get("account_number_masked"),
        "parsed": len(raw_transactions),
        "inserted": result["inserted"],
        "skipped_duplicates": result["skipped"],
    }


# ===================== transactions =====================

class CategoryUpdate(BaseModel):
    category: str


@app.get("/api/transactions")
def get_transactions(
    account_ids: str = "",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
    user_id: int = Depends(auth.get_current_user_id),
):
    ids = _parse_ids(account_ids)
    rows, total = db.get_transactions_page(user_id, ids, date_from, date_to, page, page_size)
    return {
        "transactions": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, -(-total // page_size)),  # ceiling division
    }


@app.patch("/api/transactions/{transaction_id}")
def update_transaction(
    transaction_id: int, data: CategoryUpdate, user_id: int = Depends(auth.get_current_user_id)
):
    db.update_transaction_category(transaction_id, user_id, data.category)
    return {"ok": True}


@app.delete("/api/transactions/{transaction_id}")
def remove_transaction(transaction_id: int, user_id: int = Depends(auth.get_current_user_id)):
    db.delete_transaction(transaction_id, user_id)
    return {"ok": True}


# ===================== summary / analysis =====================

@app.get("/api/summary")
def get_summary(
    account_ids: str = "",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: int = Depends(auth.get_current_user_id),
):
    ids = _parse_ids(account_ids)
    transactions = db.get_transactions(user_id, ids, date_from, date_to)

    combined = _summarize(transactions)

    accounts_by_id = {a["id"]: a for a in db.list_accounts(user_id)}
    grouped = defaultdict(list)
    for t in transactions:
        grouped[t["account_id"]].append(t)

    per_account = [
        {
            "account_id": acc_id,
            "nickname": accounts_by_id.get(acc_id, {}).get("nickname", "Unknown"),
            **_summarize(acc_txns),
        }
        for acc_id, acc_txns in grouped.items()
    ]

    return {"combined": combined, "per_account": per_account}


@app.get("/api/analysis/balance-over-time")
def balance_over_time(account_ids: str = "", user_id: int = Depends(auth.get_current_user_id)):
    ids = _owned_ids(user_id, account_ids)
    rows = db.get_balance_over_time(ids)
    return [
        {
            "date": r["date"].isoformat(),
            "balance": float(r["balance"]),
            "account_id": r["account_id"],
            "account_nickname": r["account_nickname"],
        }
        for r in rows
    ]


@app.get("/api/analysis/top-merchants")
def top_merchants(account_ids: str = "", user_id: int = Depends(auth.get_current_user_id)):
    ids = _owned_ids(user_id, account_ids)
    rows = db.get_top_merchants(ids)
    return [
        {
            "merchant": _clean_merchant(r["description"]),
            "total": float(r["total"]),
            "txn_count": r["txn_count"],
        }
        for r in rows
    ]


@app.get("/api/analysis/largest-transactions")
def largest_transactions(account_ids: str = "", user_id: int = Depends(auth.get_current_user_id)):
    ids = _owned_ids(user_id, account_ids)
    rows = db.get_largest_transactions(ids)
    return rows


@app.get("/api/analysis/day-of-week")
def day_of_week_pattern(account_ids: str = "", user_id: int = Depends(auth.get_current_user_id)):
    ids = _owned_ids(user_id, account_ids)
    rows = db.get_day_of_week_pattern(ids)
    day_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    return [
        {"day": day_names[r["day_of_week"]], "total": float(r["total"]), "txn_count": r["txn_count"]}
        for r in rows
    ]


def _clean_merchant(description):
    """
    'UPI/654482159691/DR/ Super Money/ICI /Paid via' -> 'Super Money'
    Bank descriptions are noisy - this pulls out the part that's actually
    a merchant/person name by stripping the UPI reference numbers and
    bank-code segments, plus the common trailing free-text fragments
    banks append (seen across the real test data: "Paid via", "Payment
    f...", "Sent usin...", "auto", plain "UPI").
    """
    text = re.sub(r"UPI/\d+/(DR|CR)/", "", description)
    text = re.sub(r"/[A-Z]{3}\b.*$", "", text)  # drop from the bank code onward, whatever follows it
    text = re.sub(r"\s+", " ", text).strip()
    return text or description


# ===================== category customization =====================

class CategoryRuleIn(BaseModel):
    keyword: str
    category: str


@app.get("/api/category-rules")
def get_category_rules(user_id: int = Depends(auth.get_current_user_id)):
    return db.list_category_rules(user_id)


@app.post("/api/category-rules", status_code=201)
def add_category_rule(rule: CategoryRuleIn, user_id: int = Depends(auth.get_current_user_id)):
    keyword = rule.keyword.strip()
    category = rule.category.strip()
    if not keyword or not category:
        raise HTTPException(400, "keyword and category are both required")

    rule_id = db.create_category_rule(user_id, keyword, category)
    db.recategorize_existing(user_id, keyword, category)
    return {"id": rule_id, "keyword": keyword, "category": category}


@app.delete("/api/category-rules/{rule_id}")
def remove_category_rule(rule_id: int, user_id: int = Depends(auth.get_current_user_id)):
    db.delete_category_rule(rule_id, user_id)
    return {"ok": True}


# ===================== helpers =====================

def _summarize(transactions):
    income = sum(float(t["amount"]) for t in transactions if t["type"] == "INCOME")
    expense = sum(float(t["amount"]) for t in transactions if t["type"] == "EXPENSE")

    by_category = defaultdict(float)
    for t in transactions:
        if t["type"] == "EXPENSE":
            by_category[t["category"]] += float(t["amount"])

    by_month = defaultdict(lambda: {"income": 0.0, "expense": 0.0})
    for t in transactions:
        month_key = t["date"].isoformat()[:7]
        by_month[month_key][t["type"].lower()] += float(t["amount"])

    days_span = _days_span(transactions)

    return {
        "income": round(income, 2),
        "expense": round(expense, 2),
        "balance": round(income - expense, 2),
        "transaction_count": len(transactions),
        "avg_daily_spend": round(expense / days_span, 2) if days_span else 0,
        "by_category": [
            {"category": cat, "amount": round(amt, 2)}
            for cat, amt in sorted(by_category.items(), key=lambda x: -x[1])
        ],
        "by_month": [
            {"month": month, "income": round(v["income"], 2), "expense": round(v["expense"], 2)}
            for month, v in sorted(by_month.items())
        ],
    }


def _days_span(transactions):
    if not transactions:
        return 0
    dates = [t["date"] for t in transactions]
    return max((max(dates) - min(dates)).days, 1)


def _parse_ids(raw):
    if not raw:
        return []
    try:
        return [int(x) for x in raw.split(",") if x.strip()]
    except ValueError:
        return []


def _owned_ids(user_id, raw):
    """Parse account_ids from the query string and silently drop any the user doesn't own."""
    requested = set(_parse_ids(raw))
    if not requested:
        return []
    owned = {a["id"] for a in db.list_accounts(user_id)}
    return list(requested & owned)


# ---------- local dev convenience (see v1 CODE_GUIDE.md for why) ----------
if os.path.isdir("public"):
    app.mount("/", StaticFiles(directory="public", html=True), name="static")

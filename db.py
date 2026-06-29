"""
Postgres data layer for v2. Same per-request-connection approach as v1
(see the v1 CODE_GUIDE for why), with three additions:

1. A users table, and accounts now belong to a user (account_id alone
   used to be enough; now every account query is also scoped to user_id,
   so one person can never see or touch another person's accounts).
2. A category_rules table - lets each user define their own keyword ->
   category mappings on top of the built-in defaults in categorize.py.
3. A few new read queries for the v2 analysis views (balance over time,
   top merchants, largest transactions, day-of-week pattern).
"""

import os

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DATABASE_URL = os.environ.get("DATABASE_URL")

# A pool, not a fresh connection per query. Opening a brand-new TCP+TLS
# connection to a remote Postgres (Neon) for every single query is the
# single biggest cause of slow page loads - a typical page load here
# fires off half a dozen queries, and connection setup alone can take
# longer than the query itself, especially right after the database has
# been idle. The pool opens a handful of connections once and reuses them.
_pool = None


def _get_pool():
    global _pool
    if _pool is None:
        if not DATABASE_URL:
            raise RuntimeError(
                "DATABASE_URL is not set. Copy .env.example to .env and fill in "
                "your Neon connection string."
            )
        _pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=5, kwargs={"row_factory": dict_row})
    return _pool


def get_connection():
    return _get_pool().connection()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    nickname TEXT NOT NULL,
    bank_name TEXT,
    account_number_masked TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ALTER ... ADD COLUMN IF NOT EXISTS upgrades an existing v2 database in
-- place - CREATE TABLE IF NOT EXISTS alone only helps on a brand new
-- database; it does nothing if the table already exists with an older
-- set of columns.
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS account_number_masked TEXT;

CREATE TABLE IF NOT EXISTS transactions (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date DATE NOT NULL,
    description TEXT NOT NULL,
    ref_no TEXT,
    type TEXT NOT NULL CHECK (type IN ('INCOME', 'EXPENSE')),
    amount NUMERIC NOT NULL,
    balance NUMERIC,
    category TEXT NOT NULL DEFAULT 'Other'
);

CREATE TABLE IF NOT EXISTS category_rules (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL,
    category TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_transactions_account ON transactions(account_id);
CREATE INDEX IF NOT EXISTS idx_transactions_account_date ON transactions(account_id, date);
CREATE INDEX IF NOT EXISTS idx_category_rules_user ON category_rules(user_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_dedupe
    ON transactions(account_id, date, description, amount, ref_no);
"""


def init_db():
    with get_connection() as conn:
        conn.execute(SCHEMA)
        conn.commit()


# ---------- users ----------

def create_user(name, email, password_hash):
    with get_connection() as conn:
        row = conn.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s) RETURNING id",
            (name, email, password_hash),
        ).fetchone()
        conn.commit()
        return row["id"]


def get_user_by_email(email):
    with get_connection() as conn:
        return conn.execute("SELECT * FROM users WHERE email = %s", (email,)).fetchone()


def get_user_by_id(user_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, name, email, created_at FROM users WHERE id = %s", (user_id,)
        ).fetchone()


# ---------- accounts (always scoped to a user) ----------

def find_or_create_account(user_id, bank_name, account_number_masked):
    """
    Looks up an existing account for this user by its masked account
    number; creates a new one (with an auto-generated nickname) if none
    matches. This is what lets "just upload a statement" work without
    ever asking the user to manually create an account first - the
    account's identity comes from the statement itself.
    """
    with get_connection() as conn:
        if account_number_masked:
            existing = conn.execute(
                "SELECT id FROM accounts WHERE user_id = %s AND account_number_masked = %s",
                (user_id, account_number_masked),
            ).fetchone()
            if existing:
                return existing["id"], False

        nickname = bank_name or "Bank account"
        if account_number_masked:
            nickname += f" {account_number_masked}"

        row = conn.execute(
            """INSERT INTO accounts (user_id, nickname, bank_name, account_number_masked)
               VALUES (%s, %s, %s, %s) RETURNING id""",
            (user_id, nickname, bank_name, account_number_masked),
        ).fetchone()
        conn.commit()
        return row["id"], True


def list_accounts(user_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM accounts WHERE user_id = %s ORDER BY created_at", (user_id,)
        ).fetchall()


def delete_account(account_id, user_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM accounts WHERE id = %s AND user_id = %s", (account_id, user_id))
        conn.commit()


# ---------- transactions ----------

def insert_transactions(account_id, transactions):
    inserted = 0
    with get_connection() as conn:
        for t in transactions:
            row = conn.execute(
                """INSERT INTO transactions
                   (account_id, date, description, ref_no, type, amount, balance, category)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (account_id, date, description, amount, ref_no) DO NOTHING
                   RETURNING id""",
                (
                    account_id,
                    t["date"],
                    t["description"],
                    t.get("ref_no"),
                    t["type"],
                    t["amount"],
                    t.get("balance"),
                    t.get("category", "Other"),
                ),
            ).fetchone()
            if row:
                inserted += 1
        conn.commit()
    return {"inserted": inserted, "skipped": len(transactions) - inserted}


def get_transactions(user_id, account_ids, date_from=None, date_to=None):
    """
    Transactions for one or more accounts - but only the ones the
    requesting user actually owns. account_ids is trusted input from the
    query string, so we double-check ownership here rather than just
    trusting whatever ids were passed in.
    """
    if not account_ids:
        return []

    with get_connection() as conn:
        owned = conn.execute(
            "SELECT id FROM accounts WHERE user_id = %s AND id = ANY(%s)",
            (user_id, account_ids),
        ).fetchall()
        owned_ids = [r["id"] for r in owned]
        if not owned_ids:
            return []

        query = """SELECT t.*, a.nickname AS account_nickname
                   FROM transactions t
                   JOIN accounts a ON a.id = t.account_id
                   WHERE t.account_id = ANY(%s)"""
        params = [owned_ids]

        if date_from:
            query += " AND t.date >= %s"
            params.append(date_from)
        if date_to:
            query += " AND t.date <= %s"
            params.append(date_to)

        query += " ORDER BY t.date DESC, t.id DESC"
        return conn.execute(query, params).fetchall()


def get_transactions_page(user_id, account_ids, date_from=None, date_to=None, page=1, page_size=25):
    """
    Paginated version of get_transactions, for the transaction table only.
    Analysis views (summary, charts) need the full dataset to compute
    correct totals, so they keep using get_transactions above - only the
    on-screen table benefits from (and needs) paging.
    """
    if not account_ids:
        return [], 0

    with get_connection() as conn:
        owned = conn.execute(
            "SELECT id FROM accounts WHERE user_id = %s AND id = ANY(%s)",
            (user_id, account_ids),
        ).fetchall()
        owned_ids = [r["id"] for r in owned]
        if not owned_ids:
            return [], 0

        where_clause = "WHERE t.account_id = ANY(%s)"
        params = [owned_ids]
        if date_from:
            where_clause += " AND t.date >= %s"
            params.append(date_from)
        if date_to:
            where_clause += " AND t.date <= %s"
            params.append(date_to)

        total = conn.execute(
            f"SELECT COUNT(*) AS n FROM transactions t {where_clause}", params
        ).fetchone()["n"]

        rows = conn.execute(
            f"""SELECT t.*, a.nickname AS account_nickname
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                {where_clause}
                ORDER BY t.date DESC, t.id DESC
                LIMIT %s OFFSET %s""",
            params + [page_size, (page - 1) * page_size],
        ).fetchall()

        return rows, total


def update_transaction_category(transaction_id, user_id, category):
    """Only updates if the transaction's account actually belongs to user_id."""
    with get_connection() as conn:
        conn.execute(
            """UPDATE transactions SET category = %s
               WHERE id = %s AND account_id IN (
                   SELECT id FROM accounts WHERE user_id = %s
               )""",
            (category, transaction_id, user_id),
        )
        conn.commit()


def delete_transaction(transaction_id, user_id):
    with get_connection() as conn:
        conn.execute(
            """DELETE FROM transactions
               WHERE id = %s AND account_id IN (
                   SELECT id FROM accounts WHERE user_id = %s
               )""",
            (transaction_id, user_id),
        )
        conn.commit()


# ---------- analysis queries ----------

def get_balance_over_time(account_ids):
    """One point per transaction date per account - for the balance line chart."""
    if not account_ids:
        return []
    with get_connection() as conn:
        return conn.execute(
            """SELECT t.date, t.balance, t.account_id, a.nickname AS account_nickname
               FROM transactions t
               JOIN accounts a ON a.id = t.account_id
               WHERE t.account_id = ANY(%s) AND t.balance IS NOT NULL
               ORDER BY t.date ASC, t.id ASC""",
            (account_ids,),
        ).fetchall()


def get_top_merchants(account_ids, limit=10):
    """Groups by the cleaned-up description text - see _clean_merchant in index.py."""
    if not account_ids:
        return []
    with get_connection() as conn:
        return conn.execute(
            """SELECT description, type, SUM(amount) AS total, COUNT(*) AS txn_count
               FROM transactions
               WHERE account_id = ANY(%s) AND type = 'EXPENSE'
               GROUP BY description, type
               ORDER BY total DESC
               LIMIT %s""",
            (account_ids, limit),
        ).fetchall()


def get_largest_transactions(account_ids, limit=10):
    if not account_ids:
        return []
    with get_connection() as conn:
        return conn.execute(
            """SELECT t.*, a.nickname AS account_nickname
               FROM transactions t
               JOIN accounts a ON a.id = t.account_id
               WHERE t.account_id = ANY(%s) AND t.type = 'EXPENSE'
               ORDER BY t.amount DESC
               LIMIT %s""",
            (account_ids, limit),
        ).fetchall()


def get_day_of_week_pattern(account_ids):
    """Average expense amount per day of week (0=Sunday..6=Saturday, Postgres convention)."""
    if not account_ids:
        return []
    with get_connection() as conn:
        return conn.execute(
            """SELECT EXTRACT(DOW FROM date)::int AS day_of_week,
                      SUM(amount) AS total,
                      COUNT(*) AS txn_count
               FROM transactions
               WHERE account_id = ANY(%s) AND type = 'EXPENSE'
               GROUP BY day_of_week
               ORDER BY day_of_week""",
            (account_ids,),
        ).fetchall()


# ---------- custom category rules ----------

def list_category_rules(user_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM category_rules WHERE user_id = %s ORDER BY created_at", (user_id,)
        ).fetchall()


def create_category_rule(user_id, keyword, category):
    with get_connection() as conn:
        row = conn.execute(
            "INSERT INTO category_rules (user_id, keyword, category) VALUES (%s, %s, %s) RETURNING id",
            (user_id, keyword.lower(), category),
        ).fetchone()
        conn.commit()
        return row["id"]


def delete_category_rule(rule_id, user_id):
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM category_rules WHERE id = %s AND user_id = %s", (rule_id, user_id)
        )
        conn.commit()


def recategorize_existing(user_id, keyword, category):
    """
    When a new rule is added, apply it retroactively to transactions that
    are currently uncategorized ("Other"/"Other Income") and match the
    keyword - so adding a rule fixes your existing history, not just
    future imports.
    """
    with get_connection() as conn:
        conn.execute(
            """UPDATE transactions SET category = %s
               WHERE category IN ('Other', 'Other Income')
                 AND LOWER(description) LIKE %s
                 AND account_id IN (SELECT id FROM accounts WHERE user_id = %s)""",
            (category, f"%{keyword.lower()}%", user_id),
        )
        conn.commit()

# FinFlow — Bank Statement Analyzer

A web application that extracts transactions from bank statement PDFs,
auto-categorizes spending, and visualizes financial activity across one or
more bank accounts per user. Built with FastAPI, PostgreSQL, and a
dependency-free HTML/CSS/JavaScript frontend.

## Why this project exists

Most personal finance tools either require connecting to a bank API
(impractical for an individual project — see the note on real-time
tracking below) or only support manual transaction entry. This project
instead parses the bank statement PDF every account holder can already
download, turning a static document into structured, queryable, visualized
data — multiple accounts at once, with per-user authentication and
custom categorization rules.

## Core features

- **Authentication** — email/password accounts, bcrypt password hashing,
  JWT-based sessions stored in an HttpOnly cookie
- **Multi-account support** — each user can register multiple bank
  accounts and analyze any single one or any combination of them together
- **PDF statement parsing** — upload a bank statement, every transaction
  is extracted automatically via table detection (not OCR or regex on raw
  text — see *Architecture* below for why that distinction matters)
- **Automatic bank/account detection** — the bank name and a masked
  account number are read directly off the statement's own customer
  details block (identified via the IFSC code, which reliably encodes the
  bank) and filled in automatically — no need to type them in manually.
  If a later upload's account number doesn't match what's already on
  file for that account, the user gets a warning rather than silently
  mixing two different accounts' data together
- **Duplicate-safe imports** — re-uploading an overlapping statement
  never creates duplicate transactions, enforced at the database level
- **Auto-categorization with user overrides** — keyword-based category
  guessing, with per-user custom rules that take priority over the
  defaults and apply **retroactively** to already-imported transactions
- **Analysis views**:
  - Income / expense / net balance / average daily spend
  - Spending by category (pie chart)
  - Income vs. expense by month (bar chart)
  - Balance over time (line chart, one line per selected account)
  - Top merchants by total spend
  - Spending by day of week
  - Largest individual transactions
  - Side-by-side account comparison when 2+ accounts are selected
  - Custom date range filtering on every view above
- **Editable categories** — reassign any transaction's category directly
  from the transaction table
- **Theme picker** — four color themes, persisted in the browser

## What's new in v3

Four focused, low-risk additions on top of v2 — deliberately not a big
feature dump, since more analysis depth matters more here than more
screens:

1. **No more manual account entry.** Uploading a statement *is* how an
   account comes to exist now - there's no separate "create an account"
   step. The bank name and a masked account number are read directly off
   the statement's own customer-details block (identified via the IFSC
   code, which reliably encodes the bank), and matched against the
   user's existing accounts by account number. Upload a new bank's
   statement → a new account appears automatically. Upload another
   month for a bank you've already added → it's matched to the same
   account, not duplicated.
2. **Connection pooling.** Every query used to open a brand-new
   connection to Neon. A single page load fires off half a dozen queries,
   and that connection-setup overhead was almost certainly the real cause
   of multi-second-to-multi-minute load times, especially after Neon's
   compute had been idle. A pool (`psycopg_pool`) is now created once at
   startup and reused for every request.
3. **Paginated transaction list.** The transaction table now loads 25
   rows at a time with Prev/Next paging, instead of rendering all of
   them (245, in the test data) into the DOM at once. The charts and
   summary totals are unaffected - they still compute over the full
   filtered dataset, only the on-screen table is paged.
4. **Two new default categorization rules** ("Super Money" → Wallet
   Top-up, "Euronet" → Bills & Recharge) and **more reliable
   merchant-name cleanup** for the Top Merchants view, both added after
   testing against a real statement showed room to improve.

Also fixed: the database schema now uses `ALTER TABLE ... ADD COLUMN IF
NOT EXISTS` for new columns, not just `CREATE TABLE IF NOT EXISTS`. The
latter only helps on a brand new database — it silently does nothing if
the table already exists with an older set of columns, which is exactly
what caused an `UndefinedColumn` error when this version was first
deployed over a database that still had an older version's tables in it.
Upgrading from here on should no longer require manually dropping tables.

## Architecture

```
Browser (public/*.html, js/app.js, js/charts.js)
        |
        |  fetch() calls, JSON in/out, session cookie sent automatically
        v
FastAPI app (index.py)  --uses-->  auth.py (password hashing, JWT)
        |
        |  psycopg (sync, run in FastAPI's thread pool)
        v
PostgreSQL (Neon) — accounts, transactions, users, category_rules
```

**Why FastAPI over Flask/Django:** type-validated request/response models
(Pydantic) catch malformed input before route code ever runs, and the
automatic OpenAPI docs at `/docs` are useful during development without
extra effort.

**Why synchronous routes in an async framework:** the database driver
(`psycopg`) used here is synchronous. FastAPI runs plain `def` routes in a
background thread pool automatically, so blocking database calls don't
stall the event loop — this avoids needing an async driver and connection
pool for what is, traffic-wise, a low-concurrency personal tool.

**Why PostgreSQL instead of SQLite:** this app deploys to Vercel, where
each request can be served by a different serverless function instance
with no persistent local disk. A SQLite file would not survive between
requests. Neon provides a real, always-available Postgres instance over
the standard wire protocol, reachable from a stateless function exactly
like any other API call.

**Why `pdfplumber`'s table extraction instead of regex on raw text:**
bank statement PDFs are genuinely structured tables (visible borders,
aligned columns) — extracting them as tables means each value lands in
the correct column with no parsing ambiguity. The same approach is used
to read the customer-details block for bank/account detection: rather
than assume a fixed label-then-value order (which, in practice, varies
within the same statement due to PDF line-wrapping), the parser checks
both neighboring lines around each label and uses whichever one looks
like a value — verified directly against a real statement's exact,
inconsistent line ordering.

**Why JWT in a cookie instead of returning a token to store in
`localStorage`:** an HttpOnly cookie can't be read by JavaScript at all,
which closes off an entire class of token-theft via XSS. The browser
attaches it automatically on every request (`credentials: "include"` in
`api.js`), so the frontend never has to manage the token directly.

**Why no separate `backend/` folder:** Vercel's zero-configuration Python
support looks for an `app` variable in an entrypoint file (`index.py`,
`app.py`, etc.) *at the project root*. Keeping `index.py` there avoids
needing a custom `vercel.json` or `pyproject.toml` entrypoint override —
one less thing that can silently misconfigure during deployment.

## Data model

```
users
  id, name, email (unique), password_hash, created_at

accounts                                    (belongs to a user)
  id, user_id -> users.id, nickname, bank_name,
  account_number_masked, created_at

transactions                                 (belongs to an account)
  id, account_id -> accounts.id, date, description, ref_no,
  type ('INCOME'|'EXPENSE'), amount, balance, category
  UNIQUE (account_id, date, description, amount, ref_no)  -- dedupe

category_rules                               (belongs to a user)
  id, user_id -> users.id, keyword, category, created_at
```

Every query that touches `accounts` or `transactions` is scoped to the
requesting user's id — a user can never read or modify another user's
data, even by guessing an id (verified directly: see *What's been tested*).

`account_number_masked` only ever stores the last 4 digits (`••••5067`),
never the full account number, and is the field used to detect a
likely wrong-account upload.

## API reference

All `/api/*` routes except `/api/auth/register` and `/api/auth/login`
require a valid session cookie.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/register` | Create an account, logs in automatically |
| POST | `/api/auth/login` | Log in, sets the session cookie |
| POST | `/api/auth/logout` | Clears the session cookie |
| GET | `/api/auth/me` | Current logged-in user |
| GET | `/api/accounts` | List the current user's bank accounts |
| DELETE | `/api/accounts/{id}` | Delete an account and its transactions |
| POST | `/api/statements/upload` | Upload a PDF; bank/account detected automatically, matched or created |
| GET | `/api/transactions` | Paginated list (`account_ids`, `date_from`/`date_to`, `page`, `page_size`) |
| PATCH | `/api/transactions/{id}` | Change a transaction's category |
| DELETE | `/api/transactions/{id}` | Delete a transaction |
| GET | `/api/summary` | Income/expense/category/monthly totals |
| GET | `/api/analysis/balance-over-time` | Balance history per account |
| GET | `/api/analysis/top-merchants` | Highest-spend merchants |
| GET | `/api/analysis/largest-transactions` | Biggest individual expenses |
| GET | `/api/analysis/day-of-week` | Spending pattern by weekday |
| GET | `/api/category-rules` | List the user's custom category rules |
| POST | `/api/category-rules` | Add a rule (applies retroactively) |
| DELETE | `/api/category-rules/{id}` | Remove a rule |

## Project structure

```
index.py              FastAPI app - every route, at the project root
                        (required location for Vercel's zero-config detection)
auth.py                 password hashing + JWT session helpers
db.py                   every SQL query, nothing else
parser.py               PDF -> transactions, and PDF -> bank/account info
categorize.py           keyword -> category rules (built-in + per-user)
requirements.txt
.env.example
public/                 the entire frontend - Vercel serves this as static
  index.html             files directly from its CDN; FastAPI never touches them
  login.html
  register.html
  css/style.css
  js/api.js               every fetch() call to the backend, nothing else
  js/charts.js             every Chart.js setup, nothing else
  js/app.js                page state + event wiring; calls the two files above
  js/login.js, register.js
```

## Running it locally

1. Create a free Postgres database at [neon.tech](https://neon.tech).
2. `pip install -r requirements.txt`
3. Copy `.env.example` to `.env`, fill in `DATABASE_URL` and generate a
   `JWT_SECRET` (the command to generate one is in the file's comment).
4. `uvicorn index:app --reload --env-file .env`
5. Open `http://localhost:8000` — it serves both the frontend and the API
   from one process. Tables are created (or upgraded, if you're coming
   from an older version of this project) automatically on startup.

## Deploying to Vercel

1. Push to GitHub, import the repo at [vercel.com/new](https://vercel.com/new).
   Vercel detects Python from `requirements.txt` automatically — no
   framework preset or `vercel.json` needed.
2. Add two environment variables in the project settings: `DATABASE_URL`
   and `JWT_SECRET`.
3. Deploy.

## What's been tested

Built and verified against a real Indian Overseas Bank statement (9 pages,
245 transactions), with real assertions, not just "it ran without errors":

- Every transaction parsed correctly; computed income/expense totals
  matched the bank's own printed totals on the statement exactly
- Re-uploading the same statement skipped all 245 rows as duplicates,
  and matched it to the *same* auto-created account rather than creating
  a second one
- Two separate user accounts confirmed isolated from each other
- A custom category rule was confirmed to retroactively update
  previously-imported transactions matching that keyword
- Bank name and masked account number correctly auto-detected from the
  real statement and used to create the account automatically
  (`Indian Overseas Bank ••••5067`), with no manual entry
- Pagination confirmed to return distinct, correctly-ordered pages
  (page 1 and page 2 contain different transactions, 25 rows each,
  10 total pages for 245 transactions)
- The two new categorization rules confirmed to move 31 real transactions
  out of the generic "Other" bucket into "Wallet Top-up" / "Bills & Recharge"
- Ran as an actual `uvicorn` process and hit it with real HTTP requests,
  including static file serving alongside the API from the same server

## What's next (not yet built)

- **Support more bank formats** — tuned against IOB's column layout so
  far; `parser.py`'s `HEADER_ALIASES` (for transaction columns) and the
  IFSC-based bank lookup (for the account info block) are both built to
  be extended without rewriting the parsing logic itself
- **Recurring payment detection** — several charges in the test data
  repeat at the same amount every few days; flagging these automatically
  would be a natural next analysis view
- **OCR fallback** — if a bank's PDF turns out to be a scanned image
  rather than real text, `pdfplumber` extracts nothing; `pytesseract`
  could cover that case, left out for now to keep the dependency list small
- **Why not real-time bank tracking instead of PDFs:** genuine real-time
  transaction access requires India's Account Aggregator framework
  (business/RBI registration) or reading bank SMS alerts (only possible
  inside a native mobile app, and restricted by Play Store policy).
  Neither is realistic for an individual project — PDF parsing is the
  practical option, and is literally how early-generation Indian finance
  apps worked before Account Aggregator existed.

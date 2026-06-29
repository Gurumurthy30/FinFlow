"""
Parses bank statement PDFs into clean transaction records.

Built and tested against a real Indian Overseas Bank (IOB) statement, but
the approach is bank-agnostic: it relies on pdfplumber's table detection
(most Indian bank statements render as real bordered tables in the PDF,
not just lines of text), then maps whichever columns look like
date / description / debit / credit / balance. Tested working on IOB;
other banks may need small tweaks to HEADER_ALIASES below.
"""

import re
from datetime import datetime

import pdfplumber

# IFSC code prefixes -> bank name. The IFSC code (e.g. "IOBA0000236") is
# printed on every Indian bank statement and its first 4 letters reliably
# identify the bank - far more robust than trying to read a bank's logo/
# letterhead text, which varies by template and isn't always extractable.
IFSC_PREFIX_TO_BANK = {
    "SBIN": "State Bank of India",
    "HDFC": "HDFC Bank",
    "ICIC": "ICICI Bank",
    "UTIB": "Axis Bank",
    "PUNB": "Punjab National Bank",
    "BARB": "Bank of Baroda",
    "CNRB": "Canara Bank",
    "UBIN": "Union Bank of India",
    "IOBA": "Indian Overseas Bank",
    "IDIB": "Indian Bank",
    "KVBL": "Karur Vysya Bank",
    "YESB": "Yes Bank",
    "KKBK": "Kotak Mahindra Bank",
    "INDB": "IndusInd Bank",
    "FDRL": "Federal Bank",
    "IBKL": "IDBI Bank",
    "SIBL": "South Indian Bank",
    "TMBL": "Tamilnad Mercantile Bank",
    "CBIN": "Central Bank of India",
    "MAHB": "Bank of Maharashtra",
}

IFSC_PATTERN = re.compile(r"\b([A-Z]{4})0[A-Z0-9]{6}\b")

# Different banks label the same column slightly differently. Add more
# aliases here if you test against a different bank's statement.
HEADER_ALIASES = {
    "date": ["date", "value date", "txn date"],
    "particulars": ["particulars", "narration", "description", "details"],
    "ref_no": ["ref no", "ref.no", "cheque no", "reference"],
    "debit": ["debit", "withdrawal", "dr"],
    "credit": ["credit", "deposit", "cr"],
    "balance": ["balance", "closing balance"],
}

DATE_FORMATS = ["%d-%b-%y", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y"]


def _clean_cell(value):
    """Collapse the newlines pdfplumber leaves inside wrapped table cells."""
    if value is None:
        return ""
    return " ".join(value.replace("\n", " ").split())


def _parse_amount(text):
    """'4,300.00' -> 4300.0. '-' or '' -> None (column not used in this row)."""
    text = _clean_cell(text)
    if not text or text == "-":
        return None
    cleaned = text.replace(",", "").replace("₹", "").replace("Rs.", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_date(text):
    """Statements often show 'DD-Mon-YY\\n(DD-Mon-YY)' - take the first date."""
    text = _clean_cell(text)
    first_token = text.split("(")[0].strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(first_token, fmt).date()
        except ValueError:
            continue
    return None


def _map_header(header_row):
    """Given a table's header row, figure out which column index is which field."""
    mapping = {}
    for idx, cell in enumerate(header_row):
        cell_lower = _clean_cell(cell).lower()
        for field, aliases in HEADER_ALIASES.items():
            if any(alias in cell_lower for alias in aliases):
                mapping[field] = idx
                break
    return mapping


def _find_value_near_label(lines, label):
    """
    The value and its label can appear in either order in the extracted
    text (depends on PDF line-wrapping quirks that vary even within the
    same statement) - so check both neighboring lines rather than
    assuming a fixed direction.
    """
    for i, line in enumerate(lines):
        if label.lower() in line.lower():
            if ":" in line:
                after = line.split(":", 1)[1].strip()
                if after:
                    return after
            for neighbor_idx in (i - 1, i + 1):
                if 0 <= neighbor_idx < len(lines):
                    neighbor = lines[neighbor_idx].strip()
                    if neighbor.startswith(":"):
                        return neighbor.lstrip(":").strip()
    return None


def mask_account_number(account_number):
    """'023601000035067' -> '••••5067' - never show the full number in the UI."""
    if not account_number or len(account_number) < 4:
        return account_number
    return "••••" + account_number[-4:]


def extract_account_info(file_path):
    """
    Pulls bank name, masked account number, and account holder name from
    the statement's customer-details block on page 1. Returns a dict with
    any fields it couldn't find set to None - callers should treat this
    as best-effort, not guaranteed.
    """
    info = {"bank_name": None, "account_number_masked": None, "account_holder_name": None, "ifsc": None}

    with pdfplumber.open(file_path) as pdf:
        first_page = pdf.pages[0]
        tables = first_page.extract_tables()
        if not tables:
            return info

        # the customer details block is consistently the first table on
        # page 1 across the statements this was tested against
        cell_text = tables[0][0][0] if tables[0] and tables[0][0] else ""
        lines = cell_text.split("\n")

        account_number = _find_value_near_label(lines, "Account No")
        info["account_holder_name"] = _find_value_near_label(lines, "Account Holder Name")

        ifsc_match = IFSC_PATTERN.search(cell_text)
        if ifsc_match:
            info["ifsc"] = ifsc_match.group(0)
            info["bank_name"] = IFSC_PREFIX_TO_BANK.get(ifsc_match.group(1))

        if account_number and account_number.isdigit():
            info["account_number_masked"] = mask_account_number(account_number)

    return info


def parse_statement(file_path):
    """
    Returns a list of dicts:
    { date, description, type ("INCOME"|"EXPENSE"), amount, balance, ref_no }

    Rows that don't look like real transactions (section headers, the
    totals row at the end, blank rows) are skipped automatically.
    """
    transactions = []
    column_map = None

    with pdfplumber.open(file_path) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            for table in tables:
                if not table:
                    continue

                # the first row of the FIRST table that has a recognizable
                # header tells us the column layout; reuse it for every
                # later page (most bank PDFs repeat headers per page)
                possible_map = _map_header(table[0])
                if "date" in possible_map and "particulars" in possible_map:
                    column_map = possible_map
                    body_rows = table[1:]
                else:
                    body_rows = table

                if not column_map:
                    continue

                for row in body_rows:
                    txn = _row_to_transaction(row, column_map)
                    if txn:
                        transactions.append(txn)

    return transactions


def _row_to_transaction(row, column_map):
    date_cell = row[column_map["date"]] if "date" in column_map else None
    date = _parse_date(date_cell) if date_cell else None
    if not date:
        return None  # totals row, stray text, section break, etc.

    description = _clean_cell(row[column_map.get("particulars", 1)])
    ref_no = _clean_cell(row[column_map["ref_no"]]) if "ref_no" in column_map else ""

    debit = _parse_amount(row[column_map["debit"]]) if "debit" in column_map else None
    credit = _parse_amount(row[column_map["credit"]]) if "credit" in column_map else None
    balance = _parse_amount(row[column_map["balance"]]) if "balance" in column_map else None

    if debit:
        txn_type, amount = "EXPENSE", debit
    elif credit:
        txn_type, amount = "INCOME", credit
    else:
        return None  # row had no usable amount in either column

    return {
        "date": date.isoformat(),
        "description": description,
        "ref_no": ref_no,
        "type": txn_type,
        "amount": amount,
        "balance": balance,
    }

"""
Rule-based categorization: looks for keywords in the transaction description
and assigns a category. Order matters - first match wins.

v2 adds custom_rules: a user's own keyword -> category mappings (stored in
the category_rules table), checked BEFORE the built-in defaults below. That
way a user's own correction always takes priority over our guess.
"""

CATEGORY_RULES = [
    (["swiggy", "zomato"], "Food"),
    (["jiomart", "avenue superma", "supermarket", "d-mart", "dmart"], "Groceries"),
    (["indian railway", "irctc"], "Travel"),
    (["uber", "ola", "tvs mobility", "petrol", "fuel"], "Transport"),
    (["jio", "airtel", "vi/hdf", "bsnl", "recharge"], "Bills & Recharge"),
    (["groww", "zerodha", "upstox", "mutual fund", "invest"], "Investment"),
    (["google india", "google play", "netflix", "spotify", "prime video"], "Subscriptions"),
    (["anna universit", "college", "university", "tuition", "fees"], "Education"),
    (["blinkit", "zepto", "instamart"], "Groceries"),
    (["amazon", "flipkart", "myntra"], "Shopping"),
    (["electricity", "powergrid", "water board", "gas"], "Utilities"),
    (["hospital", "pharmacy", "medical", "clinic"], "Health"),
    (["rent", "landlord"], "Rent"),
    (["int.pd", "interest"], "Interest"),
    # added for v3 - these two showed up extremely often (dozens of times)
    # in real UPI statement testing and were previously falling into the
    # catch-all "Other" bucket, which understated how good the
    # categorization actually is on real-world data
    (["super money", "supermoney"], "Wallet Top-up"),
    (["euronet"], "Bills & Recharge"),
]


def categorize(description, txn_type, custom_rules=None):
    text = description.lower()

    if custom_rules:
        for rule in custom_rules:
            if rule["keyword"].lower() in text:
                return rule["category"]

    for keywords, category in CATEGORY_RULES:
        if any(keyword in text for keyword in keywords):
            return category

    if txn_type == "INCOME":
        return "Other Income"
    return "Other"

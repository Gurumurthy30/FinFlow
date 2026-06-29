// Thin fetch wrappers around the backend API. No DOM code in this file -
// see app.js for that. credentials: "include" is what makes the browser
// send the login cookie along with every request.

const API_BASE = "/api";

async function apiRequest(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Something went wrong" }));
    throw new Error(err.detail || "Request failed");
  }
  return res.status === 204 ? null : res.json();
}

// ---------------- auth ----------------

async function registerUser(name, email, password) {
  return apiRequest("/auth/register", { method: "POST", body: JSON.stringify({ name, email, password }) });
}

async function loginUser(email, password) {
  return apiRequest("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
}

async function logoutUser() {
  return apiRequest("/auth/logout", { method: "POST" });
}

async function getCurrentUser() {
  return apiRequest("/auth/me");
}

// ---------------- accounts ----------------

async function listAccounts() {
  return apiRequest("/accounts");
}

async function deleteAccount(accountId) {
  return apiRequest(`/accounts/${accountId}`, { method: "DELETE" });
}

async function uploadStatement(file) {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE}/statements/upload`, {
    method: "POST",
    credentials: "include",
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json();
    throw new Error(err.detail || "Could not parse this statement");
  }
  return res.json();
}

// ---------------- transactions ----------------

function buildQuery(accountIds, dateFrom, dateTo, extra = {}) {
  const params = new URLSearchParams({ account_ids: accountIds.join(","), ...extra });
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  return params.toString();
}

async function getTransactions(accountIds, dateFrom, dateTo, page = 1, pageSize = 25) {
  return apiRequest(`/transactions?${buildQuery(accountIds, dateFrom, dateTo, { page, page_size: pageSize })}`);
}

async function updateTransactionCategory(transactionId, category) {
  return apiRequest(`/transactions/${transactionId}`, { method: "PATCH", body: JSON.stringify({ category }) });
}

async function deleteTransaction(transactionId) {
  return apiRequest(`/transactions/${transactionId}`, { method: "DELETE" });
}

// ---------------- summary / analysis ----------------

async function getSummary(accountIds, dateFrom, dateTo) {
  return apiRequest(`/summary?${buildQuery(accountIds, dateFrom, dateTo)}`);
}

async function getBalanceOverTime(accountIds) {
  return apiRequest(`/analysis/balance-over-time?account_ids=${accountIds.join(",")}`);
}

async function getTopMerchants(accountIds) {
  return apiRequest(`/analysis/top-merchants?account_ids=${accountIds.join(",")}`);
}

async function getLargestTransactions(accountIds) {
  return apiRequest(`/analysis/largest-transactions?account_ids=${accountIds.join(",")}`);
}

async function getDayOfWeekPattern(accountIds) {
  return apiRequest(`/analysis/day-of-week?account_ids=${accountIds.join(",")}`);
}

// ---------------- category rules ----------------

async function getCategoryRules() {
  return apiRequest("/category-rules");
}

async function createCategoryRule(keyword, category) {
  return apiRequest("/category-rules", { method: "POST", body: JSON.stringify({ keyword, category }) });
}

async function deleteCategoryRule(ruleId) {
  return apiRequest(`/category-rules/${ruleId}`, { method: "DELETE" });
}

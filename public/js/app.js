// Page state - plain variables, no framework. See charts.js for chart
// rendering and api.js for network calls; this file just wires events
// to those two.

let accounts = [];
let categoryRules = [];
let selectedAccountIds = new Set();
let currentPage = 1;
const PAGE_SIZE = 25;

const BUILT_IN_CATEGORIES = [
  "Food", "Groceries", "Travel", "Transport", "Bills & Recharge", "Investment",
  "Subscriptions", "Education", "Shopping", "Utilities", "Health", "Rent",
  "Interest", "Wallet Top-up", "Other", "Other Income",
];

// ---------------- startup ----------------

(async function init() {
  try {
    const user = await getCurrentUser();
    document.getElementById("user-greeting").textContent = `Hi, ${user.name}`;
  } catch {
    window.location.href = "/login.html";
    return;
  }

  applyTheme(localStorage.getItem("finflow-theme") || "theme-lime");

  await loadAccounts();
  await loadCategoryRules();
})();

document.getElementById("logout-btn").addEventListener("click", async () => {
  await logoutUser();
  window.location.href = "/login.html";
});

// ---------------- theme picker ----------------

const themePicker = document.getElementById("theme-picker");
themePicker.value = localStorage.getItem("finflow-theme") || "theme-lime";
themePicker.addEventListener("change", () => {
  applyTheme(themePicker.value);
  localStorage.setItem("finflow-theme", themePicker.value);
});

function applyTheme(themeClass) {
  document.body.className = themeClass;
  themePicker.value = themeClass;
}

// ---------------- accounts ----------------

async function loadAccounts() {
  accounts = await listAccounts();
  renderAccountList();
  document.getElementById("settings-section").hidden = accounts.length === 0;
}

function renderAccountList() {
  const list = document.getElementById("account-list");
  list.innerHTML = "";

  if (accounts.length === 0) {
    list.innerHTML = `<p class="hint">No accounts yet - upload a statement above to get started.</p>`;
    return;
  }

  for (const account of accounts) {
    const item = document.createElement("li");
    item.className = "account-item";
    item.innerHTML = `
      <input type="checkbox" data-account-id="${account.id}"
        ${selectedAccountIds.has(account.id) ? "checked" : ""} />
      <div class="account-meta">
        <p class="account-name">${escapeHtml(account.nickname)}</p>
        <p class="account-bank">${escapeHtml(account.bank_name || "")}${account.account_number_masked ? " · " + escapeHtml(account.account_number_masked) : ""}</p>
      </div>
      <div class="account-controls">
        <button class="danger" data-delete-account="${account.id}">Delete</button>
      </div>
    `;
    list.appendChild(item);
  }

  list.querySelectorAll("input[type=checkbox]").forEach((cb) => cb.addEventListener("change", onAccountSelectionChange));
  list.querySelectorAll("button[data-delete-account]").forEach((btn) => btn.addEventListener("click", onDeleteAccount));
}

function onAccountSelectionChange(event) {
  const accountId = Number(event.target.dataset.accountId);
  event.target.checked ? selectedAccountIds.add(accountId) : selectedAccountIds.delete(accountId);
  currentPage = 1;
  refreshAnalysis();
}

document.getElementById("upload-btn").addEventListener("click", async () => {
  const input = document.getElementById("statement-upload");
  const file = input.files[0];
  if (!file) {
    alert("Choose a PDF file first.");
    return;
  }

  const button = document.getElementById("upload-btn");
  button.disabled = true;
  button.textContent = "Uploading…";

  try {
    const result = await uploadStatement(file);
    let message =
      `Parsed ${result.parsed} transactions.\n` +
      `Added ${result.inserted} new, skipped ${result.skipped_duplicates} already-imported duplicates.`;
    if (result.detected_bank_name) {
      message += `\n\nDetected: ${result.detected_bank_name} (${result.detected_account_number || "account number not found"})`;
      message += result.new_account ? "\nCreated as a new account." : "\nMatched to an existing account.";
    }
    alert(message);
    input.value = "";
    selectedAccountIds.add(result.account_id);
    currentPage = 1;
    await loadAccounts();
    refreshAnalysis();
  } catch (err) {
    alert(`Upload failed: ${err.message}`);
  } finally {
    button.disabled = false;
    button.textContent = "Upload statement";
  }
});

async function onDeleteAccount(event) {
  const accountId = Number(event.target.dataset.deleteAccount);
  if (!confirm("Delete this account and all of its transactions?")) return;

  await deleteAccount(accountId);
  selectedAccountIds.delete(accountId);
  await loadAccounts();
  refreshAnalysis();
}

// ---------------- date filter ----------------

document.getElementById("date-from").addEventListener("change", () => { currentPage = 1; refreshAnalysis(); });
document.getElementById("date-to").addEventListener("change", () => { currentPage = 1; refreshAnalysis(); });
document.getElementById("clear-filter-btn").addEventListener("click", () => {
  document.getElementById("date-from").value = "";
  document.getElementById("date-to").value = "";
  currentPage = 1;
  refreshAnalysis();
});

function currentDateRange() {
  return {
    dateFrom: document.getElementById("date-from").value || undefined,
    dateTo: document.getElementById("date-to").value || undefined,
  };
}

// ---------------- pagination ----------------

document.getElementById("prev-page-btn").addEventListener("click", () => {
  if (currentPage > 1) {
    currentPage -= 1;
    refreshTransactionTable();
  }
});

document.getElementById("next-page-btn").addEventListener("click", () => {
  currentPage += 1;
  refreshTransactionTable();
});

// ---------------- analysis ----------------

async function refreshAnalysis() {
  const section = document.getElementById("analysis-section");
  const ids = [...selectedAccountIds];

  if (ids.length === 0) {
    section.hidden = true;
    return;
  }
  section.hidden = false;

  const { dateFrom, dateTo } = currentDateRange();

  // these reflect the FULL filtered dataset (not just the visible table
  // page) - charts and totals need to stay accurate regardless of which
  // page of the transaction list happens to be showing
  const [summary, balancePoints, merchants, largest, dowData] = await Promise.all([
    getSummary(ids, dateFrom, dateTo),
    getBalanceOverTime(ids),
    getTopMerchants(ids),
    getLargestTransactions(ids),
    getDayOfWeekPattern(ids),
  ]);

  renderSummaryCards(summary.combined);
  renderCategoryChart(summary.combined.by_category);
  renderMonthlyChart(summary.combined.by_month);
  renderBalanceChart(balancePoints);
  renderMerchantsChart(merchants);
  renderDowChart(dowData);
  renderComparisonChart(summary.per_account);
  renderLargestList(largest);

  await refreshTransactionTable();
}

async function refreshTransactionTable() {
  const ids = [...selectedAccountIds];
  if (ids.length === 0) return;

  const { dateFrom, dateTo } = currentDateRange();
  const result = await getTransactions(ids, dateFrom, dateTo, currentPage, PAGE_SIZE);
  renderTransactionTable(result.transactions);
  renderPagination(result);
}

function renderPagination(result) {
  document.getElementById("page-indicator").textContent =
    result.total === 0 ? "No transactions" : `Page ${result.page} of ${result.total_pages} (${result.total} total)`;
  document.getElementById("prev-page-btn").disabled = result.page <= 1;
  document.getElementById("next-page-btn").disabled = result.page >= result.total_pages;
}

function renderSummaryCards(combined) {
  document.getElementById("summary-income").textContent = formatCurrency(combined.income);
  document.getElementById("summary-expense").textContent = formatCurrency(combined.expense);
  document.getElementById("summary-avg-daily").textContent = formatCurrency(combined.avg_daily_spend);
  const balanceEl = document.getElementById("summary-balance");
  balanceEl.textContent = formatCurrency(combined.balance);
  balanceEl.className = "summary-value " + (combined.balance >= 0 ? "income" : "expense");
}

function renderLargestList(transactions) {
  const list = document.getElementById("largest-list");
  list.innerHTML = "";
  if (transactions.length === 0) {
    list.innerHTML = `<p class="hint">No expenses in this selection yet.</p>`;
    return;
  }
  for (const t of transactions) {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="largest-date">${t.date}</span>
      <span class="largest-desc">${escapeHtml(t.description)}</span>
      <span class="largest-amount amount-expense">${formatCurrency(t.amount)}</span>
    `;
    list.appendChild(li);
  }
}

function renderTransactionTable(transactions) {
  const body = document.getElementById("txn-table-body");
  body.innerHTML = "";

  const knownCategories = [...new Set([...BUILT_IN_CATEGORIES, ...categoryRules.map((r) => r.category)])].sort();

  for (const t of transactions) {
    const row = document.createElement("tr");
    const amountClass = t.type === "INCOME" ? "amount-income" : "amount-expense";
    const sign = t.type === "INCOME" ? "+" : "−";
    const categoryOptions = [...new Set([t.category, ...knownCategories])]
      .map((c) => `<option value="${escapeHtml(c)}" ${c === t.category ? "selected" : ""}>${escapeHtml(c)}</option>`)
      .join("");

    row.innerHTML = `
      <td>${t.date}</td>
      <td>${escapeHtml(t.account_nickname)}</td>
      <td>${escapeHtml(t.description)}</td>
      <td><select data-category-for="${t.id}">${categoryOptions}</select></td>
      <td class="${amountClass}">${sign}${formatCurrency(t.amount)}</td>
      <td><button class="secondary" data-delete-txn="${t.id}">✕</button></td>
    `;
    body.appendChild(row);
  }

  body.querySelectorAll("select[data-category-for]").forEach((select) => {
    select.addEventListener("change", async () => {
      await updateTransactionCategory(Number(select.dataset.categoryFor), select.value);
      refreshAnalysis();
    });
  });

  body.querySelectorAll("button[data-delete-txn]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await deleteTransaction(Number(btn.dataset.deleteTxn));
      refreshAnalysis();
    });
  });
}

// ---------------- category rules (settings) ----------------

async function loadCategoryRules() {
  categoryRules = await getCategoryRules();
  renderRuleList();
}

function renderRuleList() {
  const list = document.getElementById("rule-list");
  list.innerHTML = "";

  if (categoryRules.length === 0) {
    list.innerHTML = `<p class="hint">No custom rules yet.</p>`;
    return;
  }

  for (const rule of categoryRules) {
    const li = document.createElement("li");
    li.className = "rule-item";
    li.innerHTML = `
      <span>"<strong>${escapeHtml(rule.keyword)}</strong>" → ${escapeHtml(rule.category)}</span>
      <button class="secondary" data-delete-rule="${rule.id}">✕</button>
    `;
    list.appendChild(li);
  }

  list.querySelectorAll("button[data-delete-rule]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await deleteCategoryRule(Number(btn.dataset.deleteRule));
      await loadCategoryRules();
    });
  });
}

document.getElementById("add-rule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const keyword = document.getElementById("rule-keyword").value.trim();
  const category = document.getElementById("rule-category").value.trim();
  if (!keyword || !category) return;

  await createCategoryRule(keyword, category);
  document.getElementById("rule-keyword").value = "";
  document.getElementById("rule-category").value = "";
  await loadCategoryRules();
  refreshAnalysis(); // picks up any retroactively-recategorized transactions
});

// ---------------- shared helper ----------------

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str ?? "";
  return div.innerHTML;
}

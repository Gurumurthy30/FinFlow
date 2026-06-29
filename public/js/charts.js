// All Chart.js setup lives here, separate from app.js's page-state logic.
// Each render function destroys its previous chart instance before
// creating a new one - skipping that would leave the old chart "stuck"
// underneath the new one, since they'd both be drawing on the same canvas.

const CATEGORY_COLORS = ["#c9ff4d", "#fb7185", "#60a5fa", "#fbbf24", "#a78bfa", "#34d399", "#f472b6", "#94a3b8"];
const AXIS_COLOR = "#8b8b96";
const TEXT_COLOR = "#f4f4f6";

let charts = {}; // keyed by chart name, so any render function can destroy its own old instance

function destroyChart(name) {
  if (charts[name]) {
    charts[name].destroy();
    charts[name] = null;
  }
}

function formatCurrency(amount) {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(amount);
}

function renderCategoryChart(byCategory) {
  destroyChart("category");
  charts.category = new Chart(document.getElementById("category-chart"), {
    type: "doughnut",
    data: {
      labels: byCategory.map((c) => c.category),
      datasets: [{ data: byCategory.map((c) => c.amount), backgroundColor: CATEGORY_COLORS, borderWidth: 0 }],
    },
    options: {
      plugins: { legend: { position: "bottom", labels: { color: TEXT_COLOR, boxWidth: 12 } } },
    },
  });
}

function renderMonthlyChart(byMonth) {
  destroyChart("monthly");
  charts.monthly = new Chart(document.getElementById("monthly-chart"), {
    type: "bar",
    data: {
      labels: byMonth.map((m) => m.month),
      datasets: [
        { label: "Income", data: byMonth.map((m) => m.income), backgroundColor: "#4ade80" },
        { label: "Expense", data: byMonth.map((m) => m.expense), backgroundColor: "#fb7185" },
      ],
    },
    options: chartOptionsWithAxes(),
  });
}

function renderBalanceChart(points) {
  destroyChart("balance");

  // multiple accounts can be selected, each gets its own line
  const byAccount = {};
  for (const p of points) {
    (byAccount[p.account_nickname] ??= []).push(p);
  }

  // shared date labels across all series, so lines from different accounts
  // line up on the same x-axis even if their transaction dates don't match
  const allDates = [...new Set(points.map((p) => p.date))].sort();

  const datasets = Object.entries(byAccount).map(([nickname, pts], i) => {
    const balanceByDate = new Map(pts.map((p) => [p.date, p.balance]));
    return {
      label: nickname,
      data: allDates.map((d) => balanceByDate.get(d) ?? null),
      borderColor: CATEGORY_COLORS[i % CATEGORY_COLORS.length],
      backgroundColor: "transparent",
      tension: 0.2,
      pointRadius: 1,
      spanGaps: true, // draw through dates where this account has no data point
    };
  });

  charts.balance = new Chart(document.getElementById("balance-chart"), {
    type: "line",
    data: { labels: allDates, datasets },
    options: chartOptionsWithAxes(),
  });
}

function renderMerchantsChart(merchants) {
  destroyChart("merchants");
  const top = merchants.slice(0, 8);
  charts.merchants = new Chart(document.getElementById("merchants-chart"), {
    type: "bar",
    data: {
      labels: top.map((m) => m.merchant),
      datasets: [{ label: "Spent", data: top.map((m) => m.total), backgroundColor: "#c9ff4d" }],
    },
    options: { ...chartOptionsWithAxes(), indexAxis: "y" },
  });
}

function renderDowChart(dowData) {
  destroyChart("dow");
  charts.dow = new Chart(document.getElementById("dow-chart"), {
    type: "bar",
    data: {
      labels: dowData.map((d) => d.day),
      datasets: [{ label: "Spent", data: dowData.map((d) => d.total), backgroundColor: "#60a5fa" }],
    },
    options: chartOptionsWithAxes(),
  });
}

function renderComparisonChart(perAccount) {
  const box = document.getElementById("comparison-box");
  if (perAccount.length < 2) {
    box.hidden = true;
    destroyChart("comparison");
    return;
  }
  box.hidden = false;
  destroyChart("comparison");
  charts.comparison = new Chart(document.getElementById("comparison-chart"), {
    type: "bar",
    data: {
      labels: perAccount.map((a) => a.nickname),
      datasets: [
        { label: "Income", data: perAccount.map((a) => a.income), backgroundColor: "#4ade80" },
        { label: "Expense", data: perAccount.map((a) => a.expense), backgroundColor: "#fb7185" },
      ],
    },
    options: { ...chartOptionsWithAxes(), indexAxis: "y" },
  });
}

function chartOptionsWithAxes() {
  return {
    scales: {
      x: { ticks: { color: AXIS_COLOR } },
      y: { ticks: { color: AXIS_COLOR } },
    },
    plugins: { legend: { labels: { color: TEXT_COLOR } } },
  };
}

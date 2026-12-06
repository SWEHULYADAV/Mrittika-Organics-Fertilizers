// Delegated handlers below are attached to `document` once and never need to be re-attached —
// this is what lets them keep working after htmx swaps #admin-content on navigation, instead of
// only firing for elements that existed at the moment the script first ran.

const ADMIN_SIDEBAR_STORAGE_KEY = 'admin-sidebar-collapsed';

function isMobileAdminViewport() {
  return window.innerWidth <= 900;
}

function setSidebar(open) {
  const sidebar = document.querySelector('[data-admin-sidebar]');
  const overlay = document.querySelector('[data-admin-overlay]');
  const menuToggle = document.querySelector('[data-admin-menu]');

  if (isMobileAdminViewport()) {
    sidebar?.classList.toggle('open', open);
    overlay?.classList.toggle('open', open);
    menuToggle?.setAttribute('aria-expanded', String(open));
    document.body.classList.toggle('nav-open', open);
  } else {
    const collapsed = !open;
    document.body.classList.toggle('admin-sidebar-collapsed', collapsed);
    sidebar?.classList.remove('open');
    overlay?.classList.remove('open');
    document.body.classList.remove('nav-open');
    menuToggle?.setAttribute('aria-expanded', String(!collapsed));
    try {
      window.localStorage.setItem(ADMIN_SIDEBAR_STORAGE_KEY, collapsed ? '1' : '0');
    } catch {
      // Ignore storage failures in restricted browsers.
    }
  }
}

(function syncInitialAdminSidebar() {
  const menuToggle = document.querySelector('[data-admin-menu]');
  if (isMobileAdminViewport()) {
    menuToggle?.setAttribute('aria-expanded', 'false');
    return;
  }
  try {
    const collapsed = window.localStorage.getItem(ADMIN_SIDEBAR_STORAGE_KEY) === '1';
    document.body.classList.toggle('admin-sidebar-collapsed', collapsed);
    menuToggle?.setAttribute('aria-expanded', String(!collapsed));
  } catch {
    menuToggle?.setAttribute('aria-expanded', 'true');
  }
})();

document.addEventListener('click', (event) => {
  const menuToggle = event.target.closest('[data-admin-menu]');
  if (menuToggle) {
    if (isMobileAdminViewport()) {
      const currentlyOpen = document.querySelector('[data-admin-sidebar]')?.classList.contains('open');
      setSidebar(!currentlyOpen);
    } else {
      const currentlyCollapsed = document.body.classList.contains('admin-sidebar-collapsed');
      setSidebar(currentlyCollapsed);
    }
    return;
  }
  if (event.target.closest('[data-admin-close]')) {
    setSidebar(false);
    return;
  }
  if (event.target.closest('[data-admin-overlay]')) {
    setSidebar(false);
    return;
  }
  if (isMobileAdminViewport() && event.target.closest('[data-admin-sidebar] .admin-nav__link')) {
    setSidebar(false);
  }
  const flashClose = event.target.closest('[data-flash-close]');
  if (flashClose) {
    flashClose.closest('.flash')?.remove();
    return;
  }
  const detailsButton = event.target.closest('[data-open-details]');
  if (detailsButton) {
    const target = document.getElementById(detailsButton.dataset.openDetails || '');
    if (target?.tagName === 'DETAILS') { target.open = true; target.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
    return;
  }
  const copyRecovery = event.target.closest('[data-copy-recovery]');
  if (copyRecovery) {
    const values = [...document.querySelectorAll('.recovery-grid code')].map((node) => node.textContent.trim()).join('\n');
    navigator.clipboard.writeText(values)
      .then(() => { copyRecovery.textContent = 'Copied'; })
      .catch(() => { copyRecovery.textContent = 'Select and copy manually'; });
  }
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') setSidebar(false);
});

document.addEventListener('submit', (event) => {
  const confirmForm = event.target.closest('form[data-confirm]');
  if (confirmForm && !window.confirm(confirmForm.dataset.confirm || 'Continue with this action?')) {
    event.preventDefault();
  }
});

document.addEventListener('input', (event) => {
  const search = event.target.closest('[data-table-search]');
  if (search) {
    const query = search.value.trim().toLowerCase();
    document.querySelectorAll('[data-search-row]').forEach((row) => {
      row.hidden = Boolean(query) && !row.textContent.toLowerCase().includes(query);
    });
  }
  const filter = event.target.closest('[data-admin-filter-input]');
  if (filter) applyAdminFilters(filter.dataset.adminFilterInput);
});

function applyAdminFilters(scope) {
  const search = document.querySelector(`[data-admin-filter-input="${scope}"]`);
  const toolbar = search?.closest('.admin-filter-bar');
  const query = search?.value.trim().toLowerCase() || '';
  const statusSelect = document.querySelector('[data-admin-filter-select="status"]');
  const categorySelect = document.querySelector('[data-admin-filter-select="category"]');
  const status = toolbar?.dataset.activeStatus || statusSelect?.value || '';
  const category = categorySelect?.value || '';
  let visible = 0;
  document.querySelectorAll(`[data-admin-filter-row="${scope}"]`).forEach((row) => {
    const matchesText = !query || row.textContent.toLowerCase().includes(query);
    const matchesStatus = !status || row.dataset.filterStatus === status;
    const matchesCategory = !category || row.dataset.filterCategory === category;
    row.hidden = !(matchesText && matchesStatus && matchesCategory);
    if (!row.hidden) visible += 1;
  });
  const count = toolbar?.querySelector('[data-admin-filter-count]');
  if (count) count.textContent = `Showing ${visible}`;
}

function updateSelectionCount() {
  const selected = document.querySelectorAll('input[name="product_ids"]:checked').length;
  const output = document.querySelector('[data-selection-count]');
  if (output) output.textContent = `${selected} selected`;
}

document.addEventListener('change', (event) => {
  const select = event.target.closest('[data-admin-filter-select]');
  if (select) applyAdminFilters('products');
  if (event.target.matches('input[name="product_ids"]')) updateSelectionCount();
  const selectAll = event.target.closest('[data-select-all="product_ids"]');
  if (selectAll) {
    document.querySelectorAll('[data-admin-filter-row="products"]:not([hidden]) input[name="product_ids"]').forEach((box) => {
      box.checked = selectAll.checked;
    });
    updateSelectionCount();
  }
});

document.addEventListener('click', (event) => {
  const tab = event.target.closest('[data-filter-tab]');
  if (!tab) return;
  const toolbar = tab.closest('.admin-filter-bar');
  toolbar.dataset.activeStatus = tab.dataset.filterTab || '';
  toolbar.querySelectorAll('[data-filter-tab]').forEach((button) => button.classList.toggle('is-active', button === tab));
  applyAdminFilters('wholesale');
});

function parseArray(value, numeric = true) {
  try {
    const parsed = JSON.parse(value || '[]');
    if (!Array.isArray(parsed)) return [];
    return numeric ? parsed.map((item) => Number(item) || 0) : parsed.map(String);
  } catch {
    return [];
  }
}

function drawDashboardChart(canvas) {
  const context = canvas.getContext('2d');
  if (!context) return;
  const labels = parseArray(canvas.dataset.labels, false);
  const orders = parseArray(canvas.dataset.orders);
  const revenue = parseArray(canvas.dataset.revenue);
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(rect.width, 320);
  const height = 310;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);

  const styles = getComputedStyle(document.documentElement);
  const isNight = document.documentElement.dataset.theme === 'night';
  const brand = isNight ? '#58a373' : (styles.getPropertyValue('--brand').trim() || '#184f3a');
  const accent = styles.getPropertyValue('--accent').trim() || '#d9a441';
  const line = styles.getPropertyValue('--line').trim() || '#d7ddd3';
  const muted = styles.getPropertyValue('--muted').trim() || '#657169';
  const padding = { left: 42, right: 20, top: 24, bottom: 44 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const maxOrders = Math.max(...orders, 1);
  const maxRevenue = Math.max(...revenue, 1);

  context.strokeStyle = line;
  context.lineWidth = 1;
  context.font = '500 12px Plus Jakarta Sans, system-ui';
  context.fillStyle = muted;
  context.textAlign = 'right';
  for (let row = 0; row <= 4; row += 1) {
    const y = padding.top + (chartHeight / 4) * row;
    context.beginPath();
    context.moveTo(padding.left, y);
    context.lineTo(width - padding.right, y);
    context.stroke();
    const tick = maxOrders <= 4 ? (maxOrders * (1 - row / 4)).toFixed(2).replace(/\.00$/, '').replace(/0$/, '') : String(Math.round(maxOrders * (1 - row / 4)));
    context.fillText(tick, padding.left - 8, y + 4);
  }

  const slot = chartWidth / Math.max(labels.length, 1);
  const barWidth = Math.min(28, slot * 0.34);
  labels.forEach((label, index) => {
    const center = padding.left + slot * index + slot / 2;
    const orderHeight = (orders[index] / maxOrders) * chartHeight;
    context.fillStyle = brand;
    const barX = center - barWidth - 2;
    const barY = padding.top + chartHeight - orderHeight;
    if (typeof context.roundRect === 'function') {
      context.beginPath();
      context.roundRect(barX, barY, barWidth, orderHeight, 5);
      context.fill();
    } else {
      context.fillRect(barX, barY, barWidth, orderHeight);
    }
    context.fillStyle = muted;
    context.textAlign = 'center';
    context.fillText(label || '', center, height - 18);
  });

  context.strokeStyle = accent;
  context.lineWidth = 3;
  context.lineJoin = 'round';
  context.lineCap = 'round';
  context.beginPath();
  revenue.forEach((value, index) => {
    const x = padding.left + slot * index + slot / 2;
    const y = padding.top + chartHeight - (value / maxRevenue) * chartHeight;
    if (index === 0) context.moveTo(x, y); else context.lineTo(x, y);
  });
  context.stroke();
  revenue.forEach((value, index) => {
    const x = padding.left + slot * index + slot / 2;
    const y = padding.top + chartHeight - (value / maxRevenue) * chartHeight;
    context.fillStyle = styles.getPropertyValue('--surface-solid').trim() || '#fffaf0';
    context.strokeStyle = accent;
    context.lineWidth = 3;
    context.beginPath();
    context.arc(x, y, 4, 0, Math.PI * 2);
    context.fill();
    context.stroke();
  });
}

function drawStatusChart(canvas) {
  const context = canvas.getContext('2d');
  if (!context) return;
  const labels = parseArray(canvas.dataset.labels, false);
  const values = parseArray(canvas.dataset.values);
  const total = values.reduce((sum, value) => sum + value, 0);
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  const cssSize = Math.min(canvas.getBoundingClientRect().width || 260, 260);
  canvas.width = cssSize * ratio;
  canvas.height = cssSize * ratio;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  const center = cssSize / 2;
  const radius = cssSize * 0.38;
  const thickness = cssSize * 0.13;
  const palette = ['#184f3a', '#d9a441', '#5b3928', '#4f7c91', '#7b5a91', '#a94a42', '#6b7d43'];
  context.clearRect(0, 0, cssSize, cssSize);
  context.lineWidth = thickness;
  context.lineCap = 'butt';
  const themeStyles = getComputedStyle(document.documentElement);
  if (!total) {
    context.strokeStyle = themeStyles.getPropertyValue('--line').trim() || '#d7ddd3';
    context.beginPath();
    context.arc(center, center, radius, 0, Math.PI * 2);
    context.stroke();
  } else {
    let start = -Math.PI / 2;
    values.forEach((value, index) => {
      const angle = (value / total) * Math.PI * 2;
      context.strokeStyle = palette[index % palette.length];
      context.beginPath();
      context.arc(center, center, radius, start, start + angle);
      context.stroke();
      start += angle;
    });
  }
  context.fillStyle = themeStyles.getPropertyValue('--text').trim() || '#17211b';
  context.font = `600 ${Math.max(22, cssSize * .12)}px JetBrains Mono, monospace`;
  context.textAlign = 'center';
  context.textBaseline = 'middle';
  context.fillText(String(total), center, center - 7);
  context.fillStyle = themeStyles.getPropertyValue('--muted').trim() || '#657169';
  context.font = `600 ${Math.max(11, cssSize * .045)}px Plus Jakarta Sans, system-ui`;
  context.fillText(total === 1 ? 'order' : 'orders', center, center + 18);
  canvas.setAttribute('aria-label', `${total} orders across ${labels.length} statuses`);
}

function highlightActiveNav() {
  const currentPath = window.location.pathname;
  document.querySelectorAll('.admin-nav__link').forEach((link) => {
    const href = link.getAttribute('href');
    if (!href) return;
    const exactDashboard = href === '/admin' && currentPath === '/admin';
    const section = href !== '/admin' && currentPath.startsWith(href);
    if (exactDashboard || section) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
}

let dashboardChartEl = null;
let statusChartEl = null;

// Runs on first load AND after every htmx swap of #admin-content, since that swap brings in a
// fresh dashboard canvas / table / details block that this page-specific setup needs to attach to.
function initAdminPage() {
  highlightActiveNav();

  dashboardChartEl = document.querySelector('[data-dashboard-chart]');
  if (dashboardChartEl) drawDashboardChart(dashboardChartEl);

  statusChartEl = document.querySelector('[data-status-chart]');
  if (statusChartEl) drawStatusChart(statusChartEl);

  if (window.location.hash && /^#[A-Za-z0-9_-]+$/.test(window.location.hash)) {
    const target = document.querySelector(window.location.hash);
    if (target?.tagName === 'DETAILS') target.open = true;
    target?.scrollIntoView({ block: 'start' });
  }
}

initAdminPage();
document.addEventListener('htmx:afterSettle', initAdminPage);

let resizeTimer;
window.addEventListener('resize', () => {
  window.clearTimeout(resizeTimer);
  resizeTimer = window.setTimeout(() => {
    if (dashboardChartEl) drawDashboardChart(dashboardChartEl);
    if (statusChartEl) drawStatusChart(statusChartEl);
  }, 120);
});

window.addEventListener('farmthemechange', () => {
  if (dashboardChartEl) drawDashboardChart(dashboardChartEl);
  if (statusChartEl) drawStatusChart(statusChartEl);
});

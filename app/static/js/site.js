const navToggle = document.querySelector('[data-nav-toggle]');
const navLinks = document.querySelector('.nav-links, [data-nav-links]');
const navOverlay = document.querySelector('.nav-overlay, [data-nav-overlay]');
function setNav(open) {
  if (!navToggle || !navLinks) return;
  navToggle.setAttribute('aria-expanded', String(open));
  navLinks.classList.toggle('open', open);
  navOverlay.classList.toggle('open', open);
  document.body.classList.toggle('nav-open', open);
  if (open) navLinks.querySelector('a')?.focus();
}
navToggle?.addEventListener('click', () => setNav(navToggle.getAttribute('aria-expanded') !== 'true'));
navOverlay?.addEventListener('click', () => setNav(false));
navLinks?.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => setNav(false)));
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') setNav(false);
});

const cartBadge = document.querySelector('[data-cart-count]');
if (cartBadge) {
  fetch('/api/cart/count', { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
    .then((response) => (response.ok ? response.json() : Promise.reject(new Error('Cart unavailable'))))
    .then((data) => {
      const count = Number(data.count || 0);
      cartBadge.textContent = String(count);
      cartBadge.hidden = count === 0;
    })
    .catch(() => {
      cartBadge.hidden = true;
    });
}

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const THEME_KEY = 'farm-theme-mode';
function automaticTheme() {
  const hour = new Date().getHours();
  return hour >= 6 && hour < 19 ? 'day' : 'night';
}
function selectedThemeMode() {
  const saved = window.localStorage.getItem(THEME_KEY);
  return ['auto', 'day', 'night'].includes(saved) ? saved : 'auto';
}
function resolvedTheme(mode) { return mode === 'auto' ? automaticTheme() : mode; }
function updateThemeControls(theme) {
  document.querySelectorAll('[data-theme-toggle]').forEach((toggle) => {
    toggle.setAttribute('aria-pressed', String(theme === 'night'));
    const label = toggle.querySelector('[data-theme-label]');
    if (!label) return;
    const dayText = toggle.dataset.i18nDay || 'Day';
    const nightText = toggle.dataset.i18nNight || 'Night';
    label.textContent = theme === 'day' ? dayText : nightText;
  });
}
function applyTheme(mode, { animate = false } = {}) {
  const theme = resolvedTheme(mode);
  const root = document.documentElement;
  const overlay = document.querySelector('[data-theme-transition]');

  function commitTheme() {
    root.dataset.themeMode = mode;
    root.dataset.theme = theme;
    root.style.colorScheme = theme === 'night' ? 'dark' : 'light';
    updateThemeControls(theme);
    window.dispatchEvent(new CustomEvent('farmthemechange', { detail: { mode, theme } }));
  }

  if (animate && !reducedMotion && overlay) {
    // Always play the sunrise/sunset curtain sweep — this is the actual brand moment,
    // so it must not be skipped even on browsers that support the newer View Transitions API.
    const durationMs = parseFloat(getComputedStyle(root).getPropertyValue('--theme-transition-duration')) || 1500;
    overlay.dataset.toTheme = theme;
    overlay.classList.remove('is-active');
    void overlay.offsetWidth; // restart animation if triggered again mid-flight
    overlay.classList.add('is-active');
    // Commit the real theme partway through the sweep, while the curtain fully covers the screen,
    // so the swap itself is invisible and the reveal feels like the sky finishing its transition.
    window.setTimeout(commitTheme, durationMs * 0.42);
    window.setTimeout(() => overlay.classList.remove('is-active'), durationMs + 80);
  } else {
    commitTheme();
  }
}

applyTheme(selectedThemeMode());
// Single click, direct day<->night toggle — plays the sunrise/sunset sweep both ways.
// Delegated on document (not bound per-toggle) so it keeps working for the admin topbar's toggle
// even after htmx swaps #admin-content in and replaces that button with a fresh element.
document.addEventListener('click', (event) => {
  if (!event.target.closest('[data-theme-toggle]')) return;
  const next = resolvedTheme(selectedThemeMode()) === 'night' ? 'day' : 'night';
  window.localStorage.setItem(THEME_KEY, next);
  applyTheme(next, { animate: true });
});
window.setInterval(() => {
  if (selectedThemeMode() === 'auto') applyTheme('auto');
}, 60_000);

// Make Bhoomi Guide Launcher Draggable across the screen
(function initDraggableLauncher() {
  const launcher = document.querySelector('.guide-launcher');
  if (!launcher) return;

  let isDragging = false;
  let startX = 0, startY = 0;
  let initialLeft = 0, initialTop = 0;
  let hasMoved = false;

  function onPointerDown(e) {
    if (e.button && e.button !== 0) return;
    isDragging = true;
    hasMoved = false;
    startX = e.clientX || (e.touches && e.touches[0] ? e.touches[0].clientX : 0);
    startY = e.clientY || (e.touches && e.touches[0] ? e.touches[0].clientY : 0);

    const rect = launcher.getBoundingClientRect();
    initialLeft = rect.left;
    initialTop = rect.top;

    launcher.style.transition = 'none';

    document.addEventListener('mousemove', onPointerMove, { passive: false });
    document.addEventListener('mouseup', onPointerUp);
    document.addEventListener('touchmove', onPointerMove, { passive: false });
    document.addEventListener('touchend', onPointerUp);
  }

  function onPointerMove(e) {
    if (!isDragging) return;
    const currentX = e.clientX || (e.touches && e.touches[0] ? e.touches[0].clientX : 0);
    const currentY = e.clientY || (e.touches && e.touches[0] ? e.touches[0].clientY : 0);
    const dx = currentX - startX;
    const dy = currentY - startY;

    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
      hasMoved = true;
      e.preventDefault();
    }

    const newLeft = Math.max(10, Math.min(window.innerWidth - launcher.offsetWidth - 10, initialLeft + dx));
    const newTop = Math.max(10, Math.min(window.innerHeight - launcher.offsetHeight - 10, initialTop + dy));

    launcher.style.left = `${newLeft}px`;
    launcher.style.top = `${newTop}px`;
    launcher.style.right = 'auto';
    launcher.style.bottom = 'auto';
  }

  function onPointerUp() {
    if (!isDragging) return;
    isDragging = false;
    launcher.style.transition = 'transform 180ms ease, box-shadow 180ms ease';

    document.removeEventListener('mousemove', onPointerMove);
    document.removeEventListener('mouseup', onPointerUp);
    document.removeEventListener('touchmove', onPointerMove);
    document.removeEventListener('touchend', onPointerUp);

    if (hasMoved) {
      const clickBlocker = (evt) => {
        evt.stopImmediatePropagation();
        evt.preventDefault();
        launcher.removeEventListener('click', clickBlocker, true);
      };
      launcher.addEventListener('click', clickBlocker, true);
    }
  }

  launcher.addEventListener('mousedown', onPointerDown);
  launcher.addEventListener('touchstart', onPointerDown, { passive: true });
})();

document.querySelectorAll('[data-quantity-control]').forEach((control) => {
  const input = control.querySelector('input[type="number"]');
  const minus = control.querySelector('[data-quantity-minus]');
  const plus = control.querySelector('[data-quantity-plus]');
  if (!input) return;
  const clamp = (value) => {
    const min = Number(input.min || 1);
    const max = Number(input.max || 999);
    return Math.max(min, Math.min(max, value));
  };
  minus?.addEventListener('click', () => {
    input.value = String(clamp(Number(input.value || 1) - 1));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });
  plus?.addEventListener('click', () => {
    input.value = String(clamp(Number(input.value || 1) + 1));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });
  input.addEventListener('change', () => {
    input.value = String(clamp(Number(input.value || 1)));
  });
});

const variantForm = document.querySelector('[data-product-form]');
if (variantForm) {
  const price = document.querySelector('[data-product-price]');
  const mrp = document.querySelector('[data-product-mrp]');
  const stock = document.querySelector('[data-product-stock]');
  const quantityInput = variantForm.querySelector('input[name="quantity"]');
  const submit = variantForm.querySelector('button[type="submit"]');
  const updateVariant = (radio) => {
    if (!radio) return;
    const available = Number(radio.dataset.stock || 0);
    if (price) price.textContent = radio.dataset.price || '';
    if (mrp) {
      mrp.textContent = radio.dataset.mrp || '';
      mrp.hidden = !radio.dataset.mrp || radio.dataset.mrp === radio.dataset.price;
    }
    if (stock) {
      const inStockLabel = stock.dataset.i18nInStock || 'In Stock';
      const outOfStockLabel = stock.dataset.i18nOutOfStock || 'Currently out of stock';
      stock.textContent = available > 0 ? inStockLabel : outOfStockLabel;
      stock.classList.toggle('stock-indicator--out', available <= 0);
    }
    if (quantityInput) {
      quantityInput.max = String(Math.max(available, 1));
      if (Number(quantityInput.value) > available && available > 0) quantityInput.value = String(available);
    }
    if (submit) {
      submit.disabled = available <= 0;
      submit.textContent = available > 0 ? 'Add to cart' : 'Out of stock';
    }
  };
  variantForm.querySelectorAll('input[name="variant_id"]').forEach((radio) => {
    radio.addEventListener('change', () => updateVariant(radio));
  });
  updateVariant(variantForm.querySelector('input[name="variant_id"]:checked'));
}

document.querySelectorAll('[data-tabs]').forEach((tabs) => {
  const buttons = [...tabs.querySelectorAll('[role="tab"]')];
  const panels = [...tabs.querySelectorAll('[role="tabpanel"]')];
  const activate = (button) => {
    buttons.forEach((item) => item.setAttribute('aria-selected', String(item === button)));
    panels.forEach((panel) => {
      panel.hidden = panel.id !== button.getAttribute('aria-controls');
    });
  };
  buttons.forEach((button, index) => {
    button.addEventListener('click', () => activate(button));
    button.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === 'ArrowRight' ? (index + 1) % buttons.length : (index - 1 + buttons.length) % buttons.length;
      buttons[next].focus();
      activate(buttons[next]);
    });
  });
});

const filterToggle = document.querySelector('[data-filter-toggle]');
const filterPanel = document.querySelector('[data-filter-panel]');
filterToggle?.addEventListener('click', () => {
  const open = filterToggle.getAttribute('aria-expanded') !== 'true';
  filterToggle.setAttribute('aria-expanded', String(open));
  filterPanel?.classList.toggle('open', open);
});

const paymentRadios = document.querySelectorAll('input[name="payment_method"]');
const upiPanel = document.querySelector('[data-upi-panel]');
const upiReference = document.querySelector('input[name="payment_reference"]');
function updatePaymentPanel() {
  const selected = document.querySelector('input[name="payment_method"]:checked');
  const show = selected?.value === 'manual_upi';
  if (upiPanel) upiPanel.hidden = !show;
  if (upiReference) upiReference.required = Boolean(show);
}
paymentRadios.forEach((radio) => radio.addEventListener('change', updatePaymentPanel));
updatePaymentPanel();

// Delegated for the same reason as the theme toggle above — admin forms inside #admin-content
// are freshly rendered on every htmx swap, so a per-form listener bound once at load would miss them.
document.addEventListener('submit', (event) => {
  const form = event.target.closest('form[data-submit-lock]');
  if (!form) return;
  const button = form.querySelector('button[type="submit"]');
  if (!button || button.disabled) return;
  button.disabled = true;
  button.dataset.originalText = button.textContent || '';
  button.textContent = button.dataset.loadingText || 'Processing…';
});

const year = document.querySelector('[data-current-year]');
if (year) year.textContent = String(new Date().getFullYear());

const searchToggle = document.querySelector('[data-search-toggle]');
const searchPanel = document.querySelector('[data-search-panel]');
const searchClose = document.querySelector('[data-search-close]');
function setSearch(open) {
  if (!searchToggle || !searchPanel) return;
  searchToggle.setAttribute('aria-expanded', String(open));
  searchPanel.hidden = !open;
  if (open) searchPanel.querySelector('input[type="search"]')?.focus();
  else searchToggle.focus();
}
searchToggle?.addEventListener('click', () => setSearch(searchPanel?.hidden !== false));
searchClose?.addEventListener('click', () => setSearch(false));



document.querySelectorAll('[data-photo-carousel]').forEach((carousel) => {
  const slides = Array.from(carousel.querySelectorAll('[data-carousel-slide]'));
  const dots = Array.from(carousel.querySelectorAll('[data-carousel-dot]'));
  const prevButton = carousel.querySelector('[data-carousel-prev]');
  const nextButton = carousel.querySelector('[data-carousel-next]');
  if (slides.length < 2) return;

  let index = Math.max(0, slides.findIndex((slide) => slide.classList.contains('is-active')));
  let timer = null;

  function show(nextIndex) {
    index = (nextIndex + slides.length) % slides.length;
    slides.forEach((slide, position) => slide.classList.toggle('is-active', position === index));
    dots.forEach((dot, position) => {
      dot.classList.toggle('is-active', position === index);
      dot.setAttribute('aria-selected', position === index ? 'true' : 'false');
    });
  }

  function stopAutoplay() {
    if (timer) {
      window.clearInterval(timer);
      timer = null;
    }
  }

  function startAutoplay() {
    stopAutoplay();
    if (reducedMotion) return;
    timer = window.setInterval(() => show(index + 1), 5500);
  }

  prevButton?.addEventListener('click', () => { show(index - 1); startAutoplay(); });
  nextButton?.addEventListener('click', () => { show(index + 1); startAutoplay(); });
  dots.forEach((dot, position) => dot.addEventListener('click', () => { show(position); startAutoplay(); }));
  carousel.addEventListener('mouseenter', stopAutoplay);
  carousel.addEventListener('mouseleave', startAutoplay);
  carousel.addEventListener('focusin', stopAutoplay);
  carousel.addEventListener('focusout', startAutoplay);

  show(index);
  startAutoplay();
});

document.querySelectorAll('[data-card-carousel]').forEach((carousel) => {
  const track = carousel.querySelector('[data-card-carousel-track]');
  const prevButton = carousel.querySelector('[data-carousel-prev]');
  const nextButton = carousel.querySelector('[data-carousel-next]');
  if (!track) return;

  function cardWidth() {
    const card = track.querySelector(':scope > *');
    return card ? card.getBoundingClientRect().width + 18 : track.clientWidth;
  }

  function atEnd() {
    return track.scrollLeft + track.clientWidth >= track.scrollWidth - 4;
  }

  function step(direction) {
    if (direction > 0 && atEnd()) {
      track.scrollTo({ left: 0, behavior: 'smooth' });
      return;
    }
    track.scrollBy({ left: direction * cardWidth(), behavior: 'smooth' });
  }

  let timer = null;
  function stopAutoplay() {
    if (timer) {
      window.clearInterval(timer);
      timer = null;
    }
  }
  function startAutoplay() {
    stopAutoplay();
    if (reducedMotion) return;
    timer = window.setInterval(() => step(1), 4500);
  }

  prevButton?.addEventListener('click', () => { step(-1); startAutoplay(); });
  nextButton?.addEventListener('click', () => { step(1); startAutoplay(); });
  carousel.addEventListener('mouseenter', stopAutoplay);
  carousel.addEventListener('mouseleave', startAutoplay);
  carousel.addEventListener('focusin', stopAutoplay);
  carousel.addEventListener('focusout', startAutoplay);
  track.addEventListener('touchstart', stopAutoplay, { passive: true });

  startAutoplay();
});

const guideToggle = document.querySelector('[data-guide-toggle]');
const guideDrawer = document.querySelector('[data-guide-drawer]');
const guideClose = document.querySelector('[data-guide-close]');
const guideOverlay = document.querySelector('[data-guide-overlay]');
const botMessages = guideDrawer?.querySelector('[data-bot-messages]');
const botForm = guideDrawer?.querySelector('[data-bot-form]');
const botInput = guideDrawer?.querySelector('[data-bot-input]');
const botSend = guideDrawer?.querySelector('[data-bot-send]');
const botReset = guideDrawer?.querySelector('[data-bot-reset]');
const botStatus = guideDrawer?.querySelector('[data-bot-status]');
const botPrompts = guideDrawer?.querySelector('[data-bot-prompts]');
const botHistory = [];
let botStatusLoaded = false;
let botWelcomeHTMLNode = botMessages?.firstElementChild?.cloneNode(true) || null;
let guideLastFocus = null;

async function refreshBotStatus() {
  if (botStatusLoaded || !botStatus) return;
  botStatusLoaded = true;
  try {
    const res = await fetch('/api/ai/status', { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
    if (!res.ok) return;
    const data = await res.json();
    const label = data.has_api_key ? 'Live AI · Website Grounded' : 'Website Guide · Ready';
    botStatus.replaceChildren();
    const dot = document.createElement('i');
    dot.setAttribute('aria-hidden', 'true');
    botStatus.appendChild(dot);
    botStatus.appendChild(document.createTextNode(label));
  } catch {
    // Keep default label offline.
  }
}

function appendBotMessage(role, text, links = [], sources = []) {
  if (!botMessages) return null;
  const wrap = document.createElement('div');
  wrap.className = `guide-msg guide-msg--${role === 'user' ? 'user' : 'bot'}`;
  const p = document.createElement('p');
  p.textContent = text;
  wrap.appendChild(p);
  if (Array.isArray(links) && links.length) {
    const linksRow = document.createElement('div');
    linksRow.className = 'guide-msg__links';
    links.forEach((item) => {
      if (!item || !item.href || !item.label) return;
      const a = document.createElement('a');
      a.href = String(item.href);
      a.textContent = String(item.label);
      linksRow.appendChild(a);
    });
    if (linksRow.childElementCount) wrap.appendChild(linksRow);
  }
  if (Array.isArray(sources) && sources.length) {
    const srcNote = document.createElement('small');
    srcNote.className = 'guide-msg__sources';
    srcNote.textContent = `Source: ${sources.join(', ')}`;
    wrap.appendChild(srcNote);
  }
  botMessages.appendChild(wrap);
  botMessages.scrollTop = botMessages.scrollHeight;
  return wrap;
}

function appendTypingIndicator() {
  if (!botMessages) return null;
  const wrap = document.createElement('div');
  wrap.className = 'guide-msg guide-msg--bot guide-msg--typing';
  wrap.setAttribute('aria-label', 'Thinking');
  for (let i = 0; i < 3; i += 1) {
    const dot = document.createElement('span');
    wrap.appendChild(dot);
  }
  botMessages.appendChild(wrap);
  botMessages.scrollTop = botMessages.scrollHeight;
  return wrap;
}

async function sendBotQuestion(rawText) {
  const question = String(rawText || '').trim();
  if (!question || !botInput || !botSend) return;
  appendBotMessage('user', question);
  botInput.value = '';
  botInput.style.height = 'auto';
  botSend.disabled = true;
  if (botPrompts) botPrompts.hidden = true;
  const typing = appendTypingIndicator();
  const csrf = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
  const locale = guideDrawer?.dataset.locale || 'en';
  try {
    const response = await fetch('/api/ai/chat', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        'X-CSRF-Token': csrf,
      },
      credentials: 'same-origin',
      body: JSON.stringify({ message: question, locale, history: botHistory.slice(-8) }),
    });
    const data = await response.json();
    typing?.remove();
    if (!response.ok) {
      appendBotMessage('bot', data.detail || 'Could not answer right now. Please try again.');
    } else {
      const reply = String(data.reply || '').trim() || 'How else can I help you with our store?';
      botHistory.push({ role: 'user', content: question }, { role: 'assistant', content: reply });
      appendBotMessage('bot', reply, data.links || [], data.sources || []);
    }
  } catch {
    typing?.remove();
    appendBotMessage('bot', 'Connection issue — please check your internet and try again.');
  } finally {
    botSend.disabled = false;
    botInput.focus();
  }
}

botForm?.addEventListener('submit', (event) => {
  event.preventDefault();
  sendBotQuestion(botInput?.value || '');
});

botInput?.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    sendBotQuestion(botInput.value);
  }
});

botInput?.addEventListener('input', () => {
  botInput.style.height = 'auto';
  botInput.style.height = `${Math.min(botInput.scrollHeight, 120)}px`;
});

botPrompts?.addEventListener('click', (event) => {
  const btn = event.target.closest('[data-bot-prompt]');
  if (!btn) return;
  sendBotQuestion(btn.dataset.botPrompt || btn.textContent || '');
});

botReset?.addEventListener('click', () => {
  if (!botMessages) return;
  botHistory.length = 0;
  botMessages.replaceChildren();
  if (botWelcomeHTMLNode) botMessages.appendChild(botWelcomeHTMLNode.cloneNode(true));
  if (botPrompts) botPrompts.hidden = false;
  botInput?.focus();
});

function setGuide(open) {
  if (!guideDrawer || !guideToggle || !guideOverlay) return;
  if (open) guideLastFocus = document.activeElement;
  guideDrawer.hidden = !open;
  guideOverlay.hidden = !open;
  guideToggle.setAttribute('aria-expanded', String(open));
  document.body.classList.toggle('guide-open', open);
  if (open) {
    refreshBotStatus();
    (botInput || guideClose)?.focus();
  } else if (guideLastFocus instanceof HTMLElement) {
    guideLastFocus.focus();
  }
}
guideToggle?.addEventListener('click', () => setGuide(guideDrawer?.hidden !== false));
guideClose?.addEventListener('click', () => setGuide(false));
guideOverlay?.addEventListener('click', () => setGuide(false));

document.addEventListener('click', (event) => {
  const toggleBtn = event.target.closest('[data-toggle-password]');
  if (!toggleBtn) return;
  const input = toggleBtn.closest('.login-password-wrap')?.querySelector('[data-password-input]');
  if (!input) return;
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  toggleBtn.textContent = show ? 'Hide' : 'Show';
  toggleBtn.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
});

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  if (guideDrawer && !guideDrawer.hidden) setGuide(false);
  if (searchPanel && !searchPanel.hidden) setSearch(false);
});


const printButton = document.querySelector('[data-print-document]');
printButton?.addEventListener('click', () => window.print());

const pincodeInput = document.querySelector('[data-pincode-input]');
const shippingBox = document.querySelector('[data-shipping-estimate]');
const shippingAmount = document.querySelector('[data-checkout-shipping]');
const checkoutTotal = document.querySelector('[data-checkout-total]');
let shippingTimer;
function formatMinor(value) {
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(Number(value || 0) / 100);
}
async function refreshShippingEstimate() {
  if (!pincodeInput || !shippingBox) return;
  const pincode = pincodeInput.value.replace(/\D/g, '').slice(0, 6);
  pincodeInput.value = pincode;
  if (pincode.length !== 6) {
    shippingBox.dataset.state = 'idle';
    shippingBox.querySelector('strong').textContent = 'Check delivery';
    shippingBox.querySelector('span').textContent = 'Enter a 6-digit pincode to verify serviceability and shipping.';
    if (shippingAmount) shippingAmount.textContent = 'Check pincode';
    return;
  }
  shippingBox.dataset.state = 'loading';
  shippingBox.querySelector('strong').textContent = 'Checking pincode…';
  shippingBox.querySelector('span').textContent = 'Using configured service-area rules.';
  try {
    const response = await fetch(`/api/shipping/estimate?pincode=${encodeURIComponent(pincode)}`, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Shipping check failed');
    shippingBox.dataset.state = data.serviceable ? 'success' : 'error';
    shippingBox.querySelector('strong').textContent = data.serviceable ? (data.zone || 'Delivery available') : 'Delivery not configured';
    shippingBox.querySelector('span').textContent = data.message || '';
    if (shippingAmount) shippingAmount.textContent = data.serviceable ? data.shipping_display : 'Unavailable';
    const summary = document.querySelector('[data-checkout-summary]');
    const subtotalMinor = Number(summary?.dataset.subtotalMinor || 0);
    if (checkoutTotal && data.serviceable) checkoutTotal.textContent = formatMinor(subtotalMinor + Number(data.shipping_minor || 0));
  } catch (error) {
    shippingBox.dataset.state = 'error';
    shippingBox.querySelector('strong').textContent = 'Could not verify delivery';
    shippingBox.querySelector('span').textContent = error instanceof Error ? error.message : 'Try again.';
    if (shippingAmount) shippingAmount.textContent = 'Check failed';
  }
}
pincodeInput?.addEventListener('input', () => {
  window.clearTimeout(shippingTimer);
  shippingTimer = window.setTimeout(refreshShippingEstimate, 300);
});
if (pincodeInput?.value.length === 6) refreshShippingEstimate();

function closeAllDropdowns(exceptMenu = null) {
  document.querySelectorAll('.custom-select-container').forEach((cont) => {
    const menu = cont.querySelector('.custom-select-menu');
    const toggle = cont.querySelector('.custom-select-toggle');
    if (menu && menu !== exceptMenu) {
      menu.hidden = true;
      toggle?.setAttribute('aria-expanded', 'false');
      cont.classList.remove('is-open');
    }
  });

  document.querySelectorAll('[data-lang-picker]').forEach((picker) => {
    const menu = picker.querySelector('.lang-picker__menu');
    const toggle = picker.querySelector('.lang-picker__toggle');
    if (menu && menu !== exceptMenu) {
      menu.hidden = true;
      toggle?.setAttribute('aria-expanded', 'false');
    }
  });

  document.querySelectorAll('[data-nav-more]').forEach((picker) => {
    const menu = picker.querySelector('[data-nav-more-menu]');
    const toggle = picker.querySelector('[data-nav-more-toggle]');
    if (menu && menu !== exceptMenu) {
      menu.hidden = true;
      toggle?.setAttribute('aria-expanded', 'false');
    }
  });
}

function initCustomSelects() {
  document.querySelectorAll('form select:not([data-lang-select]):not([data-native-select])').forEach((select) => {
    if (select.dataset.customSelectInitialized) return;
    select.dataset.customSelectInitialized = 'true';

    select.style.position = 'absolute';
    select.style.width = '1px';
    select.style.height = '1px';
    select.style.padding = '0';
    select.style.margin = '-1px';
    select.style.overflow = 'hidden';
    select.style.clip = 'rect(0,0,0,0)';
    select.style.whiteSpace = 'nowrap';
    select.style.border = '0';

    const container = document.createElement('div');
    container.className = 'custom-select-container';

    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'custom-select-toggle';
    toggle.setAttribute('aria-haspopup', 'listbox');
    toggle.setAttribute('aria-expanded', 'false');

    const selectedOption = select.options[select.selectedIndex] || select.options[0];
    const textSpan = document.createElement('span');
    textSpan.className = 'custom-select-label';
    textSpan.textContent = selectedOption ? selectedOption.text : '';

    const arrowSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    arrowSvg.setAttribute('class', 'custom-select-arrow');
    arrowSvg.setAttribute('width', '10');
    arrowSvg.setAttribute('height', '6');
    arrowSvg.setAttribute('viewBox', '0 0 10 6');
    arrowSvg.setAttribute('fill', 'none');
    const arrowPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    arrowPath.setAttribute('d', 'M1 1L5 5L9 1');
    arrowPath.setAttribute('stroke', 'currentColor');
    arrowPath.setAttribute('stroke-width', '1.6');
    arrowPath.setAttribute('stroke-linecap', 'round');
    arrowPath.setAttribute('stroke-linejoin', 'round');
    arrowSvg.appendChild(arrowPath);

    toggle.appendChild(textSpan);
    toggle.appendChild(arrowSvg);

    const menu = document.createElement('div');
    menu.className = 'custom-select-menu';
    menu.hidden = true;

    function renderOptions() {
      menu.replaceChildren();
      Array.from(select.options).forEach((opt, idx) => {
        const item = document.createElement('div');
        item.className = 'custom-select-item' + (idx === select.selectedIndex ? ' is-selected' : '');
        item.setAttribute('role', 'option');
        item.dataset.value = opt.value;

        const itemText = document.createElement('span');
        itemText.textContent = opt.text;
        item.appendChild(itemText);

        if (idx === select.selectedIndex) {
          const check = document.createElement('span');
          check.className = 'custom-select-check';
          check.textContent = '✓';
          item.appendChild(check);
        }

        item.addEventListener('click', (event) => {
          event.stopPropagation();
          select.selectedIndex = idx;
          select.dispatchEvent(new Event('change', { bubbles: true }));
          textSpan.textContent = opt.text;
          renderOptions();
          setOpen(false);
        });

        menu.appendChild(item);
      });
    }

    function setOpen(open) {
      if (open) {
        closeAllDropdowns(menu);
      }
      toggle.setAttribute('aria-expanded', String(open));
      menu.hidden = !open;
      container.classList.toggle('is-open', open);
    }

    toggle.addEventListener('click', (event) => {
      event.stopPropagation();
      setOpen(menu.hidden);
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') setOpen(false);
    });

    select.addEventListener('change', () => {
      const cur = select.options[select.selectedIndex];
      if (cur) textSpan.textContent = cur.text;
      renderOptions();
    });

    renderOptions();

    select.parentNode.insertBefore(container, select);
    container.appendChild(select);
    container.appendChild(toggle);
    container.appendChild(menu);
  });
}

function initLangPicker() {
  document.querySelectorAll('[data-lang-picker]').forEach((picker) => {
    if (picker.dataset.langPickerInitialized) return;
    picker.dataset.langPickerInitialized = 'true';

    const toggle = picker.querySelector('.lang-picker__toggle');
    const menu = picker.querySelector('.lang-picker__menu');
    if (!toggle || !menu) return;

    function setOpen(open) {
      if (open) {
        closeAllDropdowns(menu);
      }
      toggle.setAttribute('aria-expanded', String(open));
      menu.hidden = !open;
    }

    toggle.addEventListener('click', (event) => {
      event.stopPropagation();
      setOpen(menu.hidden);
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') setOpen(false);
    });

    // Carousel-style attention loop: rotate the toggle's language name so
    // visitors notice more languages exist. Dropdown stays the selector.
    // Shows native names (EN, ಕನ್ನಡ, తెలుగు) — never bare codes.
    // Pauses on interaction, hidden tabs, and reduced-motion preference.
    const current = picker.querySelector('.lang-picker__current');
    const names = [...menu.querySelectorAll('.lang-picker__item')]
      .map((item) => {
        const code = item.querySelector('.lang-picker__code')?.textContent.trim() || '';
        const label = item.querySelector('.lang-picker__label')?.textContent.trim() || '';
        return code === 'EN' ? 'EN' : label || code;
      })
      .filter(Boolean);
    if (current && names.length > 1 && !reducedMotion) {
      let index = Math.max(0, names.indexOf(current.textContent.trim()));
      const homeName = names[index] || names[0];
      let timer = null;
      const start = () => {
        if (timer || !menu.hidden || document.hidden) return;
        timer = setInterval(() => {
          index = (index + 1) % names.length;
          current.textContent = names[index];
        }, 3000);
      };
      const stop = (restore) => {
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        if (restore) current.textContent = homeName;
      };
      toggle.addEventListener('click', () => stop(true));
      picker.addEventListener('pointerenter', () => stop(true));
      picker.addEventListener('pointerleave', () => {
        index = Math.max(0, names.indexOf(homeName));
        start();
      });
      picker.addEventListener('focusin', () => stop(true));
      picker.addEventListener('focusout', () => start());
      document.addEventListener('visibilitychange', () => {
        if (document.hidden) stop(false);
        else start();
      });
      start();
    }
  });
}

function initNavMore() {
  document.querySelectorAll('[data-nav-more]').forEach((picker) => {
    if (picker.dataset.navMoreInitialized) return;
    picker.dataset.navMoreInitialized = 'true';

    const toggle = picker.querySelector('[data-nav-more-toggle]');
    const menu = picker.querySelector('[data-nav-more-menu]');
    if (!toggle || !menu) return;

    function setOpen(open) {
      if (open) closeAllDropdowns(menu);
      toggle.setAttribute('aria-expanded', String(open));
      menu.hidden = !open;
    }

    toggle.addEventListener('click', (event) => {
      event.stopPropagation();
      setOpen(menu.hidden);
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') setOpen(false);
    });
  });
}

function initFooterCollapse() {
  document.querySelectorAll('[data-footer-toggle]').forEach((button) => {
    button.addEventListener('click', () => {
      const section = button.closest('[data-footer-section]');
      if (!section) return;
      const open = !section.classList.contains('open');
      section.classList.toggle('open', open);
      button.setAttribute('aria-expanded', String(open));
    });
  });
}

function initAuthExperience() { document.querySelectorAll('[data-auth-tabs]').forEach((root) => {
    const tabs = Array.from(root.querySelectorAll('[data-auth-tab]'));
    const panels = Array.from(root.querySelectorAll('[data-auth-panel]'));
    if (!tabs.length || !panels.length) return;

    function activate(name) {
      tabs.forEach((tab) => {
        const selected = tab.dataset.authTab === name;
        tab.setAttribute('aria-selected', String(selected));
        tab.tabIndex = selected ? 0 : -1;
      });
      panels.forEach((panel) => { panel.hidden = panel.dataset.authPanel !== name; });
    }

    tabs.forEach((tab) => tab.addEventListener('click', () => activate(tab.dataset.authTab)));
    root.querySelectorAll('[data-auth-switch]').forEach((button) => {
      button.addEventListener('click', () => activate(button.dataset.authSwitch));
    });
    activate(root.dataset.initialTab || 'email');
  });

  document.querySelectorAll('[data-otp-input]').forEach((input) => {
    input.addEventListener('input', () => { input.value = input.value.replace(/\D/g, '').slice(0, 6); });
  });
}

document.addEventListener('click', (event) => {
  if (!event.target.closest('.custom-select-container') && !event.target.closest('[data-lang-picker]') && !event.target.closest('[data-nav-more]')) {
    closeAllDropdowns();
  }
});

function initScrollReveal() {
  const targets = document.querySelectorAll(
    '.product-card, .audience-card, .content-card, .report-card, .section-title'
  );
  if (!targets.length) return;
  if (!('IntersectionObserver' in window) || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    targets.forEach((el) => el.classList.add('reveal-on-scroll', 'is-visible'));
    return;
  }
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add('is-visible');
      observer.unobserve(entry.target);
    });
  }, { threshold: 0.15, rootMargin: '0px 0px -40px 0px' });
  targets.forEach((el, i) => {
    el.classList.add('reveal-on-scroll');
    el.style.transitionDelay = `${Math.min(i % 6, 5) * 60}ms`;
    observer.observe(el);
  });
}

function initAllComponents() {
  initCustomSelects();
  initLangPicker();
  initNavMore();
  initFooterCollapse();
  initAuthExperience();
  initScrollReveal();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initAllComponents);
} else {
  initAllComponents();
}

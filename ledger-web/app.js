/*
 * 個人記帳本 單頁畫面。
 * 規格見 docs/前端串接.md。連線設定只存後端 URL：localStorage 的 ledger.connection = { apiBaseUrl }。
 */
'use strict';

const STORAGE_KEY = 'ledger.connection';
const OFFLINE_MESSAGE = '目前連不上記帳服務';

const RECORD_KINDS = {
  expense: {
    categoriesPath: '/api/expense-categories',
    listPath: '/api/expenses',
    dateField: 'spent_on',
    dateLabel: '消費日',
    partyField: 'merchant',
    partyLabel: '商家',
    partyHint: '商家與備註至少填一個。',
    listTitle: '本月花費',
    submitLabel: '記一筆花費',
    emptyList: '本月還沒有花費',
    amountClass: 'amount-out',
    sign: '−',
  },
  income: {
    categoriesPath: '/api/income-categories',
    listPath: '/api/incomes',
    dateField: 'received_on',
    dateLabel: '入帳日',
    partyField: 'source',
    partyLabel: '來源',
    partyHint: '來源與備註至少填一個。',
    listTitle: '本月入帳',
    submitLabel: '記一筆入帳',
    emptyList: '本月還沒有入帳',
    amountClass: 'amount-in',
    sign: '+',
  },
};

const ACCOUNT_KIND_LABELS = {
  cash: '現金',
  bank: '銀行',
  credit_card: '信用卡',
  broker: '證券交割戶',
};

const PRIZE_STATUS_LABELS = {
  unchecked: '未對獎',
  lost: '未中獎',
  won: '中獎',
  claimed: '已領獎',
  void: '作廢',
};

const VIEWS = ['home', 'record', 'invest', 'invoices'];

const state = {
  apiBaseUrl: null,
  view: 'home',
  loadSeq: 0, // 切換畫面時遞增，舊的請求回來就丟掉
  recordKind: 'expense',
  accounts: [],
  categories: [],
  records: [],
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------------------ */
/* 小工具                                                              */
/* ------------------------------------------------------------------ */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

/** 本地日期（不用 toISOString，避免 UTC 跨日）。 */
function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

function currentMonth() {
  const d = new Date();
  const y = d.getFullYear();
  const m = d.getMonth() + 1;
  const last = new Date(y, m, 0).getDate();
  return {
    month: `${y}-${pad2(m)}`,
    label: `${y} 年 ${m} 月`,
    from: `${y}-${pad2(m)}-01`,
    to: `${y}-${pad2(m)}-${pad2(last)}`,
  };
}

const moneyFormat = new Intl.NumberFormat('zh-TW', {
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});
const quantityFormat = new Intl.NumberFormat('zh-TW', {
  minimumFractionDigits: 0,
  maximumFractionDigits: 6,
});

/** 回應的金額是字串，例如 "1630.0000"。只在顯示時轉成數字。 */
function formatMoney(value, currency = 'TWD') {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  const prefix = currency === 'TWD' ? 'NT$' : currency;
  return `${prefix} ${moneyFormat.format(n)}`;
}

function formatQuantity(value) {
  const n = Number(value);
  return Number.isFinite(n) ? quantityFormat.format(n) : '—';
}

/* ------------------------------------------------------------------ */
/* 連線設定                                                            */
/* ------------------------------------------------------------------ */

/**
 * 整理後端 URL。只接受 http、https。
 * localhost:5000 改成 127.0.0.1:5000：macOS 的隔空播放接收器聽在 [::1]:5000，
 * 用 localhost 可能先連到它，得到沒有 CORS 標頭的 403。路徑與協定維持原樣。
 */
function normalizeBaseUrl(raw) {
  let url;
  try {
    url = new URL(String(raw).trim());
  } catch {
    return null;
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
  if (url.hostname === 'localhost' && url.port === '5000') {
    url.hostname = '127.0.0.1';
  }
  const path = url.pathname.replace(/\/+$/, '');
  return url.origin + path;
}

function loadConnection() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
    return saved && typeof saved.apiBaseUrl === 'string' ? normalizeBaseUrl(saved.apiBaseUrl) : null;
  } catch {
    return null;
  }
}

function saveConnection(apiBaseUrl) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ apiBaseUrl }));
}

function clearConnection() {
  localStorage.removeItem(STORAGE_KEY);
  state.apiBaseUrl = null;
  state.loadSeq += 1;
  $('connect-url').value = '';
  showConnectScreen('');
}

/* ------------------------------------------------------------------ */
/* API                                                                 */
/* ------------------------------------------------------------------ */

class ApiError extends Error {
  constructor(message, code) {
    super(message);
    this.code = code;
  }
}

/**
 * 呼叫 API，回傳整個 { code, message, data }。
 * - GET 加 _t=毫秒時間，且不帶 Content-Type，維持簡單請求、少一次預檢。
 * - 有正文才設 Content-Type: application/json。
 * - cache: 'no-store'：不要拿直接開過 API 時、沒有 CORS 標頭的舊回應來回答。
 */
async function request(path, { method = 'GET', query, body } = {}) {
  if (!state.apiBaseUrl) throw new ApiError(OFFLINE_MESSAGE, 0);

  const url = new URL(state.apiBaseUrl + path);
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== '') {
        url.searchParams.set(key, String(value));
      }
    }
  }
  if (method === 'GET') url.searchParams.set('_t', String(Date.now()));

  const init = { method, cache: 'no-store', mode: 'cors' };
  if (body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url.toString(), init);
  } catch {
    throw new ApiError(OFFLINE_MESSAGE, 0);
  }

  let json;
  try {
    json = await response.json();
  } catch {
    throw new ApiError(OFFLINE_MESSAGE, response.status);
  }
  if (!json || typeof json !== 'object' || !('code' in json) || !('message' in json)) {
    throw new ApiError(OFFLINE_MESSAGE, response.status);
  }
  if (!response.ok || (json.code !== 200 && json.code !== 201)) {
    throw new ApiError(json.message || OFFLINE_MESSAGE, json.code);
  }
  return json;
}

async function api(path, options) {
  return (await request(path, options)).data;
}

/** 客戶端不送 id、created_at、updated_at。 */
function cleanBody(body) {
  const out = {};
  for (const [key, value] of Object.entries(body)) {
    if (key === 'id' || key === 'created_at' || key === 'updated_at') continue;
    out[key] = value;
  }
  return out;
}

async function checkHealth() {
  const json = await request('/api/health');
  return json.code === 200 && json.data && json.data.status === 'ok';
}

/* ------------------------------------------------------------------ */
/* 畫面切換                                                            */
/* ------------------------------------------------------------------ */

function showConnectScreen(message) {
  $('shell').hidden = true;
  $('screen-connect').hidden = false;
  setConnectError(message);
  updateConnectButton();
}

function setConnectError(message) {
  const box = $('connect-error');
  box.textContent = message || '';
  box.hidden = !message;
}

function showShell() {
  $('screen-connect').hidden = true;
  $('shell').hidden = false;
  showView('home');
}

function showBanner(message) {
  const banner = $('banner');
  banner.textContent = message || '';
  banner.hidden = !message;
}

function showError(err) {
  showBanner(err instanceof ApiError ? err.message : OFFLINE_MESSAGE);
}

function showView(view) {
  if (!VIEWS.includes(view)) view = 'home';
  state.view = view;
  state.loadSeq += 1;
  showBanner('');

  for (const name of VIEWS) {
    $(`view-${name}`).hidden = name !== view;
  }
  for (const tab of document.querySelectorAll('.tab')) {
    if (tab.dataset.view === view) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  }
  $('topbar-title').textContent = $(`view-${view}`).dataset.title;
  window.scrollTo(0, 0);

  const loaders = { home: loadHome, record: loadRecord, invest: loadInvest, invoices: loadInvoices };
  loaders[view]();
}

/** 回傳一個檢查函式：畫面換過或重新載入後回 false，舊結果就不要畫。 */
function currentLoad() {
  const seq = state.loadSeq;
  return () => seq === state.loadSeq;
}

function emptyItem(text) {
  return el('li', 'empty', text);
}

function setBusy(button, busy, busyText) {
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = busyText;
    button.disabled = true;
  } else {
    button.textContent = button.dataset.label || button.textContent;
    button.disabled = false;
  }
}

/* ------------------------------------------------------------------ */
/* 首頁                                                                */
/* ------------------------------------------------------------------ */

async function loadHome() {
  const alive = currentLoad();
  const month = currentMonth();
  $('summary-month').textContent = `本月（${month.label}）`;
  $('summary-income').textContent = '…';
  $('summary-expense').textContent = '…';

  const [summary, accounts] = await Promise.allSettled([
    api('/api/summary', { query: { month: month.month } }),
    api('/api/accounts'),
  ]);
  if (!alive()) return;

  if (summary.status === 'fulfilled') {
    $('summary-income').textContent = formatMoney(summary.value.income_twd);
    $('summary-expense').textContent = formatMoney(summary.value.expense_twd);
  } else {
    $('summary-income').textContent = '—';
    $('summary-expense').textContent = '—';
    showError(summary.reason);
  }

  if (accounts.status === 'fulfilled') {
    state.accounts = accounts.value;
    renderAccounts(alive);
  } else {
    $('account-list').replaceChildren();
    $('account-form').hidden = true;
    showError(accounts.reason);
  }
}

function renderAccounts(alive) {
  const list = $('account-list');
  list.replaceChildren();
  $('account-form').hidden = state.accounts.length > 0;

  for (const account of state.accounts) {
    const row = el('li', 'row');
    const main = el('div', 'row-main');
    main.append(
      el('p', 'row-title', account.name),
      el('p', 'row-sub', ACCOUNT_KIND_LABELS[account.kind] || account.kind),
    );
    const amount = el('span', 'amount', '…');
    row.append(main, amount);
    list.append(row);

    api(`/api/accounts/${account.id}/balance`)
      .then((balance) => {
        if (!alive()) return;
        // 外幣帳戶期初不是 0 時，balance_twd 為 null（期初沒有匯率）。
        amount.textContent = formatMoney(balance.balance_twd);
      })
      .catch((err) => {
        if (!alive()) return;
        amount.textContent = '—';
        showError(err);
      });
  }
}

async function onCreateAccount(event) {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const button = form.querySelector('button[type="submit"]');
  const name = form.elements.name.value.trim();
  const opening = form.elements.opening_balance.value.trim();

  const body = { name, kind: 'cash' };
  if (opening !== '') body.opening_balance = Number(opening);

  setBusy(button, true, '建立中…');
  try {
    await api('/api/accounts', { method: 'POST', body: cleanBody(body) });
    showBanner('');
    await loadHome();
  } catch (err) {
    showError(err);
  } finally {
    setBusy(button, false);
  }
}

/* ------------------------------------------------------------------ */
/* 記帳                                                                */
/* ------------------------------------------------------------------ */

function applyRecordKindLabels() {
  const cfg = RECORD_KINDS[state.recordKind];
  for (const seg of document.querySelectorAll('.segment')) {
    seg.setAttribute('aria-selected', String(seg.dataset.kind === state.recordKind));
  }
  $('record-date-label').textContent = cfg.dateLabel;
  $('record-party-label').textContent = cfg.partyLabel;
  $('record-party-hint').textContent = cfg.partyHint;
  $('record-submit').textContent = cfg.submitLabel;
  $('record-list-title').textContent = cfg.listTitle;
  $('category-hint').textContent =
    state.recordKind === 'expense' ? '還沒有花費分類，先建立一個，例如「餐飲」。'
                                   : '還沒有入帳分類，先建立一個，例如「薪水」。';
}

async function loadRecord(selectCategoryId) {
  const alive = currentLoad();
  const cfg = RECORD_KINDS[state.recordKind];
  const month = currentMonth();
  applyRecordKindLabels();

  const [accounts, categories, records] = await Promise.allSettled([
    api('/api/accounts'),
    api(cfg.categoriesPath),
    api(cfg.listPath, { query: { date_from: month.from, date_to: month.to } }),
  ]);
  if (!alive()) return;

  const failed = [accounts, categories, records].find((r) => r.status === 'rejected');
  if (failed) showError(failed.reason);

  state.accounts = accounts.status === 'fulfilled' ? accounts.value : [];
  state.categories = categories.status === 'fulfilled' ? categories.value : [];
  state.records = records.status === 'fulfilled' ? records.value : [];

  const loaded = accounts.status === 'fulfilled' && categories.status === 'fulfilled';
  const noAccount = loaded && state.accounts.length === 0;
  const noCategory = loaded && !noAccount && state.categories.length === 0;

  $('record-no-account').hidden = !noAccount;
  $('category-form').hidden = !noCategory;
  $('record-form').hidden = !loaded || noAccount || noCategory;

  if (!$('record-form').hidden) fillRecordForm(selectCategoryId);
  renderRecords();
}

function fillOptions(select, items, label, selectedId) {
  const previous = selectedId ?? select.value;
  select.replaceChildren();
  for (const item of items) {
    const option = el('option', null, label(item));
    option.value = String(item.id);
    select.append(option);
  }
  if (previous && items.some((i) => String(i.id) === String(previous))) {
    select.value = String(previous);
  }
}

function fillRecordForm(selectCategoryId) {
  const form = $('record-form');
  fillOptions(form.elements.category_id, state.categories, (c) => c.name, selectCategoryId);
  fillOptions(form.elements.account_id, state.accounts, (a) =>
    a.currency === 'TWD' ? a.name : `${a.name}（${a.currency}）`);
  if (!form.elements.date.value) form.elements.date.value = todayIso();
  updateFxField();
}

function selectedAccount() {
  const id = $('record-form').elements.account_id.value;
  return state.accounts.find((a) => String(a.id) === id) || null;
}

/** 帳戶不是台幣時才要填匯率；台幣固定送 1。 */
function updateFxField() {
  const account = selectedAccount();
  const foreign = Boolean(account && account.currency !== 'TWD');
  const input = $('record-form').elements.fx_rate_to_twd;
  $('record-fx-field').hidden = !foreign;
  input.required = foreign;
  if (!foreign) input.value = '';
}

function renderRecords() {
  const cfg = RECORD_KINDS[state.recordKind];
  const list = $('record-list');
  list.replaceChildren();
  if (state.records.length === 0) {
    list.append(emptyItem(cfg.emptyList));
    return;
  }
  const categoryName = new Map(state.categories.map((c) => [c.id, c.name]));
  const accountName = new Map(state.accounts.map((a) => [a.id, a.name]));

  for (const record of state.records) {
    const row = el('li', 'row');
    const main = el('div', 'row-main');
    const title = record[cfg.partyField] || record.note || categoryName.get(record.category_id) || '';
    const sub = [
      record[cfg.dateField],
      categoryName.get(record.category_id),
      accountName.get(record.account_id),
    ].filter(Boolean).join(' · ');
    main.append(el('p', 'row-title', title), el('p', 'row-sub', sub));
    const amount = el('span', `amount ${cfg.amountClass}`,
      `${cfg.sign}${formatMoney(record.amount, record.currency)}`);
    row.append(main, amount);
    list.append(row);
  }
}

async function onCreateRecord(event) {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;

  const cfg = RECORD_KINDS[state.recordKind];
  const kindAtSubmit = state.recordKind;
  const account = selectedAccount();
  if (!account) return;

  const f = form.elements;
  const party = f.party.value.trim();
  const note = f.note.value.trim();
  const body = {
    [cfg.dateField]: f.date.value,
    amount: Number(f.amount.value),
    currency: account.currency,
    fx_rate_to_twd: account.currency === 'TWD' ? 1 : Number(f.fx_rate_to_twd.value),
    category_id: Number(f.category_id.value),
    account_id: account.id,
  };
  if (party) body[cfg.partyField] = party;
  if (note) body.note = note;

  const button = $('record-submit');
  setBusy(button, true, '送出中…');
  try {
    const created = await api(cfg.listPath, { method: 'POST', body: cleanBody(body) });
    if (state.view !== 'record' || state.recordKind !== kindAtSubmit) return;
    showBanner('');
    state.records.unshift(created); // 新列放在本月清單最上方
    renderRecords();
    f.amount.value = '';
    f.party.value = '';
    f.note.value = '';
    f.amount.focus();
  } catch (err) {
    showError(err);
  } finally {
    setBusy(button, false);
    button.textContent = RECORD_KINDS[state.recordKind].submitLabel;
  }
}

async function onCreateCategory(event) {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const cfg = RECORD_KINDS[state.recordKind];
  const button = form.querySelector('button[type="submit"]');

  setBusy(button, true, '建立中…');
  try {
    const created = await api(cfg.categoriesPath, {
      method: 'POST',
      body: cleanBody({ name: form.elements.name.value.trim() }),
    });
    form.reset();
    showBanner('');
    state.loadSeq += 1;
    await loadRecord(created.id); // 分類建好後接著顯示記帳表單
  } catch (err) {
    showError(err);
  } finally {
    setBusy(button, false);
  }
}

function switchRecordKind(kind) {
  if (kind === state.recordKind) return;
  state.recordKind = kind;
  state.loadSeq += 1;
  showBanner('');
  const form = $('record-form');
  form.elements.category_id.replaceChildren();
  form.elements.party.value = '';
  form.elements.note.value = '';
  $('record-list').replaceChildren();
  loadRecord();
}

/* ------------------------------------------------------------------ */
/* 投資                                                                */
/* ------------------------------------------------------------------ */

/** 報價欄位名稱以後端實際回應為準；這裡依序找常見的名稱。 */
function readQuote(data) {
  if (!data || typeof data !== 'object') return null;
  const price = data.close_price ?? data.close ?? data.price ?? data.last_price ?? null;
  if (price === null || price === undefined) return null;
  const date = data.quoted_on ?? data.trade_date ?? data.traded_on ?? data.date ?? null;
  return { price, date };
}

async function loadInvest() {
  const alive = currentLoad();
  const list = $('instrument-list');
  list.replaceChildren(emptyItem('讀取中…'));

  let instruments;
  try {
    instruments = await api('/api/instruments');
  } catch (err) {
    if (!alive()) return;
    list.replaceChildren();
    showError(err);
    return;
  }
  if (!alive()) return;

  const stocks = instruments.filter((i) => i.market === 'tw_stock');
  list.replaceChildren();
  if (stocks.length === 0) {
    list.append(emptyItem('還沒有台股標的'));
    return;
  }

  for (const stock of stocks) {
    const row = el('li', 'row');
    const main = el('div', 'row-main');
    main.append(el('p', 'row-title', stock.name), el('p', 'row-sub', stock.symbol));
    const side = el('div', 'row-side');
    const holding = el('p', 'amount', '…');
    const quote = el('p', 'row-sub', '…');
    side.append(holding, quote);
    row.append(main, side);
    list.append(row);

    api(`/api/instruments/${stock.id}/holding`)
      .then((h) => {
        if (alive()) holding.textContent = `持有 ${formatQuantity(h.quantity)} 股`;
      })
      .catch((err) => {
        if (!alive()) return;
        holding.textContent = '—';
        showError(err);
      });

    api(`/api/instruments/${stock.id}/quote`)
      .then((data) => {
        if (!alive()) return;
        const q = readQuote(data);
        quote.textContent = q
          ? `報價 ${moneyFormat.format(Number(q.price))}${q.date ? `（${q.date}）` : ''}`
          : '還沒有報價';
      })
      .catch(() => {
        if (alive()) quote.textContent = '還沒有報價';
      });
  }
}

function countOf(value) {
  if (Array.isArray(value)) return value.length;
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function namesOf(value) {
  if (!Array.isArray(value)) return '';
  const names = value
    .map((v) => (typeof v === 'string' ? v : v && (v.symbol || v.name)))
    .filter(Boolean)
    .slice(0, 5);
  return names.length ? `（${names.join('、')}${value.length > names.length ? '…' : ''}）` : '';
}

function describeFetchResult(data) {
  const missing = countOf(data && data.missing);
  const skipped = countOf(data && data.skipped);
  const parts = [];
  if (missing > 0) parts.push(`${missing} 檔這次沒有抓到報價${namesOf(data.missing)}`);
  if (skipped > 0) parts.push(`${skipped} 檔略過${namesOf(data.skipped)}`);
  return parts.length ? `報價已更新，其中 ${parts.join('，')}。` : '報價已更新。';
}

async function onFetchQuotes() {
  const button = $('fetch-quotes');
  const result = $('fetch-result');
  result.hidden = true;
  setBusy(button, true, '抓取中…');
  try {
    const data = await api('/api/tw-stock-quotes/fetch', { method: 'POST' });
    if (state.view !== 'invest') return;
    showBanner('');
    result.textContent = describeFetchResult(data);
    result.hidden = false;
    state.loadSeq += 1;
    await loadInvest();
  } catch (err) {
    showError(err);
  } finally {
    setBusy(button, false);
  }
}

/* ------------------------------------------------------------------ */
/* 發票（只讀）                                                         */
/* ------------------------------------------------------------------ */

async function loadInvoices() {
  const alive = currentLoad();
  const list = $('invoice-list');
  list.replaceChildren(emptyItem('讀取中…'));

  let invoices;
  try {
    invoices = await api('/api/invoices');
  } catch (err) {
    if (!alive()) return;
    list.replaceChildren();
    showError(err);
    return;
  }
  if (!alive()) return;

  list.replaceChildren();
  if (invoices.length === 0) {
    list.append(emptyItem('還沒有發票'));
    return;
  }

  const sorted = [...invoices].sort((a, b) =>
    a.issued_on === b.issued_on ? b.id - a.id : (a.issued_on < b.issued_on ? 1 : -1));

  for (const invoice of sorted) {
    const row = el('li', 'row');
    const main = el('div', 'row-main');
    main.append(el('p', 'row-title', invoice.number), el('p', 'row-sub', invoice.issued_on));
    const side = el('div', 'row-side');
    const status = invoice.prize_status;
    side.append(
      el('p', 'amount', formatMoney(invoice.amount, invoice.currency)),
      el('span', `badge badge-${status}`, PRIZE_STATUS_LABELS[status] || status),
    );
    row.append(main, side);
    list.append(row);
  }
}

/* ------------------------------------------------------------------ */
/* 連線流程                                                            */
/* ------------------------------------------------------------------ */

function updateConnectButton() {
  $('connect-submit').disabled = normalizeBaseUrl($('connect-url').value) === null;
}

async function connect(apiBaseUrl) {
  state.apiBaseUrl = apiBaseUrl;
  const button = $('connect-submit');
  setConnectError('');
  setBusy(button, true, '連線中…');
  try {
    if (await checkHealth()) {
      showShell();
    } else {
      showConnectScreen(OFFLINE_MESSAGE);
    }
  } catch (err) {
    showConnectScreen(err instanceof ApiError ? err.message : OFFLINE_MESSAGE);
  } finally {
    setBusy(button, false);
    updateConnectButton();
  }
}

function onConnectSubmit(event) {
  event.preventDefault();
  const apiBaseUrl = normalizeBaseUrl($('connect-url').value);
  if (!apiBaseUrl) {
    setConnectError('請輸入 http 或 https 開頭的網址');
    return;
  }
  $('connect-url').value = apiBaseUrl;
  saveConnection(apiBaseUrl); // 只存後端 URL
  connect(apiBaseUrl);
}

/* ------------------------------------------------------------------ */
/* 啟動                                                                */
/* ------------------------------------------------------------------ */

function init() {
  $('connect-form').addEventListener('submit', onConnectSubmit);
  $('connect-url').addEventListener('input', () => {
    setConnectError('');
    updateConnectButton();
  });
  $('clear-connection').addEventListener('click', clearConnection);

  for (const tab of document.querySelectorAll('.tab')) {
    tab.addEventListener('click', () => showView(tab.dataset.view));
  }
  for (const seg of document.querySelectorAll('.segment')) {
    seg.addEventListener('click', () => switchRecordKind(seg.dataset.kind));
  }

  $('account-form').addEventListener('submit', onCreateAccount);
  $('category-form').addEventListener('submit', onCreateCategory);
  $('record-form').addEventListener('submit', onCreateRecord);
  $('record-form').elements.account_id.addEventListener('change', updateFxField);
  $('fetch-quotes').addEventListener('click', onFetchQuotes);

  // 已存過的連線：先重查一次健康檢查，通過才進首頁。
  const saved = loadConnection();
  if (saved) {
    $('connect-url').value = saved;
    showConnectScreen('');
    connect(saved);
  } else {
    showConnectScreen('');
  }
}

init();

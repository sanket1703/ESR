const $ = (id) => document.getElementById(id);
const searchInput = $('search-input');
const searchResults = $('search-results');
const searchSpinner = $('search-spinner');
const workspace = $('workspace');
const summaryCard = $('company-summary');
const runBtn = $('run-analysis-btn');
const runPanel = $('run-panel');
const stageList = $('stage-list');
const runProgressFill = $('run-progress-fill');
const runPercent = $('run-percent');
const report = $('report');

let currentCompany = null;   // /api/company/<symbol> response
let currentMemo = null;      // last /api/memo response

function debounce(fn, ms) {
  let t;
  const wrapped = (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
  wrapped.cancel = () => clearTimeout(t);
  return wrapped;
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

const fmt = (v, digits) => (v === null || v === undefined || Number.isNaN(v) ? '—' : digits === undefined ? String(v) : Number(v).toFixed(digits));
const signed = (v) => (v === null || v === undefined ? '—' : `${v >= 0 ? '+' : ''}${v}`);
const latestOf = (company) => company.history[company.history.length - 1];
/** The filing being analysed (?fy= picker); defaults to the latest. */
const focusOf = (company) => company.history.find((h) => h.fy === company.focus_fy) || latestOf(company);
const focusTalkWalk = (company) => company.talk_walk_trend.find((t) => t.fy === company.focus_fy)
  || company.talk_walk_trend[company.talk_walk_trend.length - 1] || {};

/** fetch + JSON with a readable error for non-2xx responses (incl. HTML error pages). */
async function fetchJson(url, opts) {
  const res = await fetch(url, opts);
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-JSON body, e.g. a 500 HTML page */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || `Server returned ${res.status}`);
    err.status = res.status;
    throw err;
  }
  if (data === null) throw new Error('Server returned an unreadable response');
  return data;
}

// ---------- page-level alert ----------
function showAlert(message) {
  $('app-alert-text').textContent = message;
  $('app-alert').hidden = false;
}
function hideAlert() { $('app-alert').hidden = true; }
$('app-alert-close').addEventListener('click', hideAlert);

// ---------- coverage stat (live, not hardcoded) ----------
async function loadCoverage() {
  const el = $('nav-coverage');
  try {
    const d = await fetchJson('/api/coverage');
    el.textContent = `${d.companies.toLocaleString('en-IN')} companies · ${d.fy_start} – ${d.fy_end}`;
  } catch (e) {
    el.textContent = 'Coverage unavailable';
  }
}
loadCoverage();

// ---------- search (combobox: keyboard nav, stale-response guard, empty/error states) ----------
let searchSeq = 0;
let searchRows = [];
let activeIndex = -1;

function setDropdownOpen(open) {
  searchResults.hidden = !open;
  searchInput.setAttribute('aria-expanded', String(open));
  if (!open) searchInput.removeAttribute('aria-activedescendant');
}

function renderSearchMessage(text, isError) {
  searchRows = []; activeIndex = -1;
  searchResults.innerHTML = `<li class="search-message${isError ? ' is-error' : ''}" role="presentation">${esc(text)}</li>`;
  setDropdownOpen(true);
}

function setActive(i) {
  const items = searchResults.querySelectorAll('li[role=option]');
  if (!items.length) return;
  activeIndex = (i + items.length) % items.length;
  items.forEach((li, j) => li.classList.toggle('is-active', j === activeIndex));
  const li = items[activeIndex];
  li.scrollIntoView({ block: 'nearest' });
  searchInput.setAttribute('aria-activedescendant', li.id);
}

async function searchCompanies(q) {
  const seq = ++searchSeq;
  searchSpinner.hidden = false;
  let rows;
  try {
    rows = await fetchJson(`/api/companies?q=${encodeURIComponent(q)}`);
  } catch (e) {
    if (seq === searchSeq) { searchSpinner.hidden = true; renderSearchMessage(`Search failed: ${e.message}`, true); }
    return;
  }
  if (seq !== searchSeq) return; // a newer keystroke superseded this response
  searchSpinner.hidden = true;
  if (rows.length === 0) { renderSearchMessage(`No companies match “${q}”`); return; }

  searchRows = rows;
  searchResults.innerHTML = rows.map((r, i) => `
    <li role="option" id="search-opt-${i}" data-index="${i}">
      <span><strong>${esc(r.company)}</strong><br><span class="muted small mono">${esc(r.symbol)} · ${esc(r.sector)} · ${esc(r.latest_fy)}</span></span>
      <span class="tag-band band-${esc(r.latest_band)}">${esc(r.latest_band)} · ${fmt(r.latest_grs, 1)}</span>
    </li>`).join('');
  setDropdownOpen(true);
  setActive(0);
}

function pickResult(i) {
  const r = searchRows[i];
  if (!r) return;
  setDropdownOpen(false);
  searchInput.value = r.company;
  selectCompany(r.symbol);
}

const debouncedSearch = debounce((q) => searchCompanies(q), 200);

searchInput.addEventListener('input', () => {
  const q = searchInput.value.trim();
  if (q.length < 2) {
    debouncedSearch.cancel();
    searchSeq++; // drop any in-flight response
    searchSpinner.hidden = true;
    searchRows = [];
    setDropdownOpen(false);
    return;
  }
  debouncedSearch(q);
});

searchInput.addEventListener('keydown', (e) => {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    if (searchResults.hidden && searchRows.length) setDropdownOpen(true);
    e.preventDefault();
    setActive(activeIndex + (e.key === 'ArrowDown' ? 1 : -1));
  } else if (e.key === 'Enter') {
    e.preventDefault();
    if (!searchResults.hidden && activeIndex >= 0) pickResult(activeIndex);
    else if (searchInput.value.trim().length >= 2) { debouncedSearch.cancel(); searchCompanies(searchInput.value.trim()); }
  } else if (e.key === 'Escape' && !searchResults.hidden) {
    e.preventDefault(); // first Escape only closes the list; Chrome would otherwise also clear the typed text
    setDropdownOpen(false);
  }
});

searchInput.addEventListener('focus', () => {
  if (searchRows.length && searchInput.value.trim().length >= 2) setDropdownOpen(true);
});

searchResults.addEventListener('mousedown', (e) => e.preventDefault()); // keep input focus while clicking
searchResults.addEventListener('click', (e) => {
  const li = e.target.closest('li[role=option]');
  if (li) pickResult(Number(li.dataset.index));
});

document.addEventListener('click', (e) => {
  if (!searchResults.contains(e.target) && e.target !== searchInput) setDropdownOpen(false);
});

// ---------- select a company: show summary + CTA, defer the heavy work until "Run full analysis" ----------
let selectSeq = 0;

async function selectCompany(symbol, { pushHistory = true, fy = null } = {}) {
  abortRun('superseded'); // a run for the previous company must not keep writing into this one
  const seq = ++selectSeq;
  hideAlert();
  if (currentCompany) summaryCard.classList.add('is-loading');
  runBtn.disabled = true;

  let data;
  try {
    data = await fetchJson(`/api/company/${encodeURIComponent(symbol)}${fy ? `?fy=${encodeURIComponent(fy)}` : ''}`);
  } catch (e) {
    if (seq !== selectSeq) return;
    summaryCard.classList.remove('is-loading');
    runBtn.disabled = !currentCompany;
    showAlert(e.status === 404 ? (fy ? e.message : `No filings found for “${symbol}” in the dataset.`) : `Couldn't load ${symbol}: ${e.message}`);
    return;
  }
  if (seq !== selectSeq) return;

  currentCompany = data;
  currentMemo = null;
  summaryCard.classList.remove('is-loading');
  runBtn.disabled = false;
  workspace.hidden = false;
  report.hidden = true;
  runPanel.hidden = true;
  resetReportView();

  $('c-sector').textContent = data.sector;
  $('c-name').textContent = data.company;
  $('c-symbol').textContent = `${data.symbol} · ${data.fys.length > 1 ? `${data.fys.length} filings` : '1 filing'}`;
  $('fy-select').innerHTML = data.fys.slice().reverse().map((f) =>
    `<option value="${esc(f)}"${f === data.focus_fy ? ' selected' : ''}>${esc(f)}${f === data.latest_fy ? ' (latest)' : ''}</option>`).join('');
  $('fy-select').disabled = data.fys.length < 2;
  window.onCompanyLoaded?.(data);
  const latest = focusOf(data);
  $('c-score-num').textContent = fmt(latest.GRS, 1);
  $('c-score-band').textContent = latest.band;
  $('c-latest-badge').className = `score-badge band-${latest.band}`;
  document.title = `${data.company} — GRS Explorer`;

  const hash = companyHash(data.symbol, data.focus_fy === data.latest_fy ? null : data.focus_fy);
  if (pushHistory && location.hash !== hash) history.pushState({ symbol: data.symbol }, '', hash);
  window.noteRouted?.(); // tell the router this hash is already handled
  workspace.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// deep links: #TATASTEEL (latest filing) or #TATASTEEL/FY2023-24. Routing itself lives in views.js.
function companyHash(symbol, fy) { return `#${encodeURIComponent(symbol)}${fy ? `/${encodeURIComponent(fy)}` : ''}`; }

$('fy-select').addEventListener('change', (e) => {
  if (currentCompany) selectCompany(currentCompany.symbol, { fy: e.target.value });
});

// ---------- staged progress runner ----------
function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(new DOMException('Aborted', 'AbortError')); return; }
    const t = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => { clearTimeout(t); reject(new DOMException('Aborted', 'AbortError')); }, { once: true });
  });
}

const ICONS = {
  database: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5"/><path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3"/></svg>',
  chart: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><path d="M18 17V9M13 17V5M8 17v-4"/></svg>',
  scale: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3v18M3 7h18M5 7l-3 6a3 3 0 0 0 6 0zM19 7l-3 6a3 3 0 0 0 6 0z"/></svg>',
  text: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h10M4 18h13"/></svg>',
  shield: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2 4 5v6c0 5 3.4 9 8 11 4.6-2 8-6 8-11V5z"/><path d="m9 12 2 2 4-4"/></svg>',
  doc: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 13h6M9 17h6"/></svg>',
  check: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
  layers: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m12 2 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5M3 17l9 5 9-5"/></svg>',
  x: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>',
  warn: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9 1.9 18a2 2 0 0 0 1.7 3h16.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/></svg>',
};

// Each stage's `secs` is an approximate wall-clock estimate for the deterministic
// path (no external LLM call) — used to show "usually takes ~Ns" so a still-active
// spinner never reads as stuck. `timeout` is the hard ceiling before the stage is
// treated as failed, so a real hang surfaces as an error instead of spinning forever.
// Tables are filled during the run; charts are drawn lazily once their tab is visible
// (Chart.js can't measure a canvas inside a hidden panel).
function buildStages(symbol, fy) {
  let data = null; // this run's own copy; only published to currentCompany if the run completes
  return [
    { id: 'evidence', label: 'Fetching filing evidence', detail: 'BRSR XBRL, KPI panel, claim sentences', color: '#2f6fed', icon: 'database', secs: 0.4, timeout: 10000,
      run: async (signal) => { data = await fetchJson(`/api/company/${encodeURIComponent(symbol)}?fy=${encodeURIComponent(fy)}`, { signal }); } },
    { id: 'scoring', label: 'Scoring model & SHAP drivers', detail: 'Unconstrained XGBoost + SHAP attribution', color: '#8b5cf6', icon: 'chart', secs: 0.4, timeout: 5000,
      run: async (signal) => { assertChartLoaded(); renderKpiStrip(data); await wait(300, signal); } },
    { id: 'flags', label: 'Running red-flag checks', detail: 'Restatements, unit errors, contradictions, assurance', color: '#d1453d', icon: 'warn', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderRedFlags(data.red_flags); await wait(250, signal); } },
    { id: 'talkwalk', label: 'Mapping talk vs. walk divergence', detail: 'Sector-relative claims vs. measured performance', color: '#e0507a', icon: 'chart', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderTalkWalkBadges(data); renderYoY(data); await wait(250, signal); } },
    { id: 'features', label: 'Expanding full feature panel', detail: 'Every model input, signed by SHAP contribution', color: '#7c3aed', icon: 'layers', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderFeaturesTable(data.all_features); await wait(250, signal); } },
    { id: 'kpi', label: 'Benchmarking sector KPIs', detail: 'Vs. peer median within sector-year', color: '#0ea5a4', icon: 'scale', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderKpiTable(data.kpis); await wait(250, signal); } },
    { id: 'peers', label: 'Ranking against sector peers', detail: 'GRS distribution across the sector-year cohort', color: '#0284c7', icon: 'scale', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderSectorRankText(data.sector_distribution); await wait(250, signal); } },
    { id: 'claims', label: 'Scanning claim language', detail: 'Hedges, puffery, vagueness, specificity', color: '#c2790f', icon: 'text', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderClaimsTable(data.claims); renderClaimStatTiles(data.claim_breakdown); await wait(250, signal); } },
    { id: 'verify', label: 'Verifying numeric claims', detail: 'Cross-checked against filed XBRL data', color: '#d1453d', icon: 'shield', secs: 0.3, timeout: 5000,
      run: async (signal) => { renderVerifications(data.verifications); await wait(200, signal); } },
    { id: 'memo', label: 'Generating auditor memo', detail: 'Deterministic, grounded in the evidence pack', color: '#5850ec', icon: 'doc', secs: 0.6, timeout: 15000,
      run: async (signal) => { await generateMemo({ provider: 'offline' }, signal, data); } },
    { id: 'guard', label: 'Running grounding guard', detail: 'Checks every figure traces to the evidence pack', color: '#0f9d6e', icon: 'shield', secs: 0.2, timeout: 5000,
      run: async (signal) => { await wait(150, signal); } },
    { id: 'assemble', label: 'Assembling report', detail: 'Charts, tables and memo compiled', color: '#5b6b82', icon: 'layers', secs: 0.2, timeout: 5000,
      run: async (signal) => { currentCompany = data; markChartsDirty(); await wait(150, signal); } },
  ];
}

function renderStageList(stages) {
  stageList.innerHTML = stages.map((s) => `
    <li class="stage-item" id="stage-${s.id}" style="--stage-color: ${s.color}">
      <span class="stage-icon">${ICONS[s.icon]}</span>
      <span class="stage-body">
        <div class="stage-label">${esc(s.label)}</div>
        <div class="stage-detail">${esc(s.detail)} <span class="stage-estimate">· ~${s.secs}s</span></div>
      </span>
    </li>`).join('');
}

function setStageState(stage, state, message) {
  const el = $(`stage-${stage.id}`);
  el.classList.remove('is-active', 'is-done', 'is-stopped', 'is-error');
  el.classList.add(`is-${state}`);
  const icon = el.querySelector('.stage-icon');
  const detailEl = el.querySelector('.stage-detail');
  if (state === 'active') icon.innerHTML = '<span class="spinner spinner-stage"></span>';
  else if (state === 'done') icon.innerHTML = ICONS.check;
  else if (state === 'stopped') { icon.innerHTML = ICONS.x; detailEl.textContent = message || 'Stopped by you'; }
  else if (state === 'error') { icon.innerHTML = ICONS.warn; detailEl.textContent = message || 'Something went wrong'; }
}

/** Race a stage's run() against its own timeout; a timeout aborts the shared
 *  controller too, so any in-flight fetch inside the stage is actually cancelled. */
function runStageWithTimeout(stage, controller) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      const err = new Error(`Timed out after ${(stage.timeout / 1000).toFixed(0)}s — the server may be slow or unresponsive`);
      err.name = 'TimeoutError';
      reject(err);
      controller.abort('timeout');
    }, stage.timeout);
    stage.run(controller.signal).then(
      (v) => { clearTimeout(timer); resolve(v); },
      (e) => { clearTimeout(timer); reject(e); },
    );
  });
}

let runController = null;
let runTimerHandle = null;
const stopRunBtn = $('stop-run-btn');
const STOP_RUN_BTN_HTML = stopRunBtn.innerHTML;

function abortRun(reason) { runController?.abort(reason); }

function startElapsedTimer() {
  const start = performance.now();
  const el = $('run-elapsed');
  el.textContent = '0.0s';
  runTimerHandle = setInterval(() => { el.textContent = `${((performance.now() - start) / 1000).toFixed(1)}s`; }, 100);
}

function stopElapsedTimer() {
  clearInterval(runTimerHandle);
  runTimerHandle = null;
}

/** Returns 'done' | 'stopped' | 'superseded' | 'error'. */
async function runStages(stages) {
  const controller = new AbortController();
  runController = controller;
  const totalSecs = stages.reduce((s, x) => s + x.secs, 0);

  runPanel.hidden = false;
  runPanel.classList.remove('is-failed');
  stopRunBtn.hidden = false;
  stopRunBtn.disabled = false;
  stopRunBtn.innerHTML = STOP_RUN_BTN_HTML;
  $('run-estimate').textContent = `Usually finishes in about ${totalSecs.toFixed(0)}–${(totalSecs + 2).toFixed(0)} seconds.`;
  renderStageList(stages);
  runProgressFill.style.width = '0%';
  runPercent.textContent = '0%';
  startElapsedTimer();

  let outcome = 'done';
  let failedAt = -1;
  let errorMessage = '';
  try {
    for (let i = 0; i < stages.length; i++) {
      setStageState(stages[i], 'active');
      try {
        if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError');
        await runStageWithTimeout(stages[i], controller);
      } catch (err) {
        failedAt = i;
        if (err.name === 'TimeoutError' || controller.signal.reason === 'timeout') {
          outcome = 'error'; errorMessage = err.name === 'TimeoutError' ? err.message : 'Timed out';
        } else if (err.name === 'AbortError' || controller.signal.aborted) {
          outcome = controller.signal.reason === 'superseded' ? 'superseded' : 'stopped';
        } else {
          outcome = 'error'; errorMessage = err.message || 'Something went wrong';
          console.error('GRS Explorer stage failed:', stages[i].id, err);
        }
        break;
      }
      setStageState(stages[i], 'done');
      const pct = Math.round(((i + 1) / stages.length) * 100);
      runProgressFill.style.width = `${pct}%`;
      runPercent.textContent = `${pct}%`;
    }
  } finally {
    stopElapsedTimer();
    stopRunBtn.hidden = true;
    if (runController === controller) runController = null;
  }

  if (outcome === 'superseded') { runPanel.hidden = true; return outcome; }
  if (outcome !== 'done') {
    setStageState(stages[failedAt], outcome, outcome === 'error' ? errorMessage : undefined);
    runPercent.textContent = outcome === 'error' ? 'Failed' : 'Stopped';
    if (outcome === 'error') {
      // keep the failed stage on screen so the reason stays readable
      runPanel.classList.add('is-failed');
      $('run-estimate').textContent = 'The analysis did not finish. Fix the issue below and press “Run full analysis” to retry.';
    } else {
      await wait(900);
      if (!runController) runPanel.hidden = true;
    }
    return outcome;
  }

  const guardDetail = document.querySelector('#stage-guard .stage-detail');
  if (currentMemo) {
    guardDetail.textContent = currentMemo.guard_issues?.length
      ? `Flagged: ${currentMemo.guard_issues.join('; ')}` : 'Passed — every figure traces to the evidence pack';
  }
  await wait(400);
  runPanel.hidden = true;
  return outcome;
}

stopRunBtn.addEventListener('click', () => {
  stopRunBtn.disabled = true;
  stopRunBtn.textContent = 'Stopping…';
  abortRun('user');
});

// ---------- Run full analysis: staged, visible progress, then reveal the report ----------
runBtn.addEventListener('click', async () => {
  if (!currentCompany || runController) return;
  const symbol = currentCompany.symbol;
  hideAlert();
  runBtn.disabled = true;
  runBtn.classList.add('btn-busy');
  report.hidden = true;
  resetReportView();

  let outcome = 'error';
  try {
    outcome = await runStages(buildStages(symbol, currentCompany.focus_fy));
  } catch (err) {
    // runStages catches every stage error itself; guard anyway so the button can never get stuck disabled
    console.error('GRS Explorer: unexpected error running analysis', err);
    showAlert(`Analysis failed unexpectedly: ${err.message}`);
  } finally {
    runBtn.classList.remove('btn-busy');
    runBtn.disabled = summaryCard.classList.contains('is-loading'); // another company may be loading
  }
  if (outcome !== 'done' || currentCompany?.symbol !== symbol) return;

  const latest = focusOf(currentCompany);
  $('report-meta').textContent =
    `${currentCompany.company} · ${latest.fy} · GRS ${fmt(latest.GRS, 1)} (${latest.band}) · sector: ${currentCompany.sector}`;
  report.hidden = false;
  showTab('overview');
  report.scrollIntoView({ behavior: 'smooth', block: 'start' });
});

// ---------- charts (drawn lazily per tab, at a fixed container size) ----------
// low = lowers risk, high = raises risk: blue ↔ red (green ↔ red is the classic colour-blind failure).
// Values come from CSS tokens so light and dark themes each get their own validated steps.
const THEME = {};
function syncTheme() {
  const css = getComputedStyle(document.documentElement);
  const v = (name) => css.getPropertyValue(name).trim();
  Object.assign(THEME, {
    grid: v('--chart-grid'), text: v('--chart-text'), zero: v('--chart-zero'), neutral: v('--chart-neutral'),
    dim: v('--chart-dim'), surface: v('--surface'), accent: v('--accent'), low: v('--lower'), high: v('--raise'),
  });
  if (typeof Chart !== 'undefined') { Chart.defaults.color = THEME.text; Chart.defaults.borderColor = THEME.grid; }
}
syncTheme();
const BAND_COLOR = { Low: '#0f9d6e', Moderate: '#c2790f', High: '#d1453d', Critical: '#9f1239' };
const charts = {};
const TAB_CHARTS = {
  overview: ['trend', 'sectorDist', 'talkWalk'],
  drivers: ['drivers'],
  claims: ['claimTopic'],
  memo: [],
};
let dirtyCharts = new Set();

function assertChartLoaded() {
  if (typeof Chart === 'undefined') {
    throw new Error('Chart.js failed to load from the CDN — check your internet connection and reload the page.');
  }
}

function baseOptions(extra = {}) {
  return { responsive: true, maintainAspectRatio: false, animation: { duration: 350 }, ...extra };
}

function makeChart(key, canvasId, config) {
  charts[key]?.destroy();
  charts[key] = new Chart($(canvasId), config);
}

const CHART_RENDERERS = {
  trend: (d) => makeChart('trend', 'trend-chart', {
    type: 'line',
    data: {
      labels: d.history.map((h) => h.fy),
      datasets: [{ label: 'GRS', data: d.history.map((h) => h.GRS), borderColor: THEME.accent, borderWidth: 2,
                   backgroundColor: 'rgba(88,80,236,0.10)', fill: true, cubicInterpolationMode: 'monotone',
                   pointRadius: d.history.map((h) => (h.fy === d.focus_fy ? 6 : 4)), pointBorderColor: THEME.surface, pointBorderWidth: 2,
                   pointBackgroundColor: d.history.map((h) => BAND_COLOR[h.band] || THEME.accent) }],
    },
    options: baseOptions({
      scales: { y: { min: 0, max: 100, grid: { color: THEME.grid }, ticks: { color: THEME.text } },
                x: { grid: { display: false }, ticks: { color: THEME.text } } },
      plugins: { legend: { display: false },
                 tooltip: { callbacks: { label: (c) => `GRS ${c.parsed.y.toFixed(1)} · ${d.history[c.dataIndex].band}` } } },
    }),
  }),

  sectorDist: (d) => {
    const dist = d.sector_distribution;
    const target = Math.round(dist.company_score * 10) / 10;
    const idx = dist.scores.findIndex((s) => s === target); // highlight exactly one bar, even with ties
    makeChart('sectorDist', 'sector-dist-chart', {
      type: 'bar',
      data: {
        labels: dist.scores.map((_, i) => `Peer ${i + 1}`),
        datasets: [{ data: dist.scores, backgroundColor: dist.scores.map((_, i) => (i === idx ? THEME.accent : THEME.neutral)),
                     borderRadius: 2, barPercentage: 1, categoryPercentage: 1 }],
      },
      options: baseOptions({
        scales: { y: { min: 0, max: 100, grid: { color: THEME.grid }, ticks: { color: THEME.text } }, x: { display: false } },
        plugins: { legend: { display: false },
                   tooltip: { callbacks: { title: (items) => (items[0].dataIndex === idx ? d.company : 'Sector peer'),
                                           label: (c) => `GRS ${c.parsed.y}` } } },
      }),
    });
  },

  talkWalk: (d) => makeChart('talkWalk', 'talkwalk-chart', {
    type: 'line',
    data: {
      labels: d.talk_walk_trend.map((h) => h.fy),
      datasets: [
        { label: 'Talk (claims, sector z-score)', data: d.talk_walk_trend.map((h) => h.talk_z), borderColor: '#eb6834',
          backgroundColor: '#eb6834', cubicInterpolationMode: 'monotone', pointRadius: 4, borderWidth: 2.5, spanGaps: true },
        { label: 'Walk (performance, sector z-score)', data: d.talk_walk_trend.map((h) => h.walk_z), borderColor: '#2a78d6',
          backgroundColor: '#2a78d6', cubicInterpolationMode: 'monotone', pointRadius: 4, borderWidth: 2.5, borderDash: [5, 3], spanGaps: true },
      ],
    },
    options: baseOptions({
      interaction: { mode: 'index', intersect: false },
      scales: { y: { grid: { color: THEME.grid }, ticks: { color: THEME.text } }, x: { grid: { display: false }, ticks: { color: THEME.text } } },
      plugins: { legend: { display: true, position: 'bottom', labels: { color: THEME.text, boxWidth: 14, font: { size: 11 } } } },
    }),
  }),

  drivers: (d) => {
    const drivers = focusOf(d).drivers.slice().sort((a, b) => b.shap - a.shap);
    makeChart('drivers', 'drivers-chart', {
      type: 'bar',
      data: {
        labels: drivers.map((x) => x.feature),
        datasets: [{ label: 'SHAP contribution', data: drivers.map((x) => x.shap),
                     backgroundColor: drivers.map((x) => (x.shap > 0 ? THEME.high : THEME.low)), borderRadius: 4, maxBarThickness: 24 }],
      },
      options: baseOptions({
        indexAxis: 'y',
        scales: { x: { grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: '← lowers risk · SHAP · raises risk →', color: THEME.text } },
                  y: { grid: { display: false }, ticks: { color: THEME.text } } },
        plugins: { legend: { display: false },
                   tooltip: { callbacks: { afterLabel: (c) => drivers[c.dataIndex].description } } },
      }),
    });
  },

  claimTopic: (d) => {
    const topics = Object.entries(d.claim_breakdown.by_topic || {});
    $('claim-topic-empty').hidden = topics.length > 0;
    $('claim-topic-chart').parentElement.hidden = topics.length === 0;
    charts.claimTopic?.destroy();
    delete charts.claimTopic;
    if (!topics.length) return;
    // reference categorical slots in fixed order; topics past the 7th fold into "Other"
    const palette = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#4a3aa7', '#9aa5b4'];
    if (topics.length > 7) {
      const sorted = topics.sort((a, b) => b[1] - a[1]);
      topics.splice(0, topics.length, ...sorted.slice(0, 7), ['Other', sorted.slice(7).reduce((n, x) => n + x[1], 0)]);
    }
    makeChart('claimTopic', 'claim-topic-chart', {
      type: 'doughnut',
      data: { labels: topics.map((x) => x[0]), datasets: [{ data: topics.map((x) => x[1]), backgroundColor: topics.map((_, i) => palette[i % palette.length]) }] },
      options: baseOptions({ cutout: '58%', plugins: { legend: { position: 'right', labels: { boxWidth: 12, font: { size: 11 }, color: THEME.text } } } }),
    });
  },
};

function markChartsDirty() { dirtyCharts = new Set(Object.keys(CHART_RENDERERS)); }

function renderChartsForTab(tab) {
  if (!currentCompany || report.hidden || typeof Chart === 'undefined') return;
  for (const key of TAB_CHARTS[tab] || []) {
    if (!dirtyCharts.has(key)) continue;
    try {
      CHART_RENDERERS[key](currentCompany);
      dirtyCharts.delete(key);
    } catch (err) {
      console.error('GRS Explorer: chart failed', key, err);
    }
  }
}

// ---------- report tabs ----------
function showTab(tab) {
  document.querySelectorAll('.tab-btn').forEach((b) => {
    const on = b.dataset.tab === tab;
    b.classList.toggle('is-active', on);
    b.setAttribute('aria-selected', String(on));
  });
  document.querySelectorAll('.tab-panel').forEach((p) => { p.hidden = p.dataset.panel !== tab; });
  renderChartsForTab(tab);
  if (!report.hidden && currentCompany) TAB_HOOKS[tab]?.(currentCompany);
}
/** Per-tab loaders registered by company-extra.js (lazy data for Performance, Peers, What-if, Claims). */
const TAB_HOOKS = {};

document.querySelectorAll('.tab-btn').forEach((btn) => btn.addEventListener('click', () => showTab(btn.dataset.tab)));

function resetReportView() {
  showTab('overview');
  $('memo-output').innerHTML = '';
  setMemoStatus('Generated deterministically — always available, no API key needed.');
}

// ---------- tables & tiles ----------
function renderKpiTable(kpis) {
  const tbody = document.querySelector('#kpi-table tbody');
  tbody.innerHTML = kpis.map((k) => {
    let delta = '—';
    if (k.sector_median !== null && k.sector_median !== undefined && k.value !== null) {
      const d = k.value - k.sector_median;
      const arrow = d > 0 ? '▲' : d < 0 ? '▼' : '▬';
      delta = `${arrow} ${d >= 0 ? '+' : ''}${d.toFixed(3)}`;
    }
    return `<tr><td>${esc(k.metric)}</td><td class="mono">${esc(fmt(k.value))}</td><td class="mono">${esc(fmt(k.sector_median))}</td><td class="delta-cell">${delta}</td></tr>`;
  }).join('') || '<tr><td colspan="4" class="muted">No KPI data reported for this filing.</td></tr>';
}

function renderClaimsTable(claims) {
  const tbody = document.querySelector('#claims-table tbody');
  tbody.innerHTML = claims.map((c) => `<tr><td>${esc(c.topic)}</td><td>${esc(c.text)}</td>
    <td>${c.quantified ? 'yes' : 'no'}</td><td>${c.baseline ? 'yes' : 'no'}</td>
    <td>${esc(c.hedges)}</td><td>${esc(c.puffery)}</td></tr>`).join('')
    || '<tr><td colspan="6" class="muted">No flagged claim sentences.</td></tr>';
}

function renderVerifications(verifications) {
  const card = $('verifications-card');
  if (!verifications || verifications.length === 0) { card.hidden = true; return; }
  card.hidden = false;
  const pct = (v) => (v === null || v === undefined ? '—' : `${v}%`);
  document.querySelector('#verifications-table tbody').innerHTML = verifications.map((v) => `<tr><td>${esc(v.claim)}</td>
    <td class="mono">${pct(v.claimed_reduction_pct)}</td><td class="mono">${pct(v.actual_change_pct)}</td>
    <td><span class="status-pill is-${esc(v.status)}">${esc(v.status)}</span></td></tr>`).join('');
}

function renderTalkWalkBadges(company) {
  const latest = focusTalkWalk(company);
  const badge = (on, onLabel, offLabel) => `<span class="flag-badge ${on === null || on === undefined ? '' : on ? 'is-on' : 'is-off'}">${
    on === null || on === undefined ? `${onLabel} · n/a` : on ? onLabel : offLabel}</span>`;
  $('talk-walk-badges').innerHTML = badge(latest.decoupled, 'Decoupled', 'Not decoupled') +
    badge(latest.broken_promise, 'Broken promise flagged', 'No broken promise flagged');
}

/** Dense analytics table: every model feature ranked by |SHAP|, with an inline
 *  percentile bar and a diverging SHAP bar (centered at zero). */
function renderFeaturesTable(features) {
  const maxAbsShap = Math.max(...features.map((f) => Math.abs(f.shap)), 0.001);
  document.querySelector('#features-table tbody').innerHTML = features.map((f, i) => {
    const pct = f.sector_percentile;
    const halfWidth = Math.min(50, (Math.abs(f.shap) / maxAbsShap) * 50);
    const isPos = f.shap >= 0;
    const color = isPos ? 'var(--raise)' : 'var(--lower)';
    const shapStyle = `${isPos ? 'left' : 'right'}:50%; width:${halfWidth}%; background:${color};`;
    return `<tr>
      <td class="rank-cell">${i + 1}</td>
      <td title="${esc(f.description)}">${esc(f.feature)}<div class="muted small">${esc(f.description)}</div></td>
      <td class="mono">${esc(fmt(f.value))}</td>
      <td><div class="bar-cell"><div class="bar-track"><div class="bar-fill" style="width:${pct ?? 0}%"></div></div><span class="bar-num">${pct !== null && pct !== undefined ? pct + 'th' : '—'}</span></div></td>
      <td><div class="shap-cell"><div class="shap-track"><div class="shap-fill" style="${shapStyle}"></div></div><span class="shap-num" style="color:${color}">${signed(f.shap)}</span></div></td>
    </tr>`;
  }).join('') || '<tr><td colspan="5" class="muted">No feature data.</td></tr>';
  $('feature-count-note').textContent = `${features.length} features, ranked by |SHAP| — bars show sector percentile and signed contribution`;
  $('tab-count-drivers').textContent = features.length;
}

function sparklineSvg(values, color) {
  if (!values || values.length < 2) return '';
  const w = 96, h = 26, pad = 3;
  const min = Math.min(...values), max = Math.max(...values);
  const range = max - min || 1;
  const pts = values.map((v, i) => {
    const x = pad + (i / (values.length - 1)) * (w - 2 * pad);
    const y = h - pad - ((v - min) / range) * (h - 2 * pad);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  return `<svg class="kpi-sparkline" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    <polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}

function renderKpiStrip(data) {
  const latest = focusOf(data);
  const dist = data.sector_distribution;
  const tw = focusTalkWalk(data);
  const cb = data.claim_breakdown;
  const verifs = data.verifications || [];
  const contradicted = verifs.filter((v) => v.status === 'contradicted').length;

  const tiles = [
    { label: 'GRS Score', value: fmt(latest.GRS, 1), sub: latest.band, tone: latest.band,
      extra: sparklineSvg(data.history.map((h) => h.GRS), BAND_COLOR[latest.band] || THEME.accent) },
    { label: 'Sector Rank', value: `${dist.rank} / ${dist.count}`, sub: dist.sector },
    { label: 'Talk–Walk Gap', value: signed(tw.gap), sub: tw.decoupled === null || tw.decoupled === undefined ? 'n/a' : tw.decoupled ? 'Decoupled' : 'Coupled' },
    { label: 'Claims Flagged', value: cb.total, sub: cb.quantified_share !== null ? `${Math.round(cb.quantified_share * 100)}% quantified` : 'no claims' },
    { label: 'Red Flags', value: data.red_flags ? data.red_flags.flags.filter((f) => f.severity !== 'info').length : '—',
      sub: data.red_flags ? `${data.red_flags.counts.high} high · ${contradicted} contradicted` : '' },
    { label: 'Model Probability', value: latest.probability === null ? '—' : `${Math.round(latest.probability * 100)}%`, sub: 'of high-risk class' },
  ];

  $('kpi-strip').innerHTML = tiles.map((t) => `
    <div class="kpi-tile">
      <div class="kpi-tile-label">${esc(t.label)}</div>
      <div class="kpi-tile-value${t.tone ? ` tone-${esc(t.tone)}` : ''}">${esc(String(t.value))}</div>
      <div class="kpi-tile-sub">${esc(t.sub)}</div>
      ${t.extra || ''}
    </div>`).join('');
  $('tab-count-claims').textContent = cb.total;
}

function renderSectorRankText(dist) {
  $('sector-rank-text').innerHTML =
    `Ranked <strong>${dist.rank}</strong> riskiest of <strong>${dist.count}</strong> ${esc(dist.sector)} peers in ${esc(dist.fy)} · this company: <strong>${fmt(dist.company_score, 1)}</strong>`;
}

function renderClaimStatTiles(breakdown) {
  const pct = (v) => (v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`);
  $('claim-stat-tiles').innerHTML = [
    { label: 'Quantified', v: breakdown.quantified_share }, { label: 'Hedged', v: breakdown.hedge_rate },
    { label: 'Puffery', v: breakdown.puffery_rate }, { label: 'Aspirational', v: breakdown.aspirational_rate },
  ].map((s) => `<div class="stat-tile"><span class="stat-tile-num">${pct(s.v)}</span><span class="stat-tile-label">${s.label}</span></div>`).join('');
}

// ---------- memo generation (deterministic on Run, or BYOK on demand) ----------
const providerSelect = $('provider-select');
const modelInput = $('model-input');
const baseUrlInput = $('base-url-input');
const apiKeyInput = $('api-key-input');
const memoForm = $('memo-form');
const memoFormError = $('memo-form-error');
const toggleLlmBtn = $('toggle-llm-btn');
const memoSubmitBtn = memoForm.querySelector('button[type=submit]');

function setMemoStatus(text, tone) {
  const el = $('memo-status');
  el.textContent = text;
  el.classList.toggle('is-error', tone === 'error');
  el.classList.toggle('is-warn', tone === 'warn');
}

toggleLlmBtn.addEventListener('click', () => {
  memoForm.hidden = !memoForm.hidden;
  toggleLlmBtn.setAttribute('aria-expanded', String(!memoForm.hidden));
  toggleLlmBtn.textContent = memoForm.hidden ? 'Regenerate with your own AI key →' : 'Hide AI options';
});

providerSelect.addEventListener('change', () => {
  const isCustom = providerSelect.value === 'custom';
  $('base-url-field').hidden = !isCustom;
  const def = providerSelect.selectedOptions[0]?.dataset.defaultModel;
  modelInput.placeholder = def ? `default: ${def}` : 'required, e.g. llama3.1:8b';
  memoFormError.hidden = true;
  [modelInput, baseUrlInput, apiKeyInput].forEach((i) => i.classList.remove('is-invalid'));
});
providerSelect.dispatchEvent(new Event('change'));

function validateMemoForm() {
  const problems = [];
  const mark = (input, bad) => { input.classList.toggle('is-invalid', bad); return bad; };
  if (mark(apiKeyInput, !apiKeyInput.value.trim())) problems.push('an API key');
  if (providerSelect.value === 'custom') {
    if (mark(baseUrlInput, !/^https?:\/\/\S+$/i.test(baseUrlInput.value.trim()))) problems.push('a Base URL starting with http(s)://');
    if (mark(modelInput, !modelInput.value.trim())) problems.push('a model name');
  } else {
    mark(baseUrlInput, false); mark(modelInput, false);
  }
  memoFormError.hidden = problems.length === 0;
  memoFormError.textContent = problems.length ? `Please enter ${problems.join(', ')}.` : '';
  return problems.length === 0;
}

let memoController = null;
const stopMemoBtn = $('stop-memo-btn');
const STOP_MEMO_BTN_HTML = stopMemoBtn.innerHTML;

memoForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (memoController || !validateMemoForm()) return;
  memoController = new AbortController();
  stopMemoBtn.hidden = false;
  stopMemoBtn.disabled = false;
  stopMemoBtn.innerHTML = STOP_MEMO_BTN_HTML;
  try {
    await generateMemo({
      provider: providerSelect.value,
      model: modelInput.value.trim() || null,
      base_url: providerSelect.value === 'custom' ? baseUrlInput.value.trim() : null,
      api_key: apiKeyInput.value.trim(),
    }, memoController.signal);
  } catch (err) {
    if (err.name !== 'AbortError' && err.name !== 'TimeoutError') console.error(err);
  } finally {
    memoController = null;
    stopMemoBtn.hidden = true;
    apiKeyInput.value = ''; // never keep it around client-side either
  }
});

stopMemoBtn.addEventListener('click', () => {
  stopMemoBtn.disabled = true;
  stopMemoBtn.textContent = 'Stopping…';
  memoController?.abort();
});

// Long-running external LLM calls get a generous hard ceiling so a provider
// that hangs (rather than erroring) still resolves into a visible failure.
const MEMO_TIMEOUT_MS = 100000;
function withHardTimeout(signal, ms) {
  const timeoutSignal = AbortSignal.timeout ? AbortSignal.timeout(ms) : null;
  if (AbortSignal.any && timeoutSignal && signal) return AbortSignal.any([signal, timeoutSignal]);
  return signal || timeoutSignal;
}

/** During a run the stage passes its own company data (not yet published); afterwards it uses currentCompany.
 *  Throws AbortError/TimeoutError/Error so the run's stage can surface the failure. */
async function generateMemo(opts, signal, company = currentCompany) {
  if (!company) return;
  const output = $('memo-output');
  memoSubmitBtn.disabled = true;
  memoSubmitBtn.classList.add('btn-busy');
  setMemoStatus(opts.provider === 'offline' ? 'Generating memo…' : `Waiting for ${providerSelect.selectedOptions[0].textContent}… (usually 3–20s)`);

  const body = { symbol: company.symbol, fy: company.focus_fy || company.latest_fy, ...opts };
  try {
    const data = await fetchJson('/api/memo', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body), signal: withHardTimeout(signal, MEMO_TIMEOUT_MS) });
    currentMemo = data;
    const failedLlm = opts.provider !== 'offline' && data.mode_used !== 'llm';
    let status = `Mode used: ${data.mode_used}`;
    if (data.llm_error) status += ` — LLM error: ${data.llm_error}`;
    if (data.guard_issues?.length) status += ` — grounding guard flagged: ${data.guard_issues.join('; ')}`;
    else if (data.mode_used === 'llm') status += ' — grounding guard passed';
    if (failedLlm) status += '. Showing the deterministic memo instead.';
    setMemoStatus(status, failedLlm ? 'warn' : undefined);
    output.innerHTML = renderMemo(data.memo);
  } catch (err) {
    if (err.name === 'AbortError') setMemoStatus('Stopped.');
    else if (err.name === 'TimeoutError') setMemoStatus(`Timed out after ${MEMO_TIMEOUT_MS / 1000}s — the provider didn't respond in time.`, 'error');
    else setMemoStatus(`Request failed: ${err.message}`, 'error');
    throw err;
  } finally {
    memoSubmitBtn.disabled = false;
    memoSubmitBtn.classList.remove('btn-busy');
  }
}

function renderMemo(memo) {
  const drv = (list) => (list.length ? list.map((d) => `<li><strong>${esc(d.driver)}</strong> [${d.evidence_ids.map(esc).join(', ')}] — ${esc(d.explanation)}</li>`).join('') : '<li class="muted">None identified.</li>');
  const items = (list) => (list.length ? list.map((p) => `<li>${esc(p)}</li>`).join('') : '<li class="muted">None.</li>');
  return `
    <blockquote>${esc(memo.headline)}</blockquote>
    <h4>Key risk drivers</h4><ul>${drv(memo.key_drivers)}</ul>
    <h4>Mitigating factors</h4><ul>${drv(memo.mitigating_factors)}</ul>
    <h4>Suggested assurance procedures</h4><ol>${items(memo.suggested_procedures)}</ol>
    <h4>Limitations</h4><ul>${items(memo.limitations)}</ul>
  `;
}

// ---------- downloadable artifacts ----------
function downloadBlob(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function buildMarkdownReport(c, memo) {
  const latest = focusOf(c);
  const m = memo?.memo;
  const tw = focusTalkWalk(c);
  const dist = c.sector_distribution;
  const cb = c.claim_breakdown;
  const na = (v) => (v === null || v === undefined ? 'n/a' : v);
  const lines = [
    `# ${c.company} (${c.symbol}) — Greenwashing Risk Score`, '',
    `**GRS ${fmt(latest.GRS, 1)}/100 · ${latest.band}** · Sector: ${c.sector} · FY: ${latest.fy}`, '',
    '## GRS by fiscal year', ...c.history.map((h) => `- ${h.fy}: ${fmt(h.GRS, 1)} (${h.band})`), '',
  ];
  if (tw) {
    lines.push('## Talk vs. walk divergence',
      `- Talk (claims, sector z-score): ${na(tw.talk_z)} · Walk (performance, sector z-score): ${na(tw.walk_z)} · Gap: ${na(tw.gap)}`,
      `- Decoupled: ${na(tw.decoupled)} · Broken promise flagged: ${na(tw.broken_promise)}`, '');
  }
  if (c.red_flags) {
    lines.push('## Red-flag checklist', ...(c.red_flags.flags.length
      ? c.red_flags.flags.map((f) => `- **[${f.severity}] ${f.title}** — ${f.detail}`) : ['- No red flags raised']),
    `- Checks passed: ${c.red_flags.passed.join('; ') || 'none'}`, '');
  }
  if (dist) lines.push('## Sector risk ranking', `- Ranked ${dist.rank} riskiest of ${dist.count} peers in ${dist.sector}, ${dist.fy}`, '');
  lines.push('## Top risk drivers', ...latest.drivers.map((d) => `- **${d.feature}** — ${d.description} = ${na(d.value)} (SHAP ${signed(d.shap)}, ${d.direction})`), '');
  if (c.all_features) {
    lines.push('## Full feature panel (all model inputs, sorted by |SHAP|)',
      ...c.all_features.map((f) => `- ${f.feature}: value=${fmt(f.value)}, sector percentile=${fmt(f.sector_percentile)}, SHAP=${signed(f.shap)} (${f.direction})`), '');
  }
  if (cb) {
    lines.push('## Claim language breakdown',
      `- ${cb.total} flagged claims · quantified ${fmt(cb.quantified_share)} · hedge rate ${fmt(cb.hedge_rate)} · puffery rate ${fmt(cb.puffery_rate)} · aspirational rate ${fmt(cb.aspirational_rate)}`,
      `- By topic: ${Object.entries(cb.by_topic || {}).map(([k, v]) => `${k} (${v})`).join(', ') || 'none'}`, '');
  }
  if (m) {
    lines.push(`## Auditor memo (mode: ${memo.mode_used})`, '', `> ${m.headline}`, '',
      '### Key risk drivers', ...m.key_drivers.map((d) => `- **${d.driver}** [${d.evidence_ids.join(', ')}] — ${d.explanation}`), '',
      '### Mitigating factors', ...m.mitigating_factors.map((d) => `- **${d.driver}** [${d.evidence_ids.join(', ')}] — ${d.explanation}`), '',
      '### Suggested assurance procedures', ...m.suggested_procedures.map((p, i) => `${i + 1}. ${p}`), '',
      '### Limitations', ...m.limitations.map((l) => `- ${l}`), '');
  }
  lines.push('---', '_The GRS is a statistical triage signal, not a finding of greenwashing or intent._');
  return lines.join('\n');
}

$('download-md-btn').addEventListener('click', () => {
  if (!currentCompany) return;
  downloadBlob(`${currentCompany.symbol}_${focusOf(currentCompany).fy}_GRS_report.md`, buildMarkdownReport(currentCompany, currentMemo), 'text/markdown');
});

$('download-json-btn').addEventListener('click', () => {
  if (!currentCompany) return;
  downloadBlob(`${currentCompany.symbol}_${currentCompany.focus_fy}_GRS_evidence.json`,
    JSON.stringify({ company: currentCompany, memo: currentMemo }, null, 2), 'application/json');
});

// ---------- refresh ----------
const refreshBtn = $('refresh-btn');
const REFRESH_BTN_HTML = refreshBtn.innerHTML;
refreshBtn.addEventListener('click', async () => {
  refreshBtn.disabled = true;
  refreshBtn.innerHTML = '<span class="spinner"></span> Refreshing…';
  try {
    await fetchJson('/api/refresh', { method: 'POST' });
    await loadCoverage();
    if (currentCompany) await selectCompany(currentCompany.symbol, { pushHistory: false, fy: currentCompany.focus_fy });
  } catch (e) {
    showAlert(`Refresh failed: ${e.message}`);
  } finally {
    refreshBtn.disabled = false;
    refreshBtn.innerHTML = REFRESH_BTN_HTML;
  }
});

/* Top-level views (Market, Portfolio, Methodology) and the hash router.
 * Routes: #/market · #/portfolio · #/methodology · #SYMBOL · #SYMBOL/FY2023-24 · (empty) = company search. */

const VIEWS = ['company', 'market', 'portfolio', 'changes', 'methodology'];
const VIEW_TITLES = { company: 'GRS Explorer — Explainable Greenwashing Risk Score', market: 'Market overview — GRS Explorer',
  portfolio: 'Portfolio — GRS Explorer', changes: 'Score changes — GRS Explorer', methodology: 'Methodology — GRS Explorer' };
let currentView = null;

function parseHash() {
  const h = decodeURIComponent(location.hash.slice(1)).trim();
  if (h.startsWith('/')) return { view: VIEWS.includes(h.slice(1)) ? h.slice(1) : 'company' };
  if (!h) return { view: 'company' };
  const [symbol, fy] = h.split('/');
  return { view: 'company', symbol: symbol.trim(), fy: fy || null };
}

function showView(view) {
  document.querySelectorAll('.view').forEach((v) => { v.hidden = v.dataset.view !== view; });
  document.querySelectorAll('.nav-link').forEach((a) => {
    const on = a.dataset.nav === view;
    a.classList.toggle('is-active', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  if (view !== currentView) window.scrollTo({ top: 0 });
  currentView = view;
  if (view !== 'company') document.title = VIEW_TITLES[view];
  else if (currentCompany) document.title = `${currentCompany.company} — GRS Explorer`;
  ({ market: loadMarket, portfolio: initPortfolio, changes: loadChanges, methodology: loadMethodology })[view]?.();
}

let lastRouted = null;
window.noteRouted = () => { lastRouted = location.hash; };
/** popstate and hashchange both fire for one navigation; route each hash once unless forced. */
function route(force = false) {
  if (!force && location.hash === lastRouted && currentView) return;
  lastRouted = location.hash;
  const r = parseHash();
  showView(r.view);
  if (r.view !== 'company' || !r.symbol) return;
  const fy = r.fy || null;
  const same = currentCompany && currentCompany.symbol === r.symbol
    && currentCompany.focus_fy === (fy || currentCompany.latest_fy);
  if (!same) selectCompany(r.symbol, { pushHistory: false, fy });
}

window.addEventListener('popstate', () => route());
window.addEventListener('hashchange', () => route());
document.querySelector('.nav-link[data-nav="company"]').addEventListener('click', (e) => {
  e.preventDefault();
  history.pushState(null, '', currentCompany ? companyHash(currentCompany.symbol, currentCompany.focus_fy === currentCompany.latest_fy ? null : currentCompany.focus_fy) : '#');
  route(true);
});

/** Delegated: any <a class="co-link"> opens that company in the Company view. */
document.addEventListener('click', (e) => {
  const a = e.target.closest('a.co-link');
  if (!a) return;
  e.preventDefault();
  history.pushState(null, '', a.getAttribute('href'));
  route(true);
});

// ---------------------------------------------------------------- Market
const mk = { data: {}, fy: null, sector: '', band: '', q: '', chips: new Set(), sort: { key: 'GRS', dir: -1 }, shown: 100, seq: 0 };

async function loadMarket() {
  const seq = ++mk.seq;
  const fy = mk.fy;
  if (mk.data[fy || 'latest']) { renderMarket(mk.data[fy || 'latest']); return; }
  setLazyState('market', 'loading');
  try {
    const d = await fetchJson(`/api/market${fy ? `?fy=${encodeURIComponent(fy)}` : ''}`);
    mk.data[fy || 'latest'] = d;
    mk.data[d.fy] = d;
    if (seq !== mk.seq) return;
    mk.fy = d.fy;
    setLazyState('market', 'done');
    renderMarket(d);
  } catch (e) {
    if (seq === mk.seq) setLazyState('market', 'error', `Couldn't load the market view: ${e.message}`);
  }
}
TAB_HOOKS.market = loadMarket; // used by the lazy-state Retry button

function renderMarket(d) {
  $('mk-fy').innerHTML = d.fys.slice().reverse().map((f) => `<option${f === d.fy ? ' selected' : ''}>${esc(f)}</option>`).join('');
  $('mk-sector').innerHTML = '<option value="">All sectors</option>' + d.sectors
    .map((s) => `<option${s === mk.sector ? ' selected' : ''}>${esc(s)}</option>`).join('');
  const rows = mk.sector ? d.rows.filter((r) => r.sector === mk.sector) : d.rows;
  const t = d.tiles;
  const tiles = mk.sector ? [
    ['Filings', rows.length, `${mk.sector} · ${d.fy}`],
    ['High / Critical', rows.filter((r) => r.GRS >= 80).length, `${Math.round((rows.filter((r) => r.GRS >= 80).length / (rows.length || 1)) * 100)}% of sector`],
    ['Decoupled', `${Math.round((rows.filter((r) => r.decoupled).length / (rows.length || 1)) * 100)}%`, 'talk outpaces walk'],
    ['BRSR Core assured', `${Math.round((rows.filter((r) => r.assured).length / (rows.length || 1)) * 100)}%`, 'of filings'],
    ['With red flags', rows.filter((r) => r.flags > 0).length, 'hard data issues'],
    ['Contradicted claims', rows.reduce((a, r) => a + r.contradicted, 0), 'vs. own XBRL'],
  ] : [
    ['Filings', t.filings.toLocaleString('en-IN'), `${d.fy} · ${t.companies.toLocaleString('en-IN')} companies overall`],
    ['High / Critical', t.high_or_critical, 'GRS ≥ 80 (triage)'],
    ['Decoupled', `${fmt(t.decoupled_rate, 0)}%`, 'talk outpaces walk'],
    ['BRSR Core assured', `${fmt(t.assured_rate, 0)}%`, 'of filings'],
    ['With red flags', t.filings_with_flags, 'hard data issues'],
    ['Restated prior year', `${fmt(t.restated_rate, 0)}%`, 'of comparable filings'],
  ];
  $('mk-tiles').innerHTML = tiles.map(([l, v, s]) => `<div class="kpi-tile"><div class="kpi-tile-label">${esc(l)}</div>
    <div class="kpi-tile-value">${esc(String(v))}</div><div class="kpi-tile-sub">${esc(s)}</div></div>`).join('');
  renderHeatmap(d);
  renderMarketCharts(d, rows);
  renderMovers(d);
  renderScreener(d);
}

/** Sequential single-hue blue ramp (reference palette steps), lighter = lower share at High/Critical. */
const SEQ_BLUE = ['#cde2fb', '#9ec5f4', '#6da7ec', '#3987e5', '#256abf', '#184f95', '#0d366b'];
function heatColor(v) {
  if (v === null || v === undefined) return 'transparent';
  return SEQ_BLUE[Math.min(SEQ_BLUE.length - 1, Math.floor(v / (60 / SEQ_BLUE.length)))]; // 0–60%+ spans the ramp
}

function renderHeatmap(d) {
  const head = `<div class="hm-row hm-head"><span></span>${d.fys.map((f) => `<span>${esc(f.replace('FY20', ''))}</span>`).join('')}</div>`;
  const body = d.heatmap.map((r) => `<div class="hm-row${r.sector === mk.sector ? ' is-selected' : ''}" data-sector="${esc(r.sector)}">
    <span class="hm-label" title="${esc(r.sector)}">${esc(r.sector)}</span>
    ${r.cells.map((c) => `<span class="hm-cell${c.high_share >= 30 ? ' is-dark' : ''}" style="background:${heatColor(c.high_share)}"
      title="${esc(r.sector)} · ${esc(c.fy)}: ${c.high_share === null ? 'no filings' : `${c.high_share}% High/Critical of ${c.n} filings · median GRS ${c.median_grs}`}">
      ${c.high_share === null ? '' : Math.round(c.high_share)}</span>`).join('')}</div>`).join('');
  const legend = `<div class="hm-legend small muted">0%${SEQ_BLUE.map((c) => `<span style="background:${c}"></span>`).join('')}60%+ of filings at GRS ≥ 80 · click a sector to filter</div>`;
  $('mk-heatmap').innerHTML = head + body + legend;
}

$('mk-heatmap').addEventListener('click', (e) => {
  const row = e.target.closest('.hm-row[data-sector]');
  if (!row) return;
  mk.sector = mk.sector === row.dataset.sector ? '' : row.dataset.sector;
  mk.shown = 100;
  renderMarket(mk.data[mk.fy]);
});

const BAND_ORDER = ['Low', 'Moderate', 'High', 'Critical'];
function renderMarketCharts(d, rows) {
  makeChart('mkBands', 'mk-bands', {
    type: 'bar',
    data: { labels: d.band_mix.map((b) => b.fy), datasets: BAND_ORDER.map((b) => ({
      label: b, data: d.band_mix.map((x) => x[b]), backgroundColor: BAND_FILL[b], borderColor: THEME.surface, borderWidth: { top: 2 },
      borderSkipped: false, maxBarThickness: 40 })) },
    options: baseOptions({
      scales: { x: { stacked: true, grid: { display: false }, ticks: { color: THEME.text } },
                y: { stacked: true, grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'Filings', color: THEME.text } } },
      plugins: { legend: { position: 'bottom', labels: { color: THEME.text, boxWidth: 12, font: { size: 11 } } } },
    }),
  });

  const inSector = (r) => !mk.sector || r.sector === mk.sector;
  const pts = d.rows.filter((r) => r.talk_z !== null && r.walk_z !== null);
  makeChart('mkQuadrant', 'mk-quadrant', {
    type: 'scatter',
    data: { datasets: BAND_ORDER.map((b) => {
      const sub = pts.filter((r) => r.band === b);
      return { label: b, data: sub.map((r) => ({ x: r.talk_z, y: r.walk_z, r })), backgroundColor: sub.map((r) => (inSector(r) ? BAND_FILL[b] : THEME.dim)),
               pointRadius: sub.map((r) => (inSector(r) ? 4 : 2.5)), pointHoverRadius: 7, pointBorderColor: THEME.surface, pointBorderWidth: 1 };
    }) },
    options: baseOptions({
      onClick: (_, els) => { const p = els[0] && els[0].element.$context.raw; if (p) { history.pushState(null, '', `#${encodeURIComponent(p.r.symbol)}`); route(true); } },
      onHover: (e, els) => { e.native.target.style.cursor = els.length ? 'pointer' : 'default'; },
      scales: {
        x: { title: { display: true, text: 'Talk — claims intensity vs. sector (z)', color: THEME.text },
             grid: { color: (c) => (c.tick.value === 0 ? THEME.zero : THEME.grid) }, ticks: { color: THEME.text } },
        y: { title: { display: true, text: 'Walk — measured performance vs. sector (z)', color: THEME.text },
             grid: { color: (c) => (c.tick.value === 0 ? THEME.zero : THEME.grid) }, ticks: { color: THEME.text } },
      },
      plugins: {
        legend: { position: 'bottom', labels: { color: THEME.text, boxWidth: 10, usePointStyle: true, font: { size: 11 } } },
        tooltip: { callbacks: { label: (c) => { const r = c.raw.r; return `${r.company} · GRS ${r.GRS} (${r.band}) · gap ${signedFixed(r.gap)}`; } } },
      },
    }),
  });

  const prof = d.sector_profile.slice().sort((a, b) => d.pillars.reduce((s, p) => s + b[p], 0) - d.pillars.reduce((s, p) => s + a[p], 0));
  makeChart('mkSector', 'mk-sector-profile', {
    type: 'bar',
    data: { labels: prof.map((p) => p.sector), datasets: d.pillars.map((p) => ({ label: p, data: prof.map((x) => x[p]),
      backgroundColor: PILLAR_COLORS[p], borderColor: THEME.surface, borderWidth: 1, maxBarThickness: 16 })) },
    options: baseOptions({
      indexAxis: 'y',
      scales: { x: { stacked: true, grid: { color: (c) => (c.tick.value === 0 ? THEME.zero : THEME.grid) }, ticks: { color: THEME.text },
                     title: { display: true, text: 'Mean SHAP contribution (log-odds)', color: THEME.text } },
                y: { stacked: true, grid: { display: false },
                     ticks: { color: (c) => (prof[c.index]?.sector === mk.sector ? THEME.accent : THEME.text), font: { size: 10 } } } },
      plugins: { legend: { position: 'bottom', labels: { color: THEME.text, boxWidth: 10, font: { size: 10 } } },
                 tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${signedFixed(c.parsed.x, 3)}` } } },
    }),
  });
}

function renderMovers(d) {
  if (!d.previous_fy) { $('mk-movers').innerHTML = '<p class="muted small">No previous year to compare against.</p>'; return; }
  const list = (rows, up) => rows.filter((r) => !mk.sector || r.sector === mk.sector).slice(0, 6).map((r) => `<li>
    ${companyLink(r.symbol, r.company)}<span class="muted small">${esc(r.sector)}</span>
    <span class="delta ${up ? 'is-up' : 'is-down'}">${up ? '▲' : '▼'} ${signedFixed(r.delta, 1)}</span>${bandTag(r.band, r.GRS)}</li>`).join('')
    || '<li class="muted small">None in this selection.</li>';
  $('mk-movers').innerHTML = `<p class="mini-head">Rising risk · ${esc(d.previous_fy)} → ${esc(d.fy)}</p><ul class="mover-list">${list(d.movers_up, true)}</ul>
    <p class="mini-head">Falling risk</p><ul class="mover-list">${list(d.movers_down, false)}</ul>`;
}

function screenerRows(d) {
  const q = mk.q.toLowerCase();
  const rows = d.rows.filter((r) => (!mk.sector || r.sector === mk.sector) && (!mk.band || r.band === mk.band)
    && (!q || r.company.toLowerCase().includes(q) || r.symbol.toLowerCase().includes(q))
    && (!mk.chips.has('decoupled') || r.decoupled) && (!mk.chips.has('flags') || r.flags > 0)
    && (!mk.chips.has('contradicted') || r.contradicted > 0) && (!mk.chips.has('unassured') || !r.assured));
  const { key, dir } = mk.sort;
  return rows.sort((a, b) => {
    const x = a[key], y = b[key];
    if (x === null || x === undefined) return 1;
    if (y === null || y === undefined) return -1;
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
  });
}

function renderScreener(d) {
  const rows = screenerRows(d);
  $('mk-count').textContent = `${rows.length.toLocaleString('en-IN')} filings${rows.length > mk.shown ? ` · showing ${mk.shown}` : ''}`;
  document.querySelectorAll('#mk-table th[data-sort]').forEach((th) => {
    th.classList.toggle('is-sorted', th.dataset.sort === mk.sort.key);
    th.dataset.dir = th.dataset.sort === mk.sort.key ? (mk.sort.dir > 0 ? 'asc' : 'desc') : '';
  });
  $('mk-table').querySelector('tbody').innerHTML = rows.slice(0, mk.shown).map((r) => `<tr>
    <td>${companyLink(r.symbol, r.company)}<div class="muted small mono">${esc(r.symbol)}</div></td>
    <td class="small">${esc(r.sector)}</td><td class="num">${bandTag(r.band, r.GRS)}</td>
    <td class="num mono">${r.delta === null ? '—' : `${r.delta > 0 ? '▲' : r.delta < 0 ? '▼' : ''} ${signedFixed(r.delta, 1)}`}</td>
    <td class="num mono">${signedFixed(r.gap)}${r.decoupled ? ' <span class="tag tag-warn">decoupled</span>' : ''}</td>
    <td class="num mono">${r.flags ? `<span class="sev-pill sev-high">${r.flags}</span>` : '0'}</td>
    <td class="small mono">${esc(r.top_driver || '—')}</td>
    <td>${r.contradicted ? `<span class="tag tag-warn">${r.contradicted} contradicted</span>` : ''}</td></tr>`).join('')
    || '<tr><td colspan="8" class="muted">No filings match these filters.</td></tr>';
  if (rows.length > mk.shown) {
    $('mk-table').querySelector('tbody').insertAdjacentHTML('beforeend',
      `<tr><td colspan="8"><button type="button" class="btn btn-ghost btn-sm" id="mk-more">Show ${Math.min(100, rows.length - mk.shown)} more</button></td></tr>`);
    $('mk-more').addEventListener('click', () => { mk.shown += 100; renderScreener(d); });
  }
}

$('mk-fy').addEventListener('change', (e) => { mk.fy = e.target.value; mk.shown = 100; loadMarket(); });
$('mk-sector').addEventListener('change', (e) => { mk.sector = e.target.value; mk.shown = 100; renderMarket(mk.data[mk.fy]); });
$('mk-band').addEventListener('change', (e) => { mk.band = e.target.value; mk.shown = 100; renderScreener(mk.data[mk.fy]); });
$('mk-search').addEventListener('input', debounce((e) => { mk.q = e.target.value.trim(); mk.shown = 100; renderScreener(mk.data[mk.fy]); }, 150));
document.querySelector('#view-market .chip-group').addEventListener('click', (e) => {
  const chip = e.target.closest('.chip');
  if (!chip) return;
  const k = chip.dataset.mk;
  mk.chips.has(k) ? mk.chips.delete(k) : mk.chips.add(k);
  chip.classList.toggle('is-on', mk.chips.has(k));
  chip.setAttribute('aria-pressed', String(mk.chips.has(k)));
  mk.shown = 100;
  renderScreener(mk.data[mk.fy]);
});
$('mk-table').querySelector('thead').addEventListener('click', (e) => {
  const th = e.target.closest('th[data-sort]');
  if (!th) return;
  const key = th.dataset.sort;
  mk.sort = { key, dir: mk.sort.key === key ? -mk.sort.dir : (['company', 'sector', 'top_driver'].includes(key) ? 1 : -1) };
  renderScreener(mk.data[mk.fy]);
});

function csvCell(v) {
  const s = v === null || v === undefined ? '' : String(v);
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}
$('mk-export').addEventListener('click', () => {
  const d = mk.data[mk.fy];
  if (!d) return;
  const cols = ['symbol', 'company', 'sector', 'GRS', 'band', 'delta', 'gap', 'talk_z', 'walk_z', 'decoupled', 'flags', 'contradicted', 'assured', 'top_driver', 'turnover_cr'];
  const lines = [['fy', ...cols].join(','), ...screenerRows(d).map((r) => [d.fy, ...cols.map((c) => r[c])].map(csvCell).join(','))];
  downloadBlob(`GRS_screener_${d.fy}${mk.sector ? `_${mk.sector.replace(/\W+/g, '_')}` : ''}.csv`, lines.join('\n'), 'text/csv');
});

// ---------------------------------------------------------------- Portfolio
const SAMPLE_PORTFOLIO = 'TATASTEEL, 20\nRELIANCE, 20\nTCS, 15\nMandM, 15\nHINDALCO, 10\nINFY, 10\nULTRACEMCO, 10';
let pfInitialised = false;

function parseHoldings(text) {
  return text.split('\n').map((l) => l.trim()).filter((l) => l && !/^symbol\b/i.test(l)).map((l) => {
    const [symbol, weight] = l.split(/[,;\t]/).map((x) => x.trim());
    return { symbol, weight: weight === undefined || weight === '' ? null : weight.replace('%', '') };
  }).filter((h) => h.symbol);
}

function initPortfolio() {
  if (!pfInitialised) { $('pf-text').value = pfStore.read(); pfInitialised = true; }
  if ($('pf-text').value.trim()) analysePortfolio();
}

async function analysePortfolio() {
  const err = $('pf-error');
  err.hidden = true;
  const holdings = parseHoldings($('pf-text').value);
  pfStore.write($('pf-text').value.trim());
  if (!holdings.length) { $('pf-results').hidden = true; err.textContent = 'Add at least one holding.'; err.hidden = false; return; }
  const bad = holdings.find((h) => h.weight !== null && !(Number(h.weight) >= 0));
  if (bad) { err.textContent = `Weight for ${bad.symbol} must be a non-negative number.`; err.hidden = false; return; }
  let d;
  try {
    d = await fetchJson('/api/portfolio', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ holdings: holdings.map((h) => ({ symbol: h.symbol, weight: h.weight === null ? 1 : Number(h.weight) })) }) });
  } catch (e) {
    err.textContent = `Couldn't analyse the portfolio: ${e.message}`;
    err.hidden = false;
    return;
  }
  if (d.unknown.length) { err.textContent = `Not in the dataset (ignored): ${d.unknown.join(', ')}`; err.hidden = false; }
  if (!d.holdings.length) { $('pf-results').hidden = true; return; }
  $('pf-results').hidden = false;
  renderPortfolio(d);
}

function renderPortfolio(d) {
  const tiles = [
    ['Weighted GRS', fmt(d.weighted_grs, 1), `universe average ${fmt(d.universe_mean_grs, 1)}`],
    ['At High / Critical', `${fmt(d.high_or_critical_weight, 1)}%`, 'of portfolio weight'],
    ['Decoupled', `${fmt(d.decoupled_weight, 1)}%`, 'weight where talk outpaces walk'],
    ['With red flags', `${fmt(d.flags_exposure, 1)}%`, 'weight in filings with hard data issues'],
  ];
  $('pf-tiles').innerHTML = tiles.map(([l, v, s]) => `<div class="kpi-tile"><div class="kpi-tile-label">${esc(l)}</div>
    <div class="kpi-tile-value">${esc(v)}</div><div class="kpi-tile-sub">${esc(s)}</div></div>`).join('');

  makeChart('pfBands', 'pf-bands', {
    type: 'doughnut',
    data: { labels: BAND_ORDER, datasets: [{ data: BAND_ORDER.map((b) => d.band_exposure[b] || 0), backgroundColor: BAND_ORDER.map((b) => BAND_FILL[b]),
      borderColor: THEME.surface, borderWidth: 2 }] },
    options: baseOptions({ cutout: '62%', plugins: {
      legend: { position: 'right', labels: { color: THEME.text, boxWidth: 12, font: { size: 11 },
        generateLabels: (ch) => BAND_ORDER.map((b, i) => ({ text: `${b} · ${fmt(d.band_exposure[b] || 0, 1)}%`, fillStyle: BAND_FILL[b], strokeStyle: THEME.surface, index: i })) } },
      tooltip: { callbacks: { label: (c) => `${c.label}: ${fmt(c.parsed, 1)}% of weight` } } } }),
  });

  const top = d.holdings.slice(0, 15);
  makeChart('pfContrib', 'pf-contrib', {
    type: 'bar',
    data: { labels: top.map((h) => h.company), datasets: [{ data: top.map((h) => h.contribution),
      backgroundColor: top.map((h) => BAND_FILL[h.band]), borderRadius: 4, maxBarThickness: 20 }] },
    options: baseOptions({
      indexAxis: 'y',
      scales: { x: { grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'Weight × GRS (points of portfolio GRS)', color: THEME.text } },
                y: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 11 }, callback: (v, i) => (top[i].company.length > 26 ? `${top[i].company.slice(0, 25)}…` : top[i].company) } } },
      plugins: { legend: { display: false },
                 tooltip: { callbacks: { label: (c) => { const h = top[c.dataIndex]; return `${fmt(h.contribution, 2)} pts · weight ${fmt(h.weight * 100, 1)}% · GRS ${h.GRS} (${h.band})`; } } } },
    }),
  });

  $('pf-sectors').querySelector('tbody').innerHTML = d.sector_exposure.map((s) => `<tr><td>${esc(s.sector)}</td>
    <td class="num mono">${fmt(s.weight, 1)}%</td><td class="num mono">${fmt(s.grs, 1)}</td></tr>`).join('');
  $('pf-table').querySelector('tbody').innerHTML = d.holdings.map((h) => `<tr>
    <td>${companyLink(h.symbol, h.company)}<div class="muted small mono">${esc(h.symbol)}</div></td><td class="small">${esc(h.sector)}</td>
    <td class="small">${esc(h.fy)}</td><td class="num mono">${fmt(h.weight * 100, 1)}%</td><td class="num">${bandTag(h.band, h.GRS)}</td>
    <td class="num mono">${fmt(h.contribution, 2)}</td><td class="num mono">${h.flags ? `<span class="sev-pill sev-high">${h.flags}</span>` : '0'}</td>
    <td><button type="button" class="btn btn-ghost btn-sm pf-remove" data-symbol="${esc(h.symbol)}" aria-label="Remove ${esc(h.symbol)}">Remove</button></td></tr>`).join('');
}

$('pf-analyse').addEventListener('click', analysePortfolio);
$('pf-sample').addEventListener('click', () => { $('pf-text').value = SAMPLE_PORTFOLIO; analysePortfolio(); });
$('pf-clear').addEventListener('click', () => { $('pf-text').value = ''; pfStore.write(''); $('pf-results').hidden = true; $('pf-error').hidden = true; });
$('pf-text').addEventListener('input', debounce(() => pfStore.write($('pf-text').value.trim()), 300));
$('pf-file').addEventListener('change', async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  if (file.size > 1_000_000) { $('pf-error').textContent = 'File too large (max 1 MB).'; $('pf-error').hidden = false; return; }
  $('pf-text').value = (await file.text()).replace(/\r/g, '').trim();
  e.target.value = '';
  analysePortfolio();
});
$('pf-table').addEventListener('click', (e) => {
  const btn = e.target.closest('.pf-remove');
  if (!btn) return;
  const sym = btn.dataset.symbol.toUpperCase();
  $('pf-text').value = $('pf-text').value.split('\n').filter((l) => {
    const s = l.split(/[,;\t]/)[0].trim().toUpperCase();
    return s !== sym && s.replace('&', 'AND') !== sym.toUpperCase().replace('&', 'AND');
  }).join('\n');
  analysePortfolio();
});

// ---------------------------------------------------------------- Methodology
let mdData = null;
async function loadMethodology() {
  if (mdData) { renderMethodology(mdData); return; }
  setLazyState('methodology', 'loading');
  try {
    const d = await fetchJson('/api/methodology');
    mdData = d;
    setLazyState('methodology', 'done');
    renderMethodology(d);
  } catch (e) {
    setLazyState('methodology', 'error', `Couldn't load the model card: ${e.message}`);
  }
}
TAB_HOOKS.methodology = loadMethodology;

function renderMethodology(d) {
  const grs = d.models['XGBoost — GRS'] || Object.values(d.models)[0];
  const tiles = [
    ['Out-of-fold AUC', fmt(grs.auc, 3), `95% CI ${fmt(grs.auc_ci[0], 3)}–${fmt(grs.auc_ci[1], 3)} · chance = 0.5`],
    ['Unseen year (FY25-26)', fmt(d.temporal_holdout.auc, 3), `trained on ${d.temporal_holdout.train}`],
    ['Top-decile lift', `${fmt(d.lift_top_decile, 2)}×`, 'decoupling rate vs. average'],
    ['Coverage', d.coverage.filings.toLocaleString('en-IN'), `filings · ${d.coverage.companies.toLocaleString('en-IN')} companies · ${d.coverage.sectors} sectors`],
  ];
  $('md-tiles').innerHTML = tiles.map(([l, v, s]) => `<div class="kpi-tile"><div class="kpi-tile-label">${esc(l)}</div>
    <div class="kpi-tile-value">${esc(v)}</div><div class="kpi-tile-sub">${esc(s)}</div></div>`).join('');

  const names = Object.keys(d.models);
  makeChart('mdModels', 'md-models', {
    type: 'bar',
    data: { labels: names, datasets: [
      { type: 'bar', label: '95% CI', data: names.map((n) => d.models[n].auc_ci), backgroundColor: names.map((n) => (n === 'XGBoost — GRS' ? 'rgba(88,80,236,0.25)' : 'rgba(154,165,180,0.3)')),
        borderRadius: 4, borderSkipped: false, maxBarThickness: 14 },
      { type: 'scatter', label: 'AUC', data: names.map((n, i) => ({ x: d.models[n].auc, y: i })), backgroundColor: names.map((n) => (n === 'XGBoost — GRS' ? THEME.accent : THEME.text)),
        pointRadius: 5, pointBorderColor: THEME.surface, pointBorderWidth: 2 },
    ] },
    options: baseOptions({
      indexAxis: 'y',
      scales: { x: { min: 0.5, max: 0.75, grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'ROC-AUC', color: THEME.text } },
                y: { type: 'category', labels: names, grid: { display: false }, ticks: { color: THEME.text, font: { size: 11 } } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => { const m = d.models[names[c.dataIndex]]; return `AUC ${m.auc} (CI ${m.auc_ci[0]}–${m.auc_ci[1]}) · PR-AUC ${m.pr_auc}`; } } } },
    }),
  });

  const bands = BAND_ORDER.filter((b) => d.grs_bands[b]);
  const baseRate = grs.base_rate;
  makeChart('mdBands', 'md-bands', {
    type: 'bar',
    data: { labels: bands.map((b) => `${b} (n=${d.grs_bands[b].n})`), datasets: [{ data: bands.map((b) => d.grs_bands[b].decoupled_rate * 100),
      backgroundColor: bands.map((b) => BAND_FILL[b]), borderRadius: 4, maxBarThickness: 48 }] },
    options: baseOptions({
      scales: { y: { beginAtZero: true, grid: { color: THEME.grid }, ticks: { color: THEME.text, callback: (v) => `${v}%` },
                     title: { display: true, text: `Decoupled filings (base rate ${Math.round(baseRate * 100)}%)`, color: THEME.text } },
                x: { grid: { display: false }, ticks: { color: THEME.text } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmt(c.parsed.y, 1)}% decoupled` } } },
    }),
  });

  const q = d.persistence.next_year_decoupled_rate_by_grs_quintile;
  makeChart('mdPersist', 'md-persistence', {
    type: 'bar',
    data: { labels: ['Q1 lowest GRS', 'Q2', 'Q3', 'Q4', 'Q5 highest GRS'], datasets: [{ data: q.map((v) => v * 100),
      backgroundColor: ['#86b6ef', '#5598e7', '#2a78d6', '#1c5cab', '#104281'], borderRadius: 4, maxBarThickness: 48 }] },
    options: baseOptions({
      scales: { y: { beginAtZero: true, grid: { color: THEME.grid }, ticks: { color: THEME.text, callback: (v) => `${v}%` },
                     title: { display: true, text: 'Decoupled the following year', color: THEME.text } },
                x: { grid: { display: false }, ticks: { color: THEME.text } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmt(c.parsed.y, 1)}% decoupled next year` } } },
    }),
  });

  const abl = Object.entries(d.ablation);
  makeChart('mdAbl', 'md-ablation', {
    type: 'bar',
    data: { labels: abl.map(([k]) => k), datasets: [{ data: abl.map(([, v]) => -v.delta_auc), backgroundColor: abl.map(([k]) => PILLAR_COLORS[k] || THEME.neutral),
      borderRadius: 4, maxBarThickness: 22 }] },
    options: baseOptions({
      indexAxis: 'y',
      scales: { x: { beginAtZero: true, grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'AUC lost without the pillar', color: THEME.text } },
                y: { grid: { display: false }, ticks: { color: THEME.text } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => { const v = abl[c.dataIndex][1]; return `−${fmt(-v.delta_auc, 3)} AUC without · ${fmt(v.auc_alone, 3)} alone`; } } } },
    }),
  });

  const imp = d.global_importance;
  makeChart('mdImp', 'md-importance', {
    type: 'bar',
    data: { labels: imp.map((f) => f.feature), datasets: [{ data: imp.map((f) => f.mean_abs_shap), backgroundColor: imp.map((f) => PILLAR_COLORS[f.pillar]),
      borderRadius: 4, maxBarThickness: 16 }] },
    options: baseOptions({
      indexAxis: 'y',
      scales: { x: { grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'Mean |SHAP| (log-odds)', color: THEME.text } },
                y: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 10 } } } },
      plugins: {
        legend: { display: true, position: 'bottom', labels: { color: THEME.text, boxWidth: 10, font: { size: 11 },
          generateLabels: () => Object.keys(PILLAR_COLORS).map((p) => ({ text: p, fillStyle: PILLAR_COLORS[p], strokeStyle: THEME.surface })) } },
        tooltip: { callbacks: { label: (c) => `${imp[c.dataIndex].pillar} · ${fmt(c.parsed.x, 3)}`, afterLabel: (c) => imp[c.dataIndex].description } },
      },
    }),
  });

  const ev = d.external_validity;
  const per = d.permutation_test;
  $('md-limits').innerHTML = [
    `<strong>A triage signal, not a finding.</strong> The label is a sector-relative talk–walk gap (top 20% of each year), not adjudicated greenwashing.
      High scores say where to look first.`,
    `<strong>It beats simple baselines.</strong> AUC ${fmt(grs.auc, 3)} vs. ${fmt(d.models['Logistic regression']?.auc, 3)} for logistic regression and
      ${fmt(d.models['Baseline: size + verbosity']?.auc, 3)} for a size + verbosity baseline; a label-permutation test gives p = ${fmt(per.p_value, 3)}.`,
    `<strong>Bands are calibrated in order.</strong> Decoupling rises from ${fmt(d.grs_bands.Low.decoupled_rate * 100, 0)}% (Low) to
      ${fmt(d.grs_bands.Critical.decoupled_rate * 100, 0)}% (Critical); max calibration gap ${fmt(d.calibration.max_abs_gap, 3)}.`,
    `<strong>Risk persists.</strong> Next-year decoupling climbs from ${fmt(q[0] * 100, 0)}% in the lowest GRS quintile to ${fmt(q[4] * 100, 0)}% in the highest
      (odds ratio ${fmt(d.persistence.or_per_10pts_controlling_current_label, 2)} per 10 points, controlling for this year's label).`,
    `<strong>It does not predict broken promises.</strong> Against next year's emissions trend the GRS has AUC ${fmt(ev.auc_grs, 3)} — no better than chance,
      consistent with mean reversion. Do not read a high score as a forecast that emissions will rise.`,
    `<strong>Explanations are stable and faithful.</strong> SHAP rankings agree across folds (Spearman ${fmt(d.shap_fold_stability.mean, 2)}); removing the
      top-5 SHAP features cuts AUC far more than removing 5 at random.`,
    `<strong>Linguistic quality carries most of the signal.</strong> Removing that pillar costs ${fmt(-d.ablation['Linguistic quality'].delta_auc, 3)} AUC;
      the other pillars matter less on their own.`,
    `<strong>Scores are relative within a year.</strong> A GRS is a percentile of that year's filings, so it can move when peers change even if the company didn't.`,
  ].map((t) => `<li>${t}</li>`).join('');
}

// ---------------------------------------------------------------- Changes (score drift between data releases)
const dr = { seq: 0, data: null };
const fmtSnap = (s) => `${new Date(s.created).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })} — ${s.label}`;

async function loadChanges() {
  const seq = ++dr.seq;
  const from = $('dr-from').value, to = $('dr-to').value;
  const qs = from && to && from !== to ? `?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}` : '';
  setLazyState('changes', 'loading');
  let d;
  try { d = await fetchJson(`/api/drift${qs}`); } catch (e) {
    if (seq === dr.seq) setLazyState('changes', 'error', `Couldn't compare releases: ${e.message}`);
    return;
  }
  if (seq !== dr.seq) return;
  setLazyState('changes', 'done');
  dr.data = d;
  renderChanges(d);
}
TAB_HOOKS.changes = loadChanges;

function renderChanges(d) {
  const opts = (sel) => d.snapshots.slice().reverse().map((s) => `<option value="${esc(s.id)}"${s.id === sel ? ' selected' : ''}>${esc(fmtSnap(s))}</option>`).join('');
  $('dr-from').innerHTML = opts(d.from?.id);
  $('dr-to').innerHTML = opts(d.to?.id);
  $('dr-from').disabled = $('dr-to').disabled = d.snapshots.length < 2;
  $('dr-empty').hidden = d.ready;
  $('dr-results').hidden = !d.ready;
  if (!d.ready) return;
  const s = d.summary;
  const tiles = [
    ['Filings compared', s.compared.toLocaleString('en-IN'), `${s.added} new · ${s.removed} dropped`],
    ['Moved ≥ 5 points', s.changed_5, `${s.changed_1} moved ≥ 1 point`],
    ['Mean |Δ GRS|', fmt(s.mean_abs_delta, 2), 'points'],
    ['Changed band', s.band_changes, `${s.into_high} into High/Critical · ${s.out_of_high} out`],
    ['Rank correlation', fmt(s.rank_correlation, 3), 'Spearman, before vs after'],
    ['Model AUC', `${fmt(d.from.model_auc, 3)} → ${fmt(d.to.model_auc, 3)}`, 'out-of-fold'],
  ];
  $('dr-tiles').innerHTML = tiles.map(([l, v, sub]) => `<div class="kpi-tile"><div class="kpi-tile-label">${esc(l)}</div>
    <div class="kpi-tile-value">${esc(String(v))}</div><div class="kpi-tile-sub">${esc(sub)}</div></div>`).join('');

  const B = d.bands;
  $('dr-transitions').querySelector('thead').innerHTML = `<tr><th></th>${B.map((b) => `<th>${esc(b)}</th>`).join('')}</tr>`;
  $('dr-transitions').querySelector('tbody').innerHTML = B.map((fa, i) => `<tr><th>${esc(fa)}</th>${B.map((fb, j) => {
    const n = d.transitions[fa][fb];
    const cls = i === j ? 'is-diag' : n ? (j > i ? 'is-up' : 'is-down') : '';
    return `<td class="mono ${cls}">${n}</td>`;
  }).join('')}</tr>`).join('');

  // the "±1" bucket (essentially unchanged) dwarfs every real move, so it is reported in words, not drawn
  const hist = d.histogram.filter((h) => h.label !== '±1');
  const flat = d.histogram.find((h) => h.label === '±1')?.count || 0;
  $('dr-hist-note').textContent = `${flat.toLocaleString('en-IN')} filings moved less than 1 point and are not drawn. Blue = score fell, red = score rose.`;
  makeChart('drHist', 'dr-hist', {
    type: 'bar',
    data: { labels: hist.map((h) => h.label), datasets: [{ data: hist.map((h) => h.count),
      backgroundColor: hist.map((h, i) => (i < 5 ? THEME.low : THEME.high)), borderRadius: 4, maxBarThickness: 24 }] },
    options: baseOptions({
      scales: { x: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 10 } } },
                y: { beginAtZero: true, grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'Filings', color: THEME.text } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.parsed.y} filings` } } },
    }),
  });
  const sec = d.by_sector.slice(0, 19);
  makeChart('drSectors', 'dr-sectors', {
    type: 'bar',
    data: { labels: sec.map((x) => x.sector), datasets: [{ data: sec.map((x) => x.mean_abs), backgroundColor: THEME.low, borderRadius: 4, maxBarThickness: 16 }] },
    options: baseOptions({
      indexAxis: 'y',
      scales: { x: { beginAtZero: true, grid: { color: THEME.grid }, ticks: { color: THEME.text }, title: { display: true, text: 'Mean |Δ GRS| (points)', color: THEME.text } },
                y: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 10 } } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmt(c.parsed.x, 2)} pts mean |Δ| · net ${signedFixed(sec[c.dataIndex].mean_delta, 2)} · ${sec[c.dataIndex].n} filings` } } },
    }),
  });
  $('dr-movers').querySelector('tbody').innerHTML = d.movers.map((m) => `<tr>
    <td>${companyLink(`${m.symbol}/${m.fy}`, m.company)}<div class="muted small">${esc(m.fy)} · ${esc(m.sector || '')}</div></td>
    <td><span class="mono">${fmt(m.from, 1)} → ${fmt(m.to, 1)}</span>
      <div class="muted small">${m.band_from === m.band_to ? esc(m.band_to) : `${esc(m.band_from)} → <strong>${esc(m.band_to)}</strong>`}</div></td>
    <td class="num mono"><span class="delta ${m.delta > 0 ? 'is-up' : 'is-down'}">${m.delta > 0 ? '▲' : '▼'} ${signedFixed(m.delta, 1)}</span></td></tr>`).join('')
    || '<tr><td colspan="3" class="muted">No scores changed.</td></tr>';
  const list = (rows) => rows.map((r) => `<li>${companyLink(`${r.symbol}/${r.fy}`, r.company)}<span class="muted small">${esc(r.fy)}</span>
    <span></span>${bandTag(r.band, r.GRS)}</li>`).join('') || '<li class="muted small">None.</li>';
  $('dr-added').innerHTML = list(d.added);
  $('dr-removed').innerHTML = list(d.removed).replace(/<a href="[^"]*" class="co-link">([^<]*)<\/a>/g, '<strong>$1</strong>');
}
$('dr-from').addEventListener('change', loadChanges);
$('dr-to').addEventListener('change', loadChanges);

// ---------------------------------------------------------------- theme: Auto (OS) → Light → Dark
const THEME_ICONS = {
  auto: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor"/></svg>',
  light: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  dark: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
};
function currentThemeMode() { return document.documentElement.dataset.theme || 'auto'; }
function paintThemeButton() {
  const m = currentThemeMode();
  const btn = $('theme-btn');
  btn.innerHTML = THEME_ICONS[m];
  const label = `Theme: ${m === 'auto' ? 'automatic (follows your system)' : m}`;
  btn.setAttribute('aria-label', label);
  btn.title = label;
}
/** Re-draw every visible chart with the new theme's colours (charts bake colours in at creation). */
function redrawForTheme() {
  syncTheme();
  if (currentView !== 'company') { showView(currentView); return; }
  if (currentCompany && !report.hidden) {
    markChartsDirty();
    const active = document.querySelector('.tab-btn.is-active')?.dataset.tab || 'overview';
    showTab(active);
  }
}
function setThemeMode(m) {
  if (m === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = m;
  try { if (m === 'auto') localStorage.removeItem('grs.theme'); else localStorage.setItem('grs.theme', m); } catch (_) { /* private mode */ }
  paintThemeButton();
  redrawForTheme();
}
$('theme-btn').addEventListener('click', () => {
  const order = ['auto', 'light', 'dark'];
  setThemeMode(order[(order.indexOf(currentThemeMode()) + 1) % order.length]);
});
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { if (currentThemeMode() === 'auto') redrawForTheme(); });
paintThemeButton();

// ---------------------------------------------------------------- boot
route();

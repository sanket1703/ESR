/* Company report depth: red flags, year-over-year attribution, pillar trend, SHAP waterfall,
 * and the lazily-loaded Performance, Claims explorer, Peers and What-if tabs.
 * Shares globals with main.js (classic scripts): $, esc, fmt, fetchJson, charts, makeChart, THEME, ... */

// Categorical pillar colours: reference palette slots 1–5 in fixed order (validated: CVD ΔE ≥ 9.1 adjacent).
// Three sit below 3:1 contrast, so every pillar chart also shows its numbers in a legend/table.
const PILLAR_COLORS = {
  'Linguistic quality': '#2a78d6', Consistency: '#eb6834', 'Data integrity': '#1baf7a', Assurance: '#eda100', Controls: '#e87ba4',
};
// Status palette for risk bands (state, not identity) — always paired with the band name.
const BAND_FILL = { Low: '#0ca30c', Moderate: '#fab219', High: '#ec835a', Critical: '#d03b3b' };

const nf = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const nfCompact = new Intl.NumberFormat('en-IN', { notation: 'compact', maximumFractionDigits: 1 });
function fmtVal(v, unit) {
  if (v === null || v === undefined) return '—';
  if (v === 0) return '0';
  if (unit === 'share') return `${Math.round(v * 100)}%`;
  const a = Math.abs(v);
  if (a >= 100000) return nfCompact.format(v);
  if (a >= 100) return nf.format(Math.round(v));
  if (a >= 1) return nf.format(v);
  return v.toPrecision(3);
}
const signedFixed = (v, d = 2) => (v === null || v === undefined ? '—' : `${v >= 0 ? '+' : ''}${Number(v).toFixed(d)}`);
const bandTag = (band, grs) => `<span class="tag-band band-${esc(band)}">${esc(band)}${grs !== undefined ? ` · ${fmt(grs, 1)}` : ''}</span>`;
const companyLink = (sym, name) => `<a href="#${encodeURIComponent(sym)}" class="co-link">${esc(name || sym)}</a>`;

/** A row of diverging HTML bars (accessible: every value is printed). */
function divergingBar(value, maxAbs) {
  const w = Math.min(50, (Math.abs(value) / (maxAbs || 1)) * 50);
  const pos = value >= 0;
  return `<div class="shap-track"><div class="shap-fill" style="${pos ? 'left' : 'right'}:50%;width:${w}%;background:${pos ? 'var(--raise)' : 'var(--lower)'}"></div></div>`;
}

// ---------------------------------------------------------------- red flags
const SEVERITY = {
  high: { label: 'High', icon: '▲' }, medium: { label: 'Medium', icon: '◆' }, low: { label: 'Low', icon: '●' }, info: { label: 'Info', icon: 'i' },
};

function renderRedFlags(rf) {
  if (!rf) return;
  $('flag-summary').innerHTML = ['high', 'medium', 'low', 'info'].filter((s) => rf.counts[s])
    .map((s) => `<span class="sev-pill sev-${s}">${SEVERITY[s].icon} ${rf.counts[s]} ${SEVERITY[s].label.toLowerCase()}</span>`).join('')
    || '<span class="sev-pill sev-ok">✓ No red flags</span>';
  $('flag-list').innerHTML = rf.flags.map((f) => `
    <li class="flag-item sev-${esc(f.severity)}">
      <span class="sev-badge sev-${esc(f.severity)}" title="${esc(SEVERITY[f.severity].label)} severity">${SEVERITY[f.severity].icon} ${esc(SEVERITY[f.severity].label)}</span>
      <div><strong>${esc(f.title)}</strong><p class="muted small">${esc(f.detail)}</p></div>
    </li>`).join('') || '<li class="flag-empty muted">No red flags raised for this filing.</li>';
  $('passed-summary').textContent = `${rf.passed.length} checks passed`;
  $('passed-list').innerHTML = rf.passed.map((p) => `<li>✓ ${esc(p)}</li>`).join('');
}

// ---------------------------------------------------------------- year-over-year attribution
function renderYoY(company) {
  const sel = $('yoy-select');
  const pairs = company.yoy || [];
  if (!pairs.length) {
    sel.hidden = true;
    $('yoy-body').innerHTML = '<p class="muted small">Only one filing for this company — nothing to compare yet.</p>';
    return;
  }
  sel.hidden = false;
  // default: the pair ending at the analysed filing (or the most recent one)
  let idx = pairs.findIndex((p) => p.to === company.focus_fy);
  if (idx < 0) idx = pairs.length - 1;
  sel.innerHTML = pairs.map((p, i) => `<option value="${i}"${i === idx ? ' selected' : ''}>${esc(p.from)} → ${esc(p.to)}</option>`).join('');
  drawYoY(pairs[Number(sel.value)]);
}

function drawYoY(p) {
  const pillars = currentCompany.pillars.map((k) => [k, p.pillars[k]]); // fixed thesis order (JSON keys arrive sorted)
  const maxP = Math.max(...pillars.map(([, v]) => Math.abs(v)), 0.05);
  const maxM = Math.max(...p.movers.map((m) => Math.abs(m.delta_shap)), 0.05);
  const dir = p.delta_grs > 0 ? 'rose' : p.delta_grs < 0 ? 'fell' : 'was unchanged';
  $('yoy-body').innerHTML = `
    <p class="yoy-headline">GRS ${dir} from <strong>${fmt(p.grs_from, 1)}</strong> ${bandTag(p.band_from)} to
      <strong>${fmt(p.grs_to, 1)}</strong> ${bandTag(p.band_to)}
      <span class="delta ${p.delta_grs > 0 ? 'is-up' : 'is-down'}">${p.delta_grs > 0 ? '▲' : p.delta_grs < 0 ? '▼' : '▬'} ${signedFixed(p.delta_grs, 1)} pts</span></p>
    <div class="grid-2 yoy-grid">
      <div>
        <p class="mini-head">By pillar <span class="muted">(change in log-odds contribution)</span></p>
        <table class="data-table dense-table yoy-table"><tbody>
          ${pillars.map(([k, v]) => `<tr><td><span class="swatch" style="background:${PILLAR_COLORS[k]}"></span>${esc(k)}</td>
            <td class="yoy-bar">${divergingBar(v, maxP)}</td><td class="mono num">${signedFixed(v, 3)}</td></tr>`).join('')}
        </tbody></table>
      </div>
      <div>
        <p class="mini-head">Biggest movers <span class="muted">(value then → now)</span></p>
        <table class="data-table dense-table yoy-table"><tbody>
          ${p.movers.slice(0, 6).map((m) => `<tr><td title="${esc(m.description)}">${esc(m.feature)}
              <div class="muted small mono">${fmtVal(m.value_from)} → ${fmtVal(m.value_to)}</div></td>
            <td class="yoy-bar">${divergingBar(m.delta_shap, maxM)}</td><td class="mono num">${signedFixed(m.delta_shap, 3)}</td></tr>`).join('')}
        </tbody></table>
      </div>
    </div>
    <p class="muted small">Red pushed risk up between the two filings, blue pulled it down. Contributions are the model's SHAP values;
      the GRS itself is a within-year percentile, so it also moves when peers change.</p>`;
}

$('yoy-select').addEventListener('change', (e) => drawYoY(currentCompany.yoy[Number(e.target.value)]));

// ---------------------------------------------------------------- lazily drawn report charts
TAB_CHARTS.overview.push('pillarTrend');
TAB_CHARTS.drivers.unshift('waterfall');

CHART_RENDERERS.pillarTrend = (d) => {
  const hist = d.pillar_history || [];
  makeChart('pillarTrend', 'pillar-trend-chart', {
    type: 'line',
    data: {
      labels: hist.map((h) => h.fy),
      datasets: d.pillars.map((p) => ({
        label: p, data: hist.map((h) => h[p]), borderColor: PILLAR_COLORS[p], backgroundColor: PILLAR_COLORS[p],
        borderWidth: 2, pointRadius: 4, pointHoverRadius: 6, pointBorderColor: THEME.surface, pointBorderWidth: 2, tension: 0,
      })),
    },
    options: baseOptions({
      interaction: { mode: 'index', intersect: false },
      scales: {
        y: { title: { display: true, text: 'SHAP contribution (log-odds)', color: THEME.text },
             grid: { color: (c) => (c.tick.value === 0 ? THEME.zero : THEME.grid) }, ticks: { color: THEME.text } },
        x: { grid: { display: false }, ticks: { color: THEME.text } },
      },
      plugins: {
        legend: { position: 'bottom', labels: { color: THEME.text, boxWidth: 12, usePointStyle: true, font: { size: 11 } } },
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${signedFixed(c.parsed.y, 3)}` } },
      },
    }),
  });
};

CHART_RENDERERS.waterfall = (d) => {
  const w = d.waterfall;
  let run = w.base;
  const labels = ['Baseline (average filing)'];
  const bars = [[Math.min(0, w.base), Math.max(0, w.base)]];
  const colors = [THEME.neutral];
  const meta = [{ text: `Model baseline ${w.base.toFixed(3)}` }];
  for (const s of w.steps) {
    labels.push(s.feature);
    bars.push([run, run + s.shap]);
    colors.push(s.shap >= 0 ? THEME.high : THEME.low);
    meta.push({ text: `${signedFixed(s.shap, 3)}${s.value !== null ? ` · value ${fmtVal(s.value)}` : ''}`, desc: s.description });
    run += s.shap;
  }
  labels.push('This filing');
  bars.push([Math.min(0, w.final), Math.max(0, w.final)]);
  colors.push(THEME.accent);
  meta.push({ text: `Model log-odds ${w.final.toFixed(3)} (in-sample probability ${Math.round(w.model_probability * 100)}%)` });
  $('waterfall-note').textContent = `Each bar is one input's push on the model's log-odds for ${d.company} (${d.focus_fy}). `
    + 'Red raises risk, blue lowers it; the published GRS is this filing\'s out-of-fold probability ranked against the year.';
  makeChart('waterfall', 'waterfall-chart', {
    type: 'bar',
    data: { labels, datasets: [{ data: bars, backgroundColor: colors, borderRadius: 4, borderSkipped: false, maxBarThickness: 22 }] },
    options: baseOptions({
      indexAxis: 'y',
      scales: {
        x: { title: { display: true, text: 'Model log-odds', color: THEME.text }, grid: { color: THEME.grid }, ticks: { color: THEME.text } },
        y: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 11 } } },
      },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => meta[c.dataIndex].text, afterLabel: (c) => meta[c.dataIndex].desc || '' } },
      },
    }),
  });
};

// ---------------------------------------------------------------- lazy tab loading
const lazy = { key: null, data: {}, inflight: {} };
const companyKey = (c) => `${c.symbol}|${c.focus_fy}`;

function setLazyState(name, state, message) {
  const el = document.querySelector(`.lazy-state[data-lazy="${name}"]`);
  if (!el) return;
  el.hidden = state === 'done';
  el.className = `lazy-state${state === 'error' ? ' is-error' : ''}`;
  el.innerHTML = state === 'loading' ? '<span class="spinner"></span> Loading…'
    : state === 'error' ? `${esc(message)} <button type="button" class="btn btn-ghost btn-sm lazy-retry">Retry</button>` : '';
  el.querySelector('.lazy-retry')?.addEventListener('click', () => TAB_HOOKS[name]?.(currentCompany));
}

/** Fetch once per company+filing, render when it lands (ignoring responses for a company no longer shown). */
async function loadLazy(name, url, render, stateName = name) {
  const c = currentCompany;
  const key = companyKey(c);
  if (lazy.key !== key) { lazy.key = key; lazy.data = {}; lazy.inflight = {}; }
  if (lazy.data[name]) { render(lazy.data[name], c); return; }
  if (lazy.inflight[name]) return;
  lazy.inflight[name] = true;
  setLazyState(stateName, 'loading');
  try {
    const data = await fetchJson(url);
    if (lazy.key !== key) return;
    lazy.data[name] = data;
    setLazyState(stateName, 'done');
    render(data, c);
  } catch (e) {
    if (lazy.key === key) setLazyState(stateName, 'error', `Couldn't load: ${e.message}`);
  } finally {
    if (lazy.key === key) lazy.inflight[name] = false;
  }
}
const apiUrl = (c, path) => `/api/company/${encodeURIComponent(c.symbol)}/${path}?fy=${encodeURIComponent(c.focus_fy)}`;

window.onCompanyLoaded = (c) => {
  lazy.key = null;
  wi.overrides = {};
  updateWatchButton(c.symbol);
  showDriftNote(c);
};

/** "Score changed since the previous data release" — only when the same filing scored differently. */
async function showDriftNote(c) {
  const el = $('c-drift');
  el.hidden = true;
  let h;
  try { h = await fetchJson(`/api/company/${encodeURIComponent(c.symbol)}/history`); } catch (_) { return; }
  if (currentCompany !== c) return;
  const rows = h.snapshots.filter((r) => r.fy === c.focus_fy);
  if (rows.length < 2) return;
  const [prev, last] = rows.slice(-2);
  const d = last.GRS - prev.GRS;
  if (Math.abs(d) < 0.05) return;
  el.innerHTML = `<span>${d > 0 ? '▲' : '▼'} ${esc(c.focus_fy)} score ${d > 0 ? 'rose' : 'fell'} ${fmt(Math.abs(d), 1)} pts since the previous data release
    (${fmt(prev.GRS, 1)} → ${fmt(last.GRS, 1)}).</span> <a href="#/changes">See all changes</a>`;
  el.hidden = false;
}

// ---------------------------------------------------------------- Performance tab
TAB_HOOKS.performance = (c) => loadLazy('performance', apiUrl(c, 'performance'), renderPerformance);

function renderPerformance(p) {
  // small multiples: company vs sector median, one panel per ratio
  $('perf-relative').innerHTML = `<p class="legend-row small"><span class="key-line" style="background:${THEME.accent}"></span>This company
      <span class="key-line" style="background:var(--chart-zero)"></span>Sector median</p>`
    + p.relative.map((r) => `<div class="sm-panel"><p class="sm-title">${esc(r.label)} <span class="muted">${esc(r.unit === 'share' ? '' : r.unit)}</span></p>
        <p class="sm-value mono">${fmtVal(r.values[r.values.length - 1], r.unit)} <span class="muted small">vs ${fmtVal(r.sector_median[r.sector_median.length - 1], r.unit)}</span></p>
        <div class="chart-box chart-box-xs"><canvas id="sm-${esc(r.key)}"></canvas></div></div>`).join('')
    || '<p class="muted small">No intensity data reported.</p>';
  for (const r of p.relative) {
    makeChart(`sm-${r.key}`, `sm-${r.key}`, {
      type: 'line',
      data: { labels: p.fys, datasets: [
        { label: 'This company', data: r.values, borderColor: THEME.accent, backgroundColor: THEME.accent, borderWidth: 2, pointRadius: 3, spanGaps: true },
        { label: 'Sector median', data: r.sector_median, borderColor: THEME.zero, backgroundColor: THEME.zero, borderWidth: 2, pointRadius: 2, spanGaps: true },
      ] },
      options: baseOptions({
        interaction: { mode: 'index', intersect: false },
        scales: { x: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 9 }, callback: (v, i) => p.fys[i].replace('FY20', '') } },
                  y: { grid: { color: THEME.grid }, ticks: { color: THEME.text, font: { size: 9 }, maxTicksLimit: 4, callback: (v) => fmtVal(v, r.unit) } } },
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtVal(c.parsed.y, r.unit)}` } } },
      }),
    });
  }

  const sel = $('perf-metric');
  sel.innerHTML = p.absolute.map((a, i) => `<option value="${i}">${esc(a.label)} (${esc(a.unit)})</option>`).join('');
  const drawAbs = () => {
    const a = p.absolute[Number(sel.value)];
    if (!a) return;
    makeChart('perfAbs', 'perf-absolute-chart', {
      type: 'bar',
      data: { labels: p.fys, datasets: [{ label: a.label, data: a.values, backgroundColor: THEME.low, borderRadius: 4, maxBarThickness: 24 }] },
      options: baseOptions({
        scales: { y: { beginAtZero: true, grid: { color: THEME.grid }, ticks: { color: THEME.text, callback: (v) => fmtVal(v) },
                       title: { display: true, text: a.unit, color: THEME.text } },
                  x: { grid: { display: false }, ticks: { color: THEME.text } } },
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmtVal(c.parsed.y)} ${a.unit}` } } },
      }),
    });
  };
  sel.onchange = drawAbs;
  drawAbs();

  $('perf-table').querySelector('thead').innerHTML = `<tr><th>Metric</th><th>Unit</th>${p.fys.map((f) => `<th class="num">${esc(f)}</th>`).join('')}</tr>`;
  $('perf-table').querySelector('tbody').innerHTML = p.absolute.map((a) => `<tr><td>${esc(a.label)}</td><td class="muted">${esc(a.unit)}</td>
    ${a.values.map((v) => `<td class="mono num">${fmtVal(v)}</td>`).join('')}</tr>`).join('');

  $('restatement-table').querySelector('tbody').innerHTML = p.restatements.map((r) => {
    const big = Math.abs(r.change_pct) >= 10;
    return `<tr${big ? ' class="row-warn"' : ''}><td>${esc(r.fy)}</td><td>${esc(r.metric)}</td><td class="mono">${fmtVal(r.originally_filed)} ${esc(r.unit)}</td>
      <td class="mono">${fmtVal(r.restated)} ${esc(r.unit)}</td><td class="mono">${big ? '⚠ ' : ''}${signedFixed(r.change_pct, 1)}%</td></tr>`;
  }).join('') || '<tr><td colspan="5" class="muted">No prior-year comparisons available (needs two consecutive filings).</td></tr>';

  $('integrity-table').querySelector('tbody').innerHTML = p.integrity.map((r) => `<tr><td>${esc(r.fy)}</td>
    <td class="mono">${fmt(r.benford_mad)} (${fmt(r.benford_n)})</td><td class="mono">${fmtVal(r.intensity_reported)}</td>
    <td class="mono">${fmtVal(r.intensity_recomputed)}</td><td class="mono">${r.intensity_mismatch !== null && r.intensity_mismatch >= 0.5 ? '⚠ ' : ''}${fmt(r.intensity_mismatch)}</td>
    <td>${esc(r.turnover_status || '—')}</td>
    <td>${r.core_assured ? 'BRSR Core assured' : r.ghg_assessed ? 'GHG assessed' : 'None'}</td></tr>`).join('');
}

// ---------------------------------------------------------------- Claims explorer
const explorer = { data: null, filters: new Set(), shown: 50 };
TAB_HOOKS.claims = (c) => loadLazy('claims', apiUrl(c, 'claims'), (d) => {
  explorer.data = d; explorer.shown = 50;
  renderExplorer();
});

function renderExplorer() {
  const d = explorer.data;
  if (!d) return;
  const s = d.summary;
  $('explorer-summary').innerHTML = [
    ['Claims', d.total], ['Quantified', s.quantified], ['Hedged', s.with_hedge], ['Puffery', s.with_puffery],
    [`Copied from ${d.previous_fy || 'last year'}`, d.previous_fy ? s.carried_over : '—'], ['Boilerplate', s.boilerplate],
  ].map(([k, v]) => `<div class="stat-tile"><span class="stat-tile-num">${v}</span><span class="stat-tile-label">${esc(k)}</span></div>`).join('');
  const topicSel = $('explorer-topic');
  const cur = topicSel.value;
  topicSel.innerHTML = '<option value="">All topics</option>' + Object.entries(d.topics)
    .map(([t, n]) => `<option value="${esc(t)}"${t === cur ? ' selected' : ''}>${esc(t)} (${n})</option>`).join('');

  const q = $('explorer-search').value.trim().toLowerCase();
  const topic = topicSel.value;
  const f = explorer.filters;
  const rows = d.claims.filter((c) => (!q || c.text.toLowerCase().includes(q)) && (!topic || c.topic === topic)
    && (!f.has('vague') || c.vague) && (!f.has('quantified') || c.quantified) && (!f.has('hedge') || c.hedges > 0)
    && (!f.has('puffery') || c.puffery > 0) && (!f.has('carried') || c.carried_over) && (!f.has('boilerplate') || c.boilerplate));
  $('explorer-count').textContent = `${rows.length} of ${d.total} claims`;
  $('claim-list').innerHTML = rows.slice(0, explorer.shown).map((c) => `
    <li class="claim-item">
      <p class="claim-text">${c.segments.map(([t, k]) => (k ? `<mark class="hl-${k}">${esc(t)}</mark>` : esc(t))).join('')}</p>
      <div class="claim-tags">
        <span class="tag">${esc(c.topic)}</span>
        ${c.quantified ? '<span class="tag tag-good">quantified</span>' : '<span class="tag">not quantified</span>'}
        ${c.baseline ? '<span class="tag tag-good">baseline</span>' : ''}
        ${c.vague ? '<span class="tag tag-warn">vague</span>' : ''}
        ${c.carried_over ? `<span class="tag tag-warn">copied from ${esc(d.previous_fy)}</span>` : ''}
        ${c.boilerplate ? `<span class="tag tag-warn">in ${c.n_firms} companies' filings</span>` : ''}
        <span class="tag tag-field" title="BRSR field">${esc(c.field)}</span>
      </div>
    </li>`).join('') || '<li class="muted small">No claims match these filters.</li>';
  $('explorer-more').hidden = rows.length <= explorer.shown;
}

$('explorer-search').addEventListener('input', debounce(() => { explorer.shown = 50; renderExplorer(); }, 150));
$('explorer-topic').addEventListener('change', () => { explorer.shown = 50; renderExplorer(); });
$('explorer-chips').addEventListener('click', (e) => {
  const chip = e.target.closest('.chip');
  if (!chip) return;
  const k = chip.dataset.filter;
  explorer.filters.has(k) ? explorer.filters.delete(k) : explorer.filters.add(k);
  chip.classList.toggle('is-on', explorer.filters.has(k));
  chip.setAttribute('aria-pressed', String(explorer.filters.has(k)));
  explorer.shown = 50;
  renderExplorer();
});
$('explorer-more').addEventListener('click', () => { explorer.shown += 50; renderExplorer(); });

// ---------------------------------------------------------------- Peers tab
TAB_HOOKS.peers = (c) => {
  const basis = $('peer-basis').value;
  loadLazy(`peers:${basis}`, `${apiUrl(c, 'peers')}&basis=${encodeURIComponent(basis)}`, renderPeers, 'peers');
};
$('peer-basis').addEventListener('change', () => currentCompany && TAB_HOOKS.peers(currentCompany));

const BASIS_TEXT = { balanced: 'closest on size, industry and footprint', size: 'closest by turnover', industry: 'closest by NIC industry code, then size',
  footprint: 'closest emission, energy and water intensities', disclosure: 'closest disclosure style (linguistic and consistency features)' };
function renderPeers(p) {
  if ($('peer-basis').value !== p.basis) return; // a newer basis was picked while this loaded
  const all = [p.company, ...p.peers];
  $('peer-basis-note').textContent = p.note || '';
  $('peers-note').textContent = `${p.peers.length} peers ${BASIS_TEXT[p.basis]}, among ${p.cohort_size} ${p.sector} filings in ${p.fy}. `
    + 'Each axis is the filing\'s pillar contribution as a sector percentile — further out = riskier on that pillar.';
  const avg = (k) => {
    const v = p.peers.map((x) => x.risk_profile[k]).filter((x) => x !== null);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  makeChart('peersRadar', 'peers-radar', {
    type: 'radar',
    data: { labels: p.pillars, datasets: [
      { label: p.company.company, data: p.pillars.map((k) => p.company.risk_profile[k]), borderColor: '#2a78d6',
        backgroundColor: 'rgba(42,120,214,0.10)', borderWidth: 2, pointRadius: 4, pointBackgroundColor: '#2a78d6', pointBorderColor: THEME.surface },
      { label: 'Peer average', data: p.pillars.map(avg), borderColor: '#eb6834', backgroundColor: 'rgba(235,104,52,0.06)',
        borderWidth: 2, pointRadius: 4, pointBackgroundColor: '#eb6834', pointBorderColor: THEME.surface },
    ] },
    options: baseOptions({
      scales: { r: { min: 0, max: 100, ticks: { stepSize: 25, color: THEME.text, backdropColor: 'transparent', font: { size: 9 } },
                     grid: { color: THEME.grid }, angleLines: { color: THEME.grid }, pointLabels: { color: THEME.text, font: { size: 11 } } } },
      plugins: { legend: { position: 'bottom', labels: { color: THEME.text, boxWidth: 12, font: { size: 11 } } },
                 tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${Math.round(c.parsed.r)}th percentile` } } },
    }),
  });
  const sorted = all.slice().sort((a, b) => b.GRS - a.GRS);
  makeChart('peersBar', 'peers-bar', {
    type: 'bar',
    data: { labels: sorted.map((x) => x.company), datasets: [{ data: sorted.map((x) => x.GRS),
      backgroundColor: sorted.map((x) => (x.symbol === p.company.symbol ? THEME.accent : THEME.neutral)), borderRadius: 4, maxBarThickness: 22 }] },
    options: baseOptions({
      indexAxis: 'y',
      onClick: (_, els) => { const x = els[0] && sorted[els[0].index]; if (x && x.symbol !== p.company.symbol) location.hash = `#${encodeURIComponent(x.symbol)}`; },
      scales: { x: { min: 0, max: 100, grid: { color: THEME.grid }, ticks: { color: THEME.text } },
                y: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 11 }, callback: (v, i) => (sorted[i].company.length > 28 ? `${sorted[i].company.slice(0, 27)}…` : sorted[i].company) } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `GRS ${c.parsed.x} · ${sorted[c.dataIndex].band}` } } },
    }),
  });
  const cols = [
    ['GRS', (x) => `${bandTag(x.band, x.GRS)}`], ['Turnover (₹ cr)', (x) => fmtVal(x.turnover_cr)],
    ['Talk–walk gap', (x) => signedFixed(x.gap)], ['Decoupled', (x) => (x.decoupled === null ? '—' : x.decoupled ? 'Yes' : 'No')],
    ['Scope 1+2 intensity', (x) => fmtVal(x.int_s12)], ['Renewable share', (x) => fmtVal(x.renew_share, 'share')],
    ['Quantified claims', (x) => fmtVal(x.specificity_index, 'share')], ['Hedges /100 words', (x) => fmtVal(x.hedge_density)],
    ['Copied from last year', (x) => fmtVal(x.verbatim_carryover, 'share')], ['BRSR Core assured', (x) => (x.core_assured ? 'Yes' : 'No')],
  ];
  $('peers-table').querySelector('thead').innerHTML = `<tr><th>Company</th>${cols.map(([h]) => `<th>${esc(h)}</th>`).join('')}</tr>`;
  $('peers-table').querySelector('tbody').innerHTML = all.map((x, i) => `<tr${i === 0 ? ' class="row-self"' : ''}>
    <td>${i === 0 ? `<strong>${esc(x.company)}</strong>` : companyLink(x.symbol, x.company)}${x.why ? `<div class="peer-why">${esc(x.why)}</div>` : ''}</td>${cols.map(([, f]) => `<td>${f(x)}</td>`).join('')}</tr>`).join('');
}

// ---------------------------------------------------------------- What-if simulator
const wi = { meta: null, overrides: {}, seq: 0 };
TAB_HOOKS.whatif = (c) => loadLazy('whatif', apiUrl(c, 'whatif'), (d) => { wi.meta = d; renderWhatIfControls(); renderRemediation(d.remediation); simulateNow(); });

function sliderStep(f) { return f.kind === 'binary' ? 1 : Math.max((f.max - f.min) / 200, 0.0001); }

function renderWhatIfControls() {
  const showAll = $('wi-show-all').checked;
  const feats = wi.meta.features.filter((f) => showAll || f.actionable);
  $('wi-controls').innerHTML = feats.map((f) => {
    const cur = f.feature in wi.overrides ? wi.overrides[f.feature] : f.current;
    const better = f.risk_direction > 0 ? 'lower is lower-risk' : f.risk_direction < 0 ? 'higher is lower-risk' : 'no fixed direction';
    if (f.kind === 'binary') {
      return `<div class="wi-control${f.feature in wi.overrides ? ' is-changed' : ''}" data-feature="${esc(f.feature)}">
        <label class="wi-label"><input type="checkbox" class="wi-input" data-feature="${esc(f.feature)}"${cur ? ' checked' : ''}>
          <span><strong>${esc(f.feature)}</strong><span class="muted small">${esc(f.description)}</span></span></label>
        <span class="muted small">As filed: ${f.current ? 'yes' : f.current === null ? 'n/a' : 'no'} · ${esc(f.pillar)}</span></div>`;
    }
    const medPct = f.sector_median === null ? null : Math.min(100, Math.max(0, ((f.sector_median - f.min) / (f.max - f.min || 1)) * 100));
    return `<div class="wi-control${f.feature in wi.overrides ? ' is-changed' : ''}" data-feature="${esc(f.feature)}">
      <div class="wi-label"><span><strong>${esc(f.feature)}</strong><span class="muted small">${esc(f.description)}</span></span>
        <output class="mono wi-out">${fmtVal(cur)}</output></div>
      <div class="wi-slider-wrap">
        <input type="range" class="wi-input" data-feature="${esc(f.feature)}" min="${f.min}" max="${f.max}" step="${sliderStep(f)}" value="${cur ?? f.min}"
          aria-label="${esc(f.feature)}">
        ${medPct !== null ? `<span class="wi-median" style="left:${medPct}%" title="Sector median ${fmtVal(f.sector_median)}"></span>` : ''}
      </div>
      <span class="muted small">As filed ${fmtVal(f.current)} · sector median ${fmtVal(f.sector_median)} · ${better}</span></div>`;
  }).join('');
}

const simulateSoon = debounce(() => simulateNow(), 140);
async function simulateNow() {
  const c = currentCompany;
  if (!c || !wi.meta) return;
  const seq = ++wi.seq;
  try {
    const r = await fetchJson('/api/simulate', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol: c.symbol, fy: c.focus_fy, overrides: wi.overrides }) });
    if (seq === wi.seq) renderSimulation(r);
  } catch (e) {
    if (seq === wi.seq) $('wi-delta').innerHTML = `<span class="form-error">Simulation failed: ${esc(e.message)}</span>`;
  }
}

function renderSimulation(r) {
  const score = (s) => `<span class="whatif-num">${fmt(s.GRS, 1)}</span>${bandTag(s.band)}`;
  $('wi-before').innerHTML = score(r.before);
  $('wi-after').innerHTML = score(r.after);
  const d = r.delta_grs;
  $('wi-delta').innerHTML = Object.keys(wi.overrides).length
    ? `<span class="delta ${d > 0 ? 'is-up' : 'is-down'}">${d > 0 ? '▲' : d < 0 ? '▼' : '▬'} ${signedFixed(d, 1)} pts</span>
       <span class="muted small">${Object.keys(wi.overrides).length} change${Object.keys(wi.overrides).length > 1 ? 's' : ''}</span>`
    : '<span class="muted small">Move a control to simulate</span>';
  const pillars = currentCompany.pillars; // fixed thesis order
  makeChart('wiPillars', 'wi-pillar-chart', {
    type: 'bar',
    data: { labels: pillars, datasets: [
      { label: 'As filed', data: pillars.map((p) => r.before.pillars[p]), backgroundColor: THEME.neutral, borderRadius: 4, maxBarThickness: 14 },
      { label: 'Simulated', data: pillars.map((p) => r.after.pillars[p]), backgroundColor: THEME.accent, borderRadius: 4, maxBarThickness: 14 },
    ] },
    options: baseOptions({
      animation: { duration: 200 }, indexAxis: 'y',
      scales: { x: { grid: { color: (c) => (c.tick.value === 0 ? THEME.zero : THEME.grid) }, ticks: { color: THEME.text },
                     title: { display: true, text: 'Pillar contribution (log-odds)', color: THEME.text } },
                y: { grid: { display: false }, ticks: { color: THEME.text, font: { size: 11 } } } },
      plugins: { legend: { position: 'bottom', labels: { color: THEME.text, boxWidth: 12, font: { size: 11 } } },
                 tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${signedFixed(c.parsed.x, 3)}` } } },
    }),
  });
}

function renderRemediation(rem) {
  const body = $('remediation-body');
  if (!rem.steps.length) {
    body.innerHTML = `<p class="muted">GRS ${fmt(rem.start_grs, 1)} — no single disclosure change in the model's action set moves this filing
      ${esc(rem.target_label)}.${rem.start_grs < 50 ? ' It is already in the Low band.' : ''}</p>`;
    return;
  }
  body.innerHTML = `
    <p>${rem.reached ? `<strong>${rem.steps.length} change${rem.steps.length > 1 ? 's' : ''}</strong> would take this filing from`
      : `The best ${rem.steps.length} changes move this filing from`} ${bandTag(rem.start_band, rem.start_grs)} to
      ${bandTag(rem.steps[rem.steps.length - 1].band_after, rem.final_grs)} — ${esc(rem.target_label)}${rem.reached ? '' : ' is not reached'}.</p>
    <ol class="remedy-list">${rem.steps.map((s) => `<li>
      <div><strong>${esc(s.action)}</strong>
        <div class="muted small mono">${esc(s.feature)}: ${fmtVal(s.from)} → ${fmtVal(s.to)} · ${esc(s.pillar)}</div></div>
      <div class="remedy-score"><span class="delta is-down">▼ ${signedFixed(s.delta, 1)}</span> ${bandTag(s.band_after, s.grs_after)}</div>
    </li>`).join('')}</ol>
    <button type="button" class="btn btn-secondary btn-sm" id="wi-apply">Apply this plan to the simulator</button>
    <p class="muted small">Targets are the dataset's 25th/75th percentile for each practice (the thesis counterfactual method).</p>`;
  $('wi-apply').addEventListener('click', () => {
    for (const s of rem.steps) wi.overrides[s.feature] = s.to;
    renderWhatIfControls();
    simulateNow();
  });
}

$('wi-controls').addEventListener('input', (e) => {
  const input = e.target.closest('.wi-input');
  if (!input) return;
  const f = wi.meta.features.find((x) => x.feature === input.dataset.feature);
  const v = input.type === 'checkbox' ? (input.checked ? 1 : 0) : Number(input.value);
  if (f.current !== null && Math.abs(v - f.current) < 1e-9) delete wi.overrides[f.feature];
  else wi.overrides[f.feature] = v;
  const ctl = input.closest('.wi-control');
  ctl.classList.toggle('is-changed', f.feature in wi.overrides);
  const out = ctl.querySelector('.wi-out');
  if (out) out.textContent = fmtVal(v);
  simulateSoon();
});
$('wi-show-all').addEventListener('change', () => wi.meta && renderWhatIfControls());
$('wi-reset').addEventListener('click', () => { wi.overrides = {}; if (wi.meta) { renderWhatIfControls(); simulateNow(); } });

// ---------------------------------------------------------------- portfolio storage + watch button
const PF_KEY = 'grs.portfolio.v1';
const pfStore = {
  read() { try { return localStorage.getItem(PF_KEY) || ''; } catch (_) { return ''; } },
  write(text) { try { localStorage.setItem(PF_KEY, text); } catch (_) { /* private mode: keep in memory only */ } refreshPortfolioCount(); },
  symbols() { return pfStore.read().split('\n').map((l) => l.split(/[,;\t]/)[0].trim().toUpperCase()).filter(Boolean); },
};

function refreshPortfolioCount() {
  const n = pfStore.symbols().filter((s) => s !== 'SYMBOL').length;
  const el = $('nav-portfolio-count');
  el.hidden = n === 0;
  el.textContent = n;
}

function updateWatchButton(sym) {
  const on = pfStore.symbols().includes(sym.toUpperCase());
  const btn = $('watch-btn');
  btn.classList.toggle('is-on', on);
  btn.setAttribute('aria-pressed', String(on));
  btn.querySelector('.watch-label').textContent = on ? 'In portfolio' : 'Add to portfolio';
}

$('watch-btn').addEventListener('click', () => {
  if (!currentCompany) return;
  const sym = currentCompany.symbol;
  const lines = pfStore.read().split('\n').filter((l) => l.trim());
  const has = lines.findIndex((l) => l.split(/[,;\t]/)[0].trim().toUpperCase() === sym.toUpperCase());
  if (has >= 0) lines.splice(has, 1); else lines.push(sym);
  pfStore.write(lines.join('\n'));
  updateWatchButton(sym);
});
refreshPortfolioCount();

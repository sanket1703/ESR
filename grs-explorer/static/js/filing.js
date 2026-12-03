/* The Filing tab: the company's own BRSR PDF with hoverable highlights.
 * Shares globals with main.js / company-extra.js: $, esc, TAB_HOOKS, loadLazy, apiUrl, signedFixed. */

const FILING_KINDS = {
  contradicted: 'Contradicted by filed data',
  weak: 'Claim that is vague, hedged or promotional',
  claim: 'Quantified claim',
  figure: 'Reported figure',
};
const filingState = { byId: new Map(), pinned: null };

function filingTipHtml(h) {
  const words = h.marks
    ? h.marks.map(([t, k]) => (k ? `<mark class="hl-${esc(k)}">${esc(t)}</mark>` : esc(t))).join('')
    : `<strong>${esc(h.text)}</strong>`;
  const drivers = h.drivers.length ? `<p class="tip-head">Related model inputs (whole filing)</p><ul>${h.drivers.map((d) =>
    `<li><span class="mono ${Math.abs(d.shap) < 0.005 ? 'muted' : d.shap > 0 ? 'tip-raise' : 'tip-lower'}">${signedFixed(d.shap, 2)}</span> ${esc(d.description)}
      <span class="muted">(${Math.abs(d.shap) < 0.005 ? 'no real effect' : d.shap > 0 ? 'raises risk' : 'lowers risk'})</span></li>`).join('')}</ul>` : '';
  return `<p class="tip-title"><span class="swatch hl-${h.kind}"></span>${esc(h.title)}</p>
    <p class="tip-quote">${words}</p><ul>${h.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>${drivers}`;
}

function showFilingTip(id, anchor) {
  const tip = $('filing-tip');
  tip.innerHTML = filingTipHtml(filingState.byId.get(id));
  tip.hidden = false;
  const a = anchor.getBoundingClientRect();
  const { offsetWidth: w, offsetHeight: h } = tip;
  const below = a.bottom + 8;
  tip.style.left = `${Math.max(8, Math.min(a.left, document.documentElement.clientWidth - w - 8))}px`;
  tip.style.top = `${below + h <= window.innerHeight ? below : Math.max(8, a.top - h - 8)}px`;
  document.querySelectorAll('.hl').forEach((el) => el.classList.toggle('is-on', Number(el.dataset.id) === id));
}

function hideFilingTip() {
  $('filing-tip').hidden = true;
  filingState.pinned = null;
  document.querySelectorAll('.hl.is-on').forEach((el) => el.classList.remove('is-on'));
}

function renderFiling(f, c) {
  hideFilingTip();
  const all = [...f.highlights, ...f.missing];
  filingState.byId = new Map(all.map((h) => [h.id, h]));
  $('filing-body').hidden = false;
  $('filing-fallback').hidden = true; // the filing bar has its own link
  $('filing-source').href = f.source_url;
  $('filing-summary').textContent = `${c.company}, ${f.fy}: ${f.highlights.length} of ${all.length} items from the analysis `
    + `located in the ${f.pages.length}-page PDF.${f.figures_available ? '' : ' Reported figures need data/interim/facts.parquet (pipeline stage 02).'}`;

  $('filing-legend').innerHTML = Object.entries(FILING_KINDS).map(([k, label]) => {
    const n = f.highlights.filter((h) => h.kind === k).length;
    return `<label><input type="checkbox" data-kind="${k}" checked ${n ? '' : 'disabled'}><span class="swatch hl-${k}"></span>${label} (${n})</label>`;
  }).join('');

  const boxes = f.pages.map(() => []);
  f.highlights.forEach((h) => h.spots.forEach((s) => s.rects.forEach(([x0, y0, x1, y1], i) => {
    // one tab stop per highlight, however many lines it spans
    const first = h.spots[0] === s && i === 0;
    boxes[s.page].push(`<button type="button" class="hl hl-${h.kind}" data-id="${h.id}" data-kind="${h.kind}"
      ${first ? `aria-label="${esc(`${h.title}: ${h.text}`)}"` : 'tabindex="-1" aria-hidden="true"'}
      style="left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%"></button>`);
  })));
  const marked = boxes.filter((b) => b.length).length;
  const pageUrl = (i) => apiUrl(c, `filing/page/${i}`);
  $('filing-pages').innerHTML = `<label class="small filing-all"><input type="checkbox" id="filing-all-pages">
      Show all ${f.pages.length} pages (${marked} have highlights)</label>`
    + f.pages.map((p, i) => `<figure class="filing-page${boxes[i].length ? '' : ' is-plain'}" data-page="${i}">
      <div class="filing-sheet" style="aspect-ratio:${p.w}/${p.h}">
        <img src="${pageUrl(i)}" loading="lazy" alt="Page ${i + 1} of the filing">${boxes[i].join('')}
      </div><figcaption>Page ${i + 1}</figcaption></figure>`).join('');
  $('filing-pages').classList.toggle('only-marked', marked > 0);
  $('filing-all-pages').checked = marked === 0;

  const item = (h, located) => `<li data-kind="${h.kind}"><button type="button" data-id="${h.id}">
    <span class="swatch hl-${h.kind}"></span><span><strong>${esc(h.title)}</strong>
    <span class="muted">${located ? `p. ${h.spots[0].page + 1} · ` : ''}${esc(h.text.length > 90 ? `${h.text.slice(0, 90)}…` : h.text)}</span></span></button></li>`;
  $('filing-list').innerHTML = f.highlights.map((h) => item(h, true)).join('');
  $('filing-missing-box').hidden = !f.missing.length;
  $('filing-missing-title').textContent = `Not located in the PDF (${f.missing.length})`;
  $('filing-missing').innerHTML = f.missing.map((h) => item(h, false)).join('');
}

TAB_HOOKS.filing = (c) => {
  // clear the previous company's pages while this one loads
  if (lazy.key !== companyKey(c) || !lazy.data.filing) $('filing-body').hidden = true;
  hideFilingTip();
  // offered while loading and after a failure, so the PDF stays reachable
  $('filing-fallback').hidden = false;
  $('filing-fallback').querySelector('a').href = apiUrl(c, 'filing/source');
  loadLazy('filing', apiUrl(c, 'filing'), renderFiling);
};

(() => {
  const body = $('filing-body');
  const idOf = (el) => Number(el.dataset.id);

  body.addEventListener('pointerover', (e) => {
    const hl = e.target.closest('.hl');
    if (hl && filingState.pinned === null) showFilingTip(idOf(hl), hl);
  });
  body.addEventListener('pointerout', (e) => {
    if (e.target.closest('.hl') && filingState.pinned === null) hideFilingTip();
  });
  body.addEventListener('focusin', (e) => { if (e.target.matches('.hl')) showFilingTip(idOf(e.target), e.target); });
  body.addEventListener('focusout', (e) => { if (e.target.matches('.hl') && filingState.pinned === null) hideFilingTip(); });

  body.addEventListener('click', (e) => {
    const hl = e.target.closest('.hl');
    const entry = e.target.closest('.filing-list button');
    if (hl) { showFilingTip(idOf(hl), hl); filingState.pinned = idOf(hl); return; }
    if (!entry) { hideFilingTip(); return; }
    const id = idOf(entry);
    const target = body.querySelector(`.hl[data-id="${id}"]`);
    hideFilingTip();
    if (target) target.scrollIntoView({ block: 'center' });
    showFilingTip(id, target || entry);
    filingState.pinned = id;
  });

  body.addEventListener('change', (e) => {
    if (e.target.id === 'filing-all-pages') $('filing-pages').classList.toggle('only-marked', !e.target.checked);
    const kind = e.target.dataset.kind;
    if (kind) body.querySelectorAll(`.hl[data-kind="${kind}"], .filing-list li[data-kind="${kind}"]`)
      .forEach((el) => { el.hidden = !e.target.checked; });
    hideFilingTip();
  });

  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideFilingTip(); });
  window.addEventListener('wheel', () => { if (!$('filing-tip').hidden) hideFilingTip(); }, { passive: true });
  document.querySelectorAll('.tab-btn').forEach((b) => b.addEventListener('click', () => { if (b.dataset.tab !== 'filing') hideFilingTip(); }));
})();

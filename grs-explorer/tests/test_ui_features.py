"""End-to-end scenarios for the deep-dive tabs and the Market / Portfolio / Methodology views."""
import json
import re

import pytest
from helpers import RUN_TIMEOUT, chart_size, no_horizontal_overflow, open_company, run_analysis
from playwright.sync_api import expect


def open_and_run(page, symbol):
    open_company(page, symbol)
    run_analysis(page)


def tab(page, name):
    page.click(f".tab-btn[data-tab={name}]")


def goto_view(page, view):
    page.click(f".nav-link[data-nav={view}]")
    expect(page.locator(f"#view-{view}")).to_be_visible()


# ---------------------------------------------------------------- overview additions
def test_red_flag_checklist(ui, samples, client):
    sym = samples["contradicted"] or samples["multi_year"]
    api = client.get(f"/api/company/{sym}").get_json()["red_flags"]
    open_and_run(ui, sym)
    expect(ui.locator("#flag-list .flag-item")).to_have_count(len(api["flags"]))
    if api["flags"]:
        expect(ui.locator("#flag-list .flag-item").first).to_contain_text(api["flags"][0]["title"])
    expect(ui.locator("#passed-summary")).to_have_text(f"{len(api['passed'])} checks passed")
    ui.click("#passed-summary")
    expect(ui.locator("#passed-list li")).to_have_count(len(api["passed"]))
    # severity is never colour-only: each badge carries its label
    for badge in ui.locator(".flag-item .sev-badge").all_inner_texts():
        assert re.search(r"High|Medium|Low|Info", badge)


def test_yoy_explainer_and_pillar_trend(ui, samples):
    open_and_run(ui, samples["multi_year"])
    pairs = ui.locator("#yoy-select option")
    assert pairs.count() >= 1
    expect(ui.locator("#yoy-body .yoy-headline")).to_contain_text("GRS")
    first = ui.locator("#yoy-body .yoy-headline").inner_text()
    if pairs.count() > 1:
        ui.select_option("#yoy-select", "0")
        expect(ui.locator("#yoy-body .yoy-headline")).not_to_have_text(first)
    # pillar rows in the fixed thesis order
    rows = ui.locator("#yoy-body .yoy-table").first.locator("tr td:first-child").all_inner_texts()
    assert [r.strip() for r in rows] == ["Linguistic quality", "Consistency", "Data integrity", "Assurance", "Controls"]
    s = chart_size(ui, "pillar-trend-chart")
    assert s and s["h"] > 150 and s["labels"] == ui.locator("#fy-select option").count()


def test_single_year_company_yoy_message(ui, samples):
    open_and_run(ui, samples["single_year"])
    expect(ui.locator("#yoy-body")).to_contain_text("Only one filing")
    expect(ui.locator("#yoy-select")).to_be_hidden()


def test_waterfall_chart(ui, samples, client):
    sym = samples["multi_year"]
    steps = len(client.get(f"/api/company/{sym}").get_json()["waterfall"]["steps"])
    open_and_run(ui, sym)
    tab(ui, "drivers")
    s = chart_size(ui, "waterfall-chart")
    assert s and s["labels"] == steps + 2 and s["h"] > 300  # baseline + steps + this filing
    expect(ui.locator("#waterfall-note")).to_contain_text("Red raises risk")


# ---------------------------------------------------------------- filing-year picker
def test_fy_picker_switches_the_analysed_filing(ui, samples, client):
    sym = samples["multi_year"]
    hist = client.get(f"/api/company/{sym}").get_json()["history"]
    early = hist[0]
    open_company(ui, sym)
    expect(ui.locator("#fy-select option")).to_have_count(len(hist))
    ui.select_option("#fy-select", early["fy"])
    expect(ui.locator("#c-score-num")).to_have_text(f"{early['GRS']:.1f}")
    assert ui.evaluate("location.hash") == f"#{sym}/{early['fy']}"
    run_analysis(ui)
    expect(ui.locator("#report-meta")).to_contain_text(early["fy"])
    with ui.expect_download() as dl:
        ui.click("#download-md-btn")
    assert early["fy"] in dl.value.suggested_filename


def test_fy_deep_link_and_invalid_year(ui, samples, client):
    sym = samples["multi_year"]
    fy = client.get(f"/api/company/{sym}").get_json()["fys"][0]
    ui.goto(f"{ui.base}/#{sym}/{fy}")
    expect(ui.locator("#fy-select")).to_have_value(fy)
    ui.allow_errors = True
    ui.goto(f"{ui.base}/#{sym}/FY1999-00")
    expect(ui.locator("#app-alert-text")).to_contain_text("no filing for FY1999-00")


# ---------------------------------------------------------------- performance tab
def test_performance_tab_is_lazy_and_renders(ui, samples):
    open_and_run(ui, samples["multi_year"])
    requested = []
    ui.on("request", lambda r: "/performance" in r.url and requested.append(r.url))
    tab(ui, "overview")
    ui.wait_for_timeout(300)
    assert not requested  # nothing fetched until the tab is opened
    tab(ui, "performance")
    expect(ui.locator("#perf-relative .sm-panel").first).to_be_visible()
    assert len(requested) == 1
    expect(ui.locator("#perf-table tbody tr").first).to_be_visible()
    first_metric = chart_size(ui, "perf-absolute-chart")
    assert first_metric and first_metric["h"] > 150
    ui.select_option("#perf-metric", "1")
    expect(ui.locator("#restatement-table tbody tr").first).to_be_visible()
    tab(ui, "overview")
    tab(ui, "performance")
    assert len(requested) == 1  # cached for the same company + filing


def test_performance_error_and_retry(ui, samples):
    open_and_run(ui, samples["multi_year"])
    ui.allow_errors = True
    ui.route("**/performance*", lambda r: r.fulfill(status=500, json={"error": "disk on fire"}))
    tab(ui, "performance")
    state = ui.locator('.lazy-state[data-lazy="performance"]')
    expect(state).to_contain_text("disk on fire")
    ui.unroute("**/performance*")
    state.locator(".lazy-retry").click()
    expect(state).to_be_hidden()
    expect(ui.locator("#perf-relative .sm-panel").first).to_be_visible()


# ---------------------------------------------------------------- claims explorer
def test_claims_explorer_filters(ui, samples):
    open_and_run(ui, samples["multi_year"])
    tab(ui, "claims")
    items = ui.locator("#claim-list .claim-item")
    expect(items.first).to_be_visible()
    total = int(re.search(r"of (\d+)", ui.locator("#explorer-count").inner_text()).group(1))
    assert items.count() == min(total, 50)
    chip = ui.locator('#explorer-chips .chip[data-filter="quantified"]')
    chip.click()
    expect(chip).to_have_attribute("aria-pressed", "true")
    for tags in ui.locator("#claim-list .claim-item .claim-tags").all_inner_texts():
        assert "quantified" in tags and "not quantified" not in tags
    chip.click()
    ui.fill("#explorer-search", "zzqq-no-such-claim")
    expect(ui.locator("#claim-list")).to_contain_text("No claims match")
    ui.fill("#explorer-search", "")
    expect(items.first).to_be_visible()
    # highlighted words are real <mark> spans inside the original sentence
    marks = ui.locator("#claim-list mark")
    if marks.count():
        assert re.search(r"hl-(hedge|puffery|aspiration)", marks.first.get_attribute("class"))


# ---------------------------------------------------------------- peers
def test_peers_tab_and_navigation(ui, samples):
    sym = samples["multi_year"]
    open_and_run(ui, sym)
    tab(ui, "peers")
    rows = ui.locator("#peers-table tbody tr")
    expect(rows.first).to_be_visible()
    assert rows.count() == 6  # the company + 5 peers
    expect(rows.first).to_have_class(re.compile("row-self"))
    radar = chart_size(ui, "peers-radar")
    assert radar and radar["labels"] == 5
    peer_link = rows.nth(1).locator("a.co-link")
    peer_name = peer_link.inner_text()
    peer_link.click()
    expect(ui.locator("#c-name")).to_have_text(peer_name)
    expect(ui.locator("#report")).to_be_hidden()


# ---------------------------------------------------------------- what-if
def score_of(page, sel):
    return float(page.locator(f"{sel} .whatif-num").inner_text())


def test_whatif_simulator(ui, samples):
    open_and_run(ui, samples["multi_year"])
    tab(ui, "whatif")
    expect(ui.locator("#wi-after .whatif-num")).to_be_visible()
    before = score_of(ui, "#wi-before")
    assert score_of(ui, "#wi-after") == before
    expect(ui.locator("#wi-delta")).to_contain_text("Move a control")
    n_actionable = ui.locator("#wi-controls .wi-control").count()
    ui.check("#wi-show-all")
    assert ui.locator("#wi-controls .wi-control").count() > n_actionable
    ui.uncheck("#wi-show-all")

    slider = ui.locator('#wi-controls input[type=range][data-feature="specificity_index"]')
    with ui.expect_response("**/api/simulate"):
        slider.fill(slider.get_attribute("max"))
    expect(ui.locator('.wi-control[data-feature="specificity_index"]')).to_have_class(re.compile("is-changed"))
    expect(ui.locator("#wi-delta")).to_contain_text("1 change")
    ui.click("#wi-reset")
    expect(ui.locator("#wi-delta")).to_contain_text("Move a control")
    expect(ui.locator("#wi-after .whatif-num")).to_have_text(f"{before:.1f}")


def test_whatif_apply_remediation_plan(ui, store, client):
    g = store.grs
    latest = g.sort_values("fy").groupby("symbol").tail(1)
    sym = next(s for s in latest[latest.GRS >= 80].symbol
               if client.get(f"/api/company/{s}/whatif").get_json()["remediation"]["steps"])
    rem = client.get(f"/api/company/{sym}/whatif").get_json()["remediation"]
    open_and_run(ui, sym)
    tab(ui, "whatif")
    expect(ui.locator("#remediation-body .remedy-list li")).to_have_count(len(rem["steps"]))
    ui.click("#wi-apply")
    expect(ui.locator("#wi-after .whatif-num")).to_have_text(f"{rem['final_grs']:.1f}")
    expect(ui.locator("#wi-controls .wi-control.is-changed")).to_have_count(len(rem["steps"]))


def test_switching_filing_resets_lazy_tabs(ui, samples, client):
    sym = samples["multi_year"]
    fys = client.get(f"/api/company/{sym}").get_json()["fys"]
    open_and_run(ui, sym)
    tab(ui, "whatif")
    expect(ui.locator("#wi-after .whatif-num")).to_be_visible()
    latest_score = ui.locator("#wi-before .whatif-num").inner_text()
    ui.select_option("#fy-select", fys[0])
    expect(ui.locator("#report")).to_be_hidden()
    run_analysis(ui)
    tab(ui, "whatif")
    expect(ui.locator("#wi-before .whatif-num")).not_to_have_text(latest_score)


# ---------------------------------------------------------------- watchlist → portfolio
def test_watchlist_feeds_portfolio(ui, samples):
    sym = samples["multi_year"]
    open_company(ui, sym)
    ui.click("#watch-btn")
    expect(ui.locator("#watch-btn")).to_have_attribute("aria-pressed", "true")
    expect(ui.locator("#nav-portfolio-count")).to_have_text("1")
    goto_view(ui, "portfolio")
    expect(ui.locator("#pf-text")).to_have_value(sym)
    expect(ui.locator("#pf-table tbody tr")).to_have_count(1)
    ui.reload()  # persisted in this browser
    expect(ui.locator("#nav-portfolio-count")).to_have_text("1")
    ui.click("#pf-table .pf-remove")
    expect(ui.locator("#pf-results")).to_be_hidden()
    expect(ui.locator("#nav-portfolio-count")).to_be_hidden()


# ---------------------------------------------------------------- market view
def test_market_view(ui):
    goto_view(ui, "market")
    assert ui.evaluate("location.hash") == "#/market"
    expect(ui.locator("#mk-tiles .kpi-tile")).to_have_count(6)
    expect(ui.locator("#mk-heatmap .hm-row[data-sector]").first).to_be_visible()
    for cid in ("mk-bands", "mk-quadrant", "mk-sector-profile"):
        s = chart_size(ui, cid)
        assert s and s["w"] > 200 and s["h"] > 150, cid
    expect(ui.locator("#mk-table tbody tr").first).to_be_visible()
    expect(ui.locator("#mk-count")).to_contain_text("filings")


def test_market_filters_sort_and_export(ui, tmp_path):
    goto_view(ui, "market")
    expect(ui.locator("#mk-table tbody tr").first).to_be_visible()
    sector = ui.locator("#mk-heatmap .hm-row[data-sector]").nth(2).get_attribute("data-sector")
    ui.locator("#mk-heatmap .hm-row[data-sector]").nth(2).click()
    expect(ui.locator("#mk-sector")).to_have_value(sector)
    for s in ui.locator("#mk-table tbody tr td:nth-child(2)").all_inner_texts()[:20]:
        assert s.strip() == sector
    ui.select_option("#mk-band", "Low")
    for b in ui.locator("#mk-table tbody .tag-band").all_inner_texts()[:20]:
        assert b.startswith("Low")
    ui.select_option("#mk-band", "")
    ui.click('#mk-table th[data-sort="GRS"]')  # GRS starts descending → click flips to ascending
    scores = [float(t.split("·")[1]) for t in ui.locator("#mk-table tbody .tag-band").all_inner_texts()[:15]]
    assert scores == sorted(scores)
    with ui.expect_download() as dl:
        ui.click("#mk-export")
    path = tmp_path / "s.csv"
    dl.value.save_as(path)
    lines = path.read_text().splitlines()
    assert lines[0].startswith("fy,symbol,company,sector,GRS")
    assert all(sector in line for line in lines[1:])


def test_market_chips_and_year(ui):
    goto_view(ui, "market")
    expect(ui.locator("#mk-table tbody tr").first).to_be_visible()
    ui.click('.chip[data-mk="decoupled"]')
    for row in ui.locator("#mk-table tbody tr").all_inner_texts()[:20]:
        assert "decoupled" in row or "No filings match" in row
    first_fy = ui.locator("#mk-fy option").last.inner_text().strip()
    ui.select_option("#mk-fy", first_fy)
    expect(ui.locator("#mk-tiles .kpi-tile").first).to_contain_text(first_fy)
    expect(ui.locator("#mk-movers")).to_contain_text("No previous year")


def test_market_company_link_opens_report(ui):
    goto_view(ui, "market")
    link = ui.locator("#mk-table tbody a.co-link").first
    expect(link).to_be_visible()
    name = link.inner_text()
    link.click()
    expect(ui.locator("#view-company")).to_be_visible()
    expect(ui.locator("#c-name")).to_have_text(name)
    expect(ui.locator('.nav-link[data-nav="company"]')).to_have_class(re.compile("is-active"))
    ui.go_back()
    expect(ui.locator("#view-market")).to_be_visible()


# ---------------------------------------------------------------- portfolio view
def test_portfolio_sample_and_unknown_symbols(ui):
    goto_view(ui, "portfolio")
    ui.click("#pf-sample")
    expect(ui.locator("#pf-results")).to_be_visible()
    n = len([l for l in ui.locator("#pf-text").input_value().splitlines() if l.strip()])
    expect(ui.locator("#pf-table tbody tr")).to_have_count(n)
    expect(ui.locator("#pf-tiles .kpi-tile")).to_have_count(4)
    weights = [float(w.rstrip("%")) for w in ui.locator("#pf-table tbody tr td:nth-child(4)").all_inner_texts()]
    assert abs(sum(weights) - 100) < 0.5
    ui.fill("#pf-text", "TCS, 50\nNOT_A_REAL_CO, 50")
    ui.click("#pf-analyse")
    expect(ui.locator("#pf-error")).to_contain_text("NOT_A_REAL_CO")
    expect(ui.locator("#pf-table tbody tr")).to_have_count(1)
    ui.fill("#pf-text", "TCS, -5")
    ui.click("#pf-analyse")
    expect(ui.locator("#pf-error")).to_contain_text("non-negative")


def test_portfolio_csv_upload(ui, tmp_path):
    f = tmp_path / "holdings.csv"
    f.write_text("symbol,weight\r\nTATASTEEL,60\r\nINFY,40\r\n")
    goto_view(ui, "portfolio")
    ui.set_input_files("#pf-file", str(f))
    expect(ui.locator("#pf-table tbody tr")).to_have_count(2)
    expect(ui.locator("#pf-table")).to_contain_text("60.0%")


# ---------------------------------------------------------------- methodology view
def test_methodology_view(ui, client):
    goto_view(ui, "methodology")
    expect(ui.locator("#md-tiles .kpi-tile")).to_have_count(4)
    auc = client.get("/api/methodology").get_json()["models"]["XGBoost — GRS"]["auc"]
    expect(ui.locator("#md-tiles")).to_contain_text(f"{auc:.3f}")
    for cid in ("md-models", "md-bands", "md-persistence", "md-ablation", "md-importance"):
        s = chart_size(ui, cid)
        assert s and s["w"] > 200, cid
    expect(ui.locator("#md-limits li")).to_have_count(8)
    expect(ui.locator("#md-limits")).to_contain_text("does not predict broken promises")


# ---------------------------------------------------------------- navigation + layout
def test_nav_round_trip_keeps_company(ui, samples):
    open_company(ui, samples["multi_year"])
    goto_view(ui, "methodology")
    expect(ui.locator("#view-company")).to_be_hidden()
    ui.click('.nav-link[data-nav="company"]')
    expect(ui.locator("#c-symbol")).to_contain_text(samples["multi_year"])
    assert ui.evaluate("location.hash") == f"#{samples['multi_year']}"


@pytest.mark.parametrize("width", [390, 900, 1280])
def test_new_views_do_not_scroll_sideways(ui, samples, width):
    ui.set_viewport_size({"width": width, "height": 900})
    for view in ("market", "portfolio", "changes", "methodology"):
        ui.goto(f"{ui.base}/#/{view}")
        ui.wait_for_timeout(1200)
        if view == "portfolio":
            ui.click("#pf-sample")
            expect(ui.locator("#pf-results")).to_be_visible()
        assert no_horizontal_overflow(ui), f"{view} scrolls sideways at {width}px"
    ui.goto(f"{ui.base}/#{samples['multi_year']}")
    expect(ui.locator("#run-analysis-btn")).to_be_enabled()
    run_analysis(ui)
    for t in ("performance", "peers", "whatif", "claims"):
        tab(ui, t)
        ui.wait_for_timeout(800)
        assert no_horizontal_overflow(ui), f"{t} tab scrolls sideways at {width}px"


# ---------------------------------------------------------------- theme
def grid_colour(page, canvas_id):
    return page.evaluate("(id) => Chart.getChart(document.getElementById(id)).options.scales.y.grid.color", canvas_id)


def test_theme_toggle_cycles_persists_and_redraws(ui, samples):
    open_and_run(ui, samples["multi_year"])
    light_grid = grid_colour(ui, "trend-chart")
    expect(ui.locator("#theme-btn")).to_have_attribute("aria-label", re.compile("automatic"))
    ui.click("#theme-btn")  # auto → light
    assert ui.evaluate("document.documentElement.dataset.theme") == "light"
    ui.click("#theme-btn")  # light → dark
    assert ui.evaluate("document.documentElement.dataset.theme") == "dark"
    bg = ui.evaluate("getComputedStyle(document.body).backgroundColor")
    assert bg == "rgb(15, 21, 32)"
    assert grid_colour(ui, "trend-chart") != light_grid  # charts re-drawn with dark tokens
    ui.reload()
    assert ui.evaluate("document.documentElement.dataset.theme") == "dark"  # remembered, applied before paint
    ui.click("#theme-btn")  # dark → auto
    assert ui.evaluate("document.documentElement.dataset.theme || 'auto'") == "auto"


def test_os_dark_preference_is_followed(browser, live_server):
    ctx = browser.new_context(color_scheme="dark")
    page = ctx.new_page()
    page.goto(live_server + "/#/market")
    expect(page.locator("#mk-tiles .kpi-tile").first).to_be_visible()
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(15, 21, 32)"
    page.click("#theme-btn")  # explicit Light beats the OS setting
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") != "rgb(15, 21, 32)"
    ctx.close()


# ---------------------------------------------------------------- Changes view
def test_changes_view_with_single_release(ui):
    goto_view(ui, "changes")
    expect(ui.locator("#dr-empty")).to_be_visible()
    expect(ui.locator("#dr-results")).to_be_hidden()
    expect(ui.locator("#dr-from")).to_be_disabled()


def test_changes_view_between_releases(ui, second_snapshot):
    goto_view(ui, "changes")
    expect(ui.locator("#dr-results")).to_be_visible()
    expect(ui.locator("#dr-tiles .kpi-tile")).to_have_count(6)
    expect(ui.locator("#dr-transitions tbody tr")).to_have_count(4)
    expect(ui.locator("#dr-transitions td.is-down").first).to_be_visible()
    expect(ui.locator("#dr-movers tbody tr").first).to_be_visible()
    assert chart_size(ui, "dr-hist")["labels"] == 10  # the ±1 bucket is described, not drawn
    expect(ui.locator("#dr-hist-note")).to_contain_text("moved less than 1 point")
    expect(ui.locator("#dr-added")).to_contain_text("FY2026-27")
    # swap direction via the pickers
    ui.select_option("#dr-from", second_snapshot["new"])
    ui.select_option("#dr-to", second_snapshot["base"])
    expect(ui.locator("#dr-tiles")).to_contain_text("1 new · 1 dropped")
    # open a mover: lands on that filing
    link = ui.locator("#dr-movers tbody a.co-link").first
    name = link.inner_text()
    link.click()
    expect(ui.locator("#c-name")).to_have_text(name)


def test_company_drift_note(ui, second_snapshot, client):
    sym, fy = second_snapshot["falling"][0]
    ui.goto(f"{ui.base}/#{sym}/{fy}")
    expect(ui.locator("#c-drift")).to_be_visible()
    expect(ui.locator("#c-drift")).to_contain_text("fell 40.0 pts since the previous data release")
    ui.click("#c-drift a")
    expect(ui.locator("#view-changes")).to_be_visible()


def test_no_drift_note_without_history(ui, samples):
    open_company(ui, samples["multi_year"])
    ui.wait_for_timeout(500)
    expect(ui.locator("#c-drift")).to_be_hidden()


# ---------------------------------------------------------------- peer basis
def test_peer_basis_switch(ui, samples):
    open_and_run(ui, samples["multi_year"])
    tab(ui, "peers")
    expect(ui.locator("#peers-table tbody tr")).to_have_count(6)
    balanced = ui.locator("#peers-table tbody tr td:first-child").all_inner_texts()
    ui.select_option("#peer-basis", "industry")
    expect(ui.locator("#peers-note")).to_contain_text("NIC industry code")
    expect(ui.locator("#peers-table .peer-why").first).to_contain_text("NIC")
    ui.select_option("#peer-basis", "disclosure")
    expect(ui.locator("#peers-note")).to_contain_text("disclosure style")
    expect(ui.locator("#peers-table .peer-why").first).to_contain_text("disclosure distance")
    ui.select_option("#peer-basis", "balanced")
    expect(ui.locator("#peers-note")).to_contain_text("size, industry and footprint")
    assert ui.locator("#peers-table tbody tr td:first-child").all_inner_texts() == balanced  # cached, same result

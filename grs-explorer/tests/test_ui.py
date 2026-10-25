"""End-to-end UI scenarios in headless Chromium against a live server.

Run: ../.venv/bin/python -m pytest tests/test_ui.py   (add --headed to watch)
"""
import json
import re

import pytest
from helpers import RUN_TIMEOUT, chart_size, company_url, no_horizontal_overflow, open_company, run_analysis, search
from playwright.sync_api import Page, expect


# ---------- landing ----------
def test_landing_page(ui):
    expect(ui.locator("#nav-coverage")).to_have_text(re.compile(r"[\d,]+ companies · FY\d{4}-\d{2} – FY\d{4}-\d{2}"))
    expect(ui.locator("#workspace")).to_be_hidden()
    expect(ui.locator("#app-alert")).to_be_hidden()


# ---------- search ----------
def test_search_shows_ranked_results(ui):
    search(ui, "tata")
    options = ui.locator("#search-results li[role=option]")
    expect(options.first).to_be_visible()
    assert options.count() > 1
    expect(options.first).to_have_class(re.compile("is-active"))
    expect(options.first.locator(".tag-band")).to_have_text(re.compile(r"(Low|Moderate|High|Critical) · \d+\.\d"))


def test_search_needs_two_characters(ui):
    ui.fill("#search-input", "t")
    ui.wait_for_timeout(400)
    expect(ui.locator("#search-results")).to_be_hidden()


@pytest.mark.parametrize("q", ["((", "zzqqxxnotacompany"])
def test_search_no_results_message(ui, q):
    search(ui, q)
    expect(ui.locator("#search-results .search-message")).to_contain_text("No companies match")


def test_search_keyboard_navigation(ui):
    search(ui, "tata")
    expect(ui.locator("#search-results li[role=option]").first).to_be_visible()
    second = ui.locator("#search-results li[role=option]").nth(1)
    second_symbol = second.locator(".mono").inner_text().split(" · ")[0]
    ui.keyboard.press("ArrowDown")
    expect(second).to_have_class(re.compile("is-active"))
    ui.keyboard.press("Enter")
    expect(ui.locator("#search-results")).to_be_hidden()
    expect(ui.locator("#c-symbol")).to_contain_text(second_symbol)


def test_search_escape_and_outside_click_close(ui):
    search(ui, "tata")
    ui.keyboard.press("Escape")
    expect(ui.locator("#search-results")).to_be_hidden()
    ui.keyboard.press("ArrowDown")  # reopens the previous results
    expect(ui.locator("#search-results")).to_be_visible()
    ui.click("h1")
    expect(ui.locator("#search-results")).to_be_hidden()


def test_search_ignores_stale_responses(ui):
    # make the response for "ta" arrive after the one for "tata"
    ui.evaluate("""() => {
        const orig = window.fetch;
        window.fetch = (url, opts) => String(url).endsWith('q=ta')
            ? new Promise((r) => setTimeout(r, 900)).then(() => orig(url, opts)) : orig(url, opts);
    }""")
    ui.fill("#search-input", "ta")
    ui.wait_for_timeout(300)  # debounce fires the slow request
    ui.fill("#search-input", "tata steel")
    expect(ui.locator("#search-results li[role=option]").first).to_contain_text("Tata Steel")
    ui.wait_for_timeout(1200)  # let the stale response land
    for name in ui.locator("#search-results li[role=option] strong").all_inner_texts():
        assert "tata steel" in name.lower()


def test_search_server_error_is_shown(ui):
    ui.route("**/api/companies*", lambda r: r.fulfill(status=500, body="boom"))
    ui.allow_errors = True  # the browser logs the failed request
    search(ui, "tata")
    expect(ui.locator("#search-results .search-message.is-error")).to_contain_text("Search failed")


# ---------- company selection ----------
def test_select_company_shows_summary(ui, samples):
    open_company(ui, samples["multi_year"])
    expect(ui.locator("#c-name")).not_to_be_empty()
    expect(ui.locator("#c-score-num")).to_have_text(re.compile(r"^\d+\.\d$"))
    expect(ui.locator("#c-latest-badge")).to_have_class(re.compile(r"band-(Low|Moderate|High|Critical)"))
    expect(ui.locator("#report")).to_be_hidden()
    assert ui.evaluate("location.hash") == f"#{samples['multi_year']}"


def test_ampersand_company_opens(ui, samples):
    # these symbols used to return NaN in their JSON, so clicking them did nothing
    open_company(ui, samples["ampersand"])
    name = ui.locator("#c-name").inner_text()
    assert name and name.lower() not in {"nan", "null", "undefined"}
    run_analysis(ui)


def test_critical_band_is_styled(ui, samples):
    if not samples["critical"]:
        pytest.skip("no Critical-band company in this dataset")
    open_company(ui, samples["critical"])
    expect(ui.locator("#c-score-band")).to_have_text("Critical")
    bg = ui.eval_on_selector("#c-latest-badge", "e => getComputedStyle(e).backgroundColor")
    assert bg not in ("rgba(0, 0, 0, 0)", "transparent")


def test_deep_link_and_back_button(ui, samples):
    a, b = samples["multi_year"], samples["single_year"]
    ui.goto(f"{ui.base}/#{a}")
    expect(ui.locator("#c-symbol")).to_contain_text(a)
    open_company(ui, b)
    ui.go_back()
    expect(ui.locator("#c-symbol")).to_contain_text(a)


def test_unknown_symbol_deep_link_shows_alert(ui):
    ui.allow_errors = True  # 404 is logged by the browser
    ui.goto(f"{ui.base}/#NOT_A_REAL_SYMBOL")
    expect(ui.locator("#app-alert")).to_be_visible()
    expect(ui.locator("#app-alert-text")).to_contain_text("No filings found")
    ui.click("#app-alert-close")
    expect(ui.locator("#app-alert")).to_be_hidden()


# ---------- full analysis ----------
def test_full_analysis_renders_every_section(ui, samples):
    open_company(ui, samples["multi_year"])
    ui.click("#run-analysis-btn")
    expect(ui.locator("#run-panel")).to_be_visible()
    expect(ui.locator("#run-analysis-btn")).to_be_disabled()
    expect(ui.locator("#stop-run-btn")).to_be_visible()
    expect(ui.locator("#report")).to_be_visible(timeout=RUN_TIMEOUT)
    expect(ui.locator("#run-panel")).to_be_hidden()
    expect(ui.locator("#run-analysis-btn")).to_be_enabled()
    expect(ui.locator("#report-meta")).to_contain_text(samples["multi_year"] and "GRS")

    # KPI strip
    expect(ui.locator(".kpi-tile")).to_have_count(6)
    expect(ui.locator(".kpi-tile").first.locator(".kpi-sparkline")).to_be_visible()
    for v in ui.locator(".kpi-tile-value").all_inner_texts():
        assert "null" not in v and "NaN" not in v and "undefined" not in v

    # Overview charts are drawn at a real size, only once the tab is visible
    for cid in ("trend-chart", "sector-dist-chart", "talkwalk-chart"):
        s = chart_size(ui, cid)
        assert s and s["w"] > 200 and s["h"] > 150, (cid, s)
    expect(ui.locator("#sector-rank-text")).to_contain_text("riskiest of")
    expect(ui.locator("#talk-walk-badges .flag-badge")).to_have_count(2)
    assert chart_size(ui, "drivers-chart") is None  # lazy: not drawn while hidden

    # Risk drivers tab
    ui.click(".tab-btn[data-tab=drivers]")
    s = chart_size(ui, "drivers-chart")
    assert s and s["w"] > 300 and s["h"] > 200 and s["labels"] == 6, s
    n_features = int(ui.locator("#tab-count-drivers").inner_text())
    expect(ui.locator("#features-table tbody tr")).to_have_count(n_features)
    expect(ui.locator("#kpi-table tbody tr").first).to_be_visible()

    # Claims tab
    ui.click(".tab-btn[data-tab=claims]")
    expect(ui.locator("#claim-stat-tiles .stat-tile")).to_have_count(4)
    s = chart_size(ui, "claim-topic-chart")
    assert s and s["w"] > 150 and s["h"] > 150, s
    expect(ui.locator("#claims-table tbody tr").first).to_be_visible()

    # Memo tab
    ui.click(".tab-btn[data-tab=memo]")
    expect(ui.locator("#memo-status")).to_have_text("Mode used: offline")
    expect(ui.locator("#memo-output blockquote")).not_to_be_empty()
    expect(ui.locator("#memo-output h4")).to_have_count(4)

    # only one tab panel visible at a time
    assert ui.locator(".tab-panel:visible").count() == 1


def test_contradicted_claims_table(ui, samples):
    if not samples["contradicted"]:
        pytest.skip("no company with contradicted claims")
    open_company(ui, samples["contradicted"])
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=claims]")
    expect(ui.locator("#verifications-card")).to_be_visible()
    expect(ui.locator("#verifications-table .status-pill.is-contradicted").first).to_be_visible()
    assert "—%" not in ui.locator("#verifications-table").inner_text()


def test_single_year_company(ui, samples):
    open_company(ui, samples["single_year"])
    run_analysis(ui)
    expect(ui.locator(".kpi-sparkline")).to_have_count(0)
    s = chart_size(ui, "trend-chart")
    assert s and s["labels"] == 1


def test_company_without_claims_shows_empty_states(ui, samples):
    sym = samples["multi_year"]

    def strip_claims(route):
        data = route.fetch().json()
        data.update(claims=[], verifications=[],
                    claim_breakdown={"total": 0, "by_topic": {}, "quantified_share": None, "hedge_rate": None,
                                     "puffery_rate": None, "aspirational_rate": None})
        route.fulfill(json=data)

    ui.route(company_url(sym), strip_claims)
    open_company(ui, sym)
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=claims]")
    expect(ui.locator("#claim-topic-empty")).to_be_visible()
    expect(ui.locator("#claims-table")).to_contain_text("No flagged claim sentences")
    expect(ui.locator("#verifications-card")).to_be_hidden()
    expect(ui.locator("#claim-stat-tiles")).to_contain_text("—")


def test_stop_cancels_run(ui, samples):
    open_company(ui, samples["multi_year"])
    ui.click("#run-analysis-btn")
    expect(ui.locator("#stage-features.is-active, #stage-features.is-done")).to_be_visible(timeout=5000)
    ui.click("#stop-run-btn")
    expect(ui.locator(".stage-item.is-stopped")).to_have_count(1)
    expect(ui.locator("#run-percent")).to_have_text("Stopped")
    expect(ui.locator("#run-panel")).to_be_hidden(timeout=3000)
    expect(ui.locator("#report")).to_be_hidden()
    expect(ui.locator("#run-analysis-btn")).to_be_enabled()
    run_analysis(ui)  # and it can be run again afterwards


def test_server_failure_during_run_is_reported_and_retryable(ui, samples):
    sym = samples["multi_year"]
    open_company(ui, sym)
    ui.allow_errors = True
    ui.route(company_url(sym), lambda r: r.fulfill(status=500, json={"error": "database exploded"}))
    ui.click("#run-analysis-btn")
    expect(ui.locator("#stage-evidence.is-error")).to_contain_text("database exploded")
    expect(ui.locator("#run-percent")).to_have_text("Failed")
    ui.wait_for_timeout(2500)
    expect(ui.locator("#run-panel")).to_be_visible()  # the reason stays on screen
    expect(ui.locator("#run-analysis-btn")).to_be_enabled()
    expect(ui.locator("#report")).to_be_hidden()
    ui.unroute(company_url(sym))
    run_analysis(ui)


def test_memo_failure_during_run_is_reported(ui, samples):
    open_company(ui, samples["multi_year"])
    ui.allow_errors = True
    ui.route("**/api/memo", lambda r: r.fulfill(status=500, body="<html>Internal Server Error</html>"))
    ui.click("#run-analysis-btn")
    expect(ui.locator("#stage-memo.is-error")).to_contain_text("Server returned 500", timeout=RUN_TIMEOUT)
    expect(ui.locator("#report")).to_be_hidden()


def test_chartjs_unavailable_is_reported(page: Page, live_server, samples):
    page.route("**/cdnjs.cloudflare.com/**", lambda r: r.abort())
    page.goto(live_server + "/")
    open_company(page, samples["multi_year"])
    page.click("#run-analysis-btn")
    expect(page.locator("#stage-scoring.is-error")).to_contain_text("Chart.js failed to load")


def test_switching_company_mid_run_cancels_it(ui, samples):
    a, b = samples["multi_year"], samples["single_year"]
    open_company(ui, a)
    ui.click("#run-analysis-btn")
    expect(ui.locator("#stage-kpi.is-active, #stage-kpi.is-done")).to_be_visible(timeout=5000)
    open_company(ui, b)
    ui.wait_for_timeout(3500)  # longer than the rest of the old run would have taken
    expect(ui.locator("#report")).to_be_hidden()
    expect(ui.locator("#run-panel")).to_be_hidden()
    expect(ui.locator("#c-symbol")).to_contain_text(b)
    run_analysis(ui)
    assert b in ui.locator("#report-meta").inner_text() or ui.locator("#c-name").inner_text() in ui.locator("#report-meta").inner_text()
    data_symbol = ui.evaluate("currentCompany.symbol")
    assert data_symbol == b


def test_rerun_after_switching_company_replaces_report(ui, samples):
    a, b = samples["multi_year"], samples["contradicted"] or samples["single_year"]
    open_company(ui, a)
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=memo]")
    open_company(ui, b)
    expect(ui.locator("#report")).to_be_hidden()
    run_analysis(ui)
    expect(ui.locator(".tab-btn[data-tab=overview]")).to_have_class(re.compile("is-active"))
    name_b = ui.locator("#c-name").inner_text()
    expect(ui.locator("#report-meta")).to_contain_text(name_b)
    expect(ui.locator("#memo-output blockquote")).to_contain_text(name_b.split()[0])


# ---------- memo / bring-your-own-key form ----------
def test_memo_form_fields_follow_provider(ui, samples):
    open_company(ui, samples["multi_year"])
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=memo]")
    expect(ui.locator("#memo-form")).to_be_hidden()
    ui.click("#toggle-llm-btn")
    expect(ui.locator("#memo-form")).to_be_visible()
    expect(ui.locator("#toggle-llm-btn")).to_have_text("Hide AI options")
    # elements carrying [hidden] must really be hidden (they were visible through CSS display rules)
    expect(ui.locator("#stop-memo-btn")).to_be_hidden()
    expect(ui.locator("#base-url-field")).to_be_hidden()
    expect(ui.locator("#model-input")).to_have_attribute("placeholder", re.compile("default: claude"))
    ui.select_option("#provider-select", "custom")
    expect(ui.locator("#base-url-field")).to_be_visible()
    expect(ui.locator("#model-input")).to_have_attribute("placeholder", re.compile("required"))
    ui.select_option("#provider-select", "openai")
    expect(ui.locator("#base-url-field")).to_be_hidden()


def test_memo_form_validates_before_sending(ui, samples):
    open_company(ui, samples["multi_year"])
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=memo]")
    ui.click("#toggle-llm-btn")
    sent = []
    ui.on("request", lambda r: "/api/memo" in r.url and sent.append(r))
    ui.click("#memo-form button[type=submit]")
    expect(ui.locator("#memo-form-error")).to_contain_text("API key")
    expect(ui.locator("#api-key-input")).to_have_class(re.compile("is-invalid"))
    ui.select_option("#provider-select", "custom")
    ui.fill("#api-key-input", "sk-test")
    ui.fill("#base-url-input", "not a url")
    ui.click("#memo-form button[type=submit]")
    expect(ui.locator("#memo-form-error")).to_contain_text("Base URL")
    expect(ui.locator("#memo-form-error")).to_contain_text("model name")
    ui.wait_for_timeout(300)
    assert not sent


def test_memo_llm_failure_falls_back_visibly(ui, samples):
    open_company(ui, samples["multi_year"])
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=memo]")
    ui.click("#toggle-llm-btn")
    ui.select_option("#provider-select", "custom")
    ui.fill("#base-url-input", "http://127.0.0.1:9/v1")  # nothing listens on the discard port
    ui.fill("#model-input", "test-model")
    ui.fill("#api-key-input", "sk-test")
    with ui.expect_request("**/api/memo") as req:
        ui.click("#memo-form button[type=submit]")
    assert json.loads(req.value.post_data)["api_key"] == "sk-test"
    expect(ui.locator("#memo-status")).to_contain_text("offline (llm failed)", timeout=15000)
    expect(ui.locator("#memo-status")).to_have_class(re.compile("is-warn"))
    expect(ui.locator("#memo-status")).to_contain_text("Could not reach")
    expect(ui.locator("#api-key-input")).to_have_value("")  # key cleared client-side
    expect(ui.locator("#stop-memo-btn")).to_be_hidden()
    expect(ui.locator("#memo-output blockquote")).to_be_visible()


def test_memo_llm_success_and_stop(ui, samples):
    open_company(ui, samples["multi_year"])
    run_analysis(ui)
    ui.click(".tab-btn[data-tab=memo]")
    ui.click("#toggle-llm-btn")

    llm_memo = {"headline": "LLM headline", "key_drivers": [], "mitigating_factors": [],
                "suggested_procedures": ["Do X"], "limitations": ["Y"]}

    def fake(route):
        route.fulfill(json={"memo": llm_memo, "mode_used": "llm", "guard_issues": [], "llm_error": None})

    ui.route("**/api/memo", fake)
    ui.fill("#api-key-input", "sk-test")
    ui.click("#memo-form button[type=submit]")
    expect(ui.locator("#memo-status")).to_contain_text("grounding guard passed")
    expect(ui.locator("#memo-output blockquote")).to_have_text("LLM headline")
    expect(ui.locator("#memo-output")).to_contain_text("None identified.")

    # a hanging provider can be stopped
    ui.unroute("**/api/memo")
    ui.route("**/api/memo", lambda r: None)  # never answers
    ui.fill("#api-key-input", "sk-test")
    ui.click("#memo-form button[type=submit]")
    expect(ui.locator("#stop-memo-btn")).to_be_visible()
    expect(ui.locator("#memo-form button[type=submit]")).to_be_disabled()
    ui.click("#stop-memo-btn")
    expect(ui.locator("#memo-status")).to_have_text("Stopped.")
    expect(ui.locator("#stop-memo-btn")).to_be_hidden()
    expect(ui.locator("#memo-form button[type=submit]")).to_be_enabled()


# ---------- downloads ----------
def test_downloads(ui, samples, tmp_path):
    sym = samples["multi_year"]
    open_company(ui, sym)
    run_analysis(ui)
    with ui.expect_download() as dl:
        ui.click("#download-md-btn")
    assert dl.value.suggested_filename.startswith(sym) and dl.value.suggested_filename.endswith("_GRS_report.md")
    md = (tmp_path / "r.md")
    dl.value.save_as(md)
    text = md.read_text()
    for heading in ("# ", "## GRS by fiscal year", "## Top risk drivers", "## Auditor memo (mode: offline)"):
        assert heading in text
    assert "undefined" not in text and "NaN" not in text

    with ui.expect_download() as dl:
        ui.click("#download-json-btn")
    path = tmp_path / "e.json"
    dl.value.save_as(path)
    payload = json.loads(path.read_text())
    assert payload["company"]["symbol"] == sym and payload["memo"]["mode_used"] == "offline"


# ---------- refresh ----------
def test_refresh_keeps_current_company(ui, samples):
    open_company(ui, samples["multi_year"])
    ui.click("#refresh-btn")
    expect(ui.locator("#refresh-btn")).to_be_disabled()
    expect(ui.locator("#refresh-btn")).to_be_enabled(timeout=30000)
    expect(ui.locator("#refresh-btn")).not_to_contain_text("Refreshing")
    expect(ui.locator("#refresh-btn")).to_contain_text("Refresh")
    expect(ui.locator("#c-symbol")).to_contain_text(samples["multi_year"])
    expect(ui.locator("#app-alert")).to_be_hidden()


def test_refresh_failure_is_shown(ui):
    ui.allow_errors = True
    ui.route("**/api/refresh", lambda r: r.fulfill(status=500, json={"error": "pipeline outputs missing"}))
    ui.click("#refresh-btn")
    expect(ui.locator("#app-alert-text")).to_contain_text("Refresh failed: pipeline outputs missing")
    expect(ui.locator("#refresh-btn")).to_be_enabled()


# ---------- responsive layout ----------
@pytest.mark.parametrize("width", [390, 768, 1280])
def test_no_horizontal_overflow(ui, samples, width):
    ui.set_viewport_size({"width": width, "height": 900})
    assert no_horizontal_overflow(ui)
    open_company(ui, samples["multi_year"])
    run_analysis(ui)
    for tab in ("overview", "drivers", "claims", "memo"):
        ui.click(f".tab-btn[data-tab={tab}]")
        ui.wait_for_timeout(150)
        assert no_horizontal_overflow(ui), f"{tab} tab scrolls sideways at {width}px"
    ui.click(".tab-btn[data-tab=memo]")
    ui.click("#toggle-llm-btn")
    assert no_horizontal_overflow(ui)


def test_report_header_not_hidden_under_sticky_nav(ui, samples):
    open_company(ui, samples["multi_year"])
    run_analysis(ui)
    ui.wait_for_timeout(900)  # smooth scroll
    nav_bottom = ui.eval_on_selector(".nav", "e => e.getBoundingClientRect().bottom")
    report_top = ui.eval_on_selector("#report", "e => e.getBoundingClientRect().top")
    assert report_top >= nav_bottom - 1

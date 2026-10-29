"""Browser helpers shared by the UI test modules."""
import re

from playwright.sync_api import expect

RUN_TIMEOUT = 45_000  # generous: the run has ~4 s of staged waits, slow or busy machines need headroom


def search(page, q):
    page.fill("#search-input", q)
    expect(page.locator("#search-results")).to_be_visible()


def open_company(page, symbol):
    search(page, symbol)
    page.locator("#search-results li[role=option]", has_text=symbol).first.click()
    expect(page.locator("#c-symbol")).to_contain_text(symbol)
    expect(page.locator("#run-analysis-btn")).to_be_enabled()


def run_analysis(page):
    page.click("#run-analysis-btn")
    expect(page.locator("#report")).to_be_visible(timeout=RUN_TIMEOUT)


def chart_size(page, canvas_id):
    """Rendered size of a Chart.js canvas, or None if no chart is attached."""
    return page.evaluate("""(id) => {
        const c = Chart.getChart(document.getElementById(id));
        return c ? { w: c.width, h: c.height, labels: c.data.labels.length } : null;
    }""", canvas_id)


def company_url(sym):
    """The company endpoint with or without ?fy= — but not its /claims, /peers, ... sub-resources."""
    return re.compile(rf"/api/company/{re.escape(sym)}(\?.*)?$")


def no_horizontal_overflow(page):
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

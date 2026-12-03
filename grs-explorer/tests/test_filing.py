"""Locating XBRL sentences and figures on PDF pages (no network: pages are synthetic)."""
import filing


def page(text, y=0.1):
    return {"text": text, "boxes": [None if c.isspace() else (0.01 * i, y, 0.01 * i + 0.009, y + 0.02)
                                    for i, c in enumerate(text)]}


def locate(pages, sentence):
    return filing.locate_sentence(pages, filing._text_index(pages), sentence)


def test_sentence_matches_despite_punctuation_and_case():
    pages = [page("Nothing here."), page("We REDUCED water-use, across sites.")]
    spots = locate(pages, "We reduced water use across sites")
    assert [s["page"] for s in spots] == [1] and len(spots[0]["rects"]) == 1


def test_absent_or_tiny_sentence_is_not_located():
    pages = [page("We reduced water use across sites.")]
    assert locate(pages, "We planted ten thousand trees") == []
    assert locate(pages, "water use") == []


def test_figure_prefers_the_row_holding_both_years():
    numbers = filing._numbers([page("see 88,738.21", 0.1), page("total 88,738.21 9,498.65", 0.5)])
    spot = filing.locate_figure(numbers, 88738.21, 9498.65)
    assert (spot["page"], spot["match"]) == (1, "row")


def test_ambiguous_or_indistinct_figures_are_not_guessed():
    twice = filing._numbers([page("88,738.21"), page("88,738.21")])
    assert filing.locate_figure(twice, 88738.21, None) is None
    assert filing.locate_figure(filing._numbers([page("500")]), 500.0, None) is None
    assert filing.locate_figure(filing._numbers([page("2")]), 1.7859, None) is None


def test_unknown_company_and_year_are_rejected(client):
    assert client.get("/api/company/NOSUCH/filing").status_code == 404
    assert client.get("/api/company/NOSUCH/filing/page/0").status_code == 404


def test_unavailable_pdf_is_reported(client, samples, monkeypatch):
    def fail(symbol, fy):
        raise filing.FilingUnavailable("NSE did not return a PDF for this link.")
    monkeypatch.setattr(filing, "pdf_path", fail)
    r = client.get(f"/api/company/{samples['multi_year']}/filing")
    assert r.status_code == 404 and "NSE" in r.get_json()["error"]


def test_neighbouring_sideways_lines_stay_separate():
    column = lambda x: [(x, 0.5 - 0.005 * i, x + 0.018, 0.505 - 0.005 * i) for i in range(20)]  # reads upwards
    rects = filing._line_rects(column(0.56) + column(0.58))
    assert len(rects) == 2 and all(r[2] - r[0] < 0.019 for r in rects)


def test_source_redirects_only_to_nse(client, samples, monkeypatch):
    url = f"/api/company/{samples['multi_year']}/filing/source"
    monkeypatch.setattr(filing, "pdf_url", lambda s, f: "https://nsearchives.nseindia.com/corporate/x.pdf")
    r = client.get(url)
    assert r.status_code == 302 and r.headers["Location"].startswith("https://nsearchives.nseindia.com/")
    monkeypatch.setattr(filing, "pdf_url", lambda s, f: "https://example.com/x.pdf")
    assert client.get(url).status_code == 404

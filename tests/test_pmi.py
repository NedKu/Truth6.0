import ast
from datetime import date
from pathlib import Path

import pytest
import requests
import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from pmi import ISM_NEWS_URL, ISM_REPORTS_URL, fetch_latest_pmi, parse_ism_report, pmi_trend


SOURCE = ISM_REPORTS_URL + "pmi/november/"


def report(rows=None, title="November 2026"):
    rows = rows if rows is not None else [("Nov 2026", 55.4), ("Oct 2026", 55.5), ("Sep 2026", 54.5)]
    cells = "".join(f'<tr><th scope="row">{m}</th><td>{v}</td></tr>' for m, v in rows)
    return f'''<h1>{title} ISM<sup>&reg;</sup> <em>Manufacturing PMI<sup>&reg;</sup> Report</em></h1>
    <p>The PMI decreased. Forecast 99.9, New Orders 56.9.</p>
    <table><tr><th>Index</th><th>Nov</th><th>Oct</th></tr><tr><td>New Orders</td><td>56.9</td><td>55.5</td></tr></table>
    <table><tr><th>Month</th><th><center>Manufacturing PMI<sup>&reg;</sup></center></th></tr>{cells}</table>
    <table><tr><th>Month</th><th>New Orders</th></tr><tr><th>Nov 2026</th><td>56.9</td></tr></table>'''


def test_real_report_shape_selects_actual_headline_values_sorted_by_observation_month():
    data = parse_ism_report(report(rows=[("Sep 2026", 54.5), ("Nov 2026", 55.4), ("Oct 2026", 55.5)]), SOURCE, date(2026, 12, 5))
    assert data["observations"] == [
        {"month": "2026-09", "value": 54.5},
        {"month": "2026-10", "value": 55.5},
        {"month": "2026-11", "value": 55.4},
    ]


@pytest.mark.parametrize("html", [
    report().replace("Manufacturing PMI", "Services PMI"),
    report().replace("Sep 2026", "Aug 2026"),
    report().replace("55.4", "nan"),
    report().replace("55.4", "101"),
    report().replace("55.4", "Forecast"),
    report(rows=[("Nov 2026", 55.4), ("Oct 2026", 55.5), ("Sep 2026", 54.5), ("Nov 2026", 55.1)]),
    report().replace("Nov 2026", "Dec 2026"),
    "<html>Please sign in</html>",
])
def test_rejects_wrong_series_missing_month_conflicts_and_bad_values(html):
    with pytest.raises(ValueError):
        parse_ism_report(html, SOURCE, date(2026, 12, 5))


def test_january_release_preserves_previous_year_and_split_history_tables():
    html = report(rows=[("Dec 2026", 51), ("Nov 2026", 50), ("Oct 2026", 49)], title="December 2026")
    assert parse_ism_report(html, SOURCE, date(2027, 1, 5))["report_month"] == "2026-12"
    with pytest.raises(ValueError):
        parse_ism_report(html, SOURCE, date(2026, 12, 31))


class Response:
    def __init__(self, text):
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = 200

    def raise_for_status(self):
        pass


class Session:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, **kwargs):
        page = self.pages.get(url, requests.HTTPError("404"))
        if isinstance(page, Exception):
            raise page
        return Response(page)


def test_directory_failure_uses_verified_month_report_and_records_warning():
    data = fetch_latest_pmi(date(2026, 12, 5), Session({SOURCE: report()}))
    assert data["observations"][-1]["value"] == 55.4
    assert data["pending_release"] is False
    assert data["warnings"]


def test_selects_newest_release_even_if_directory_links_are_oldest_first():
    october = ISM_REPORTS_URL + "pmi/october/"
    old = report(rows=[("Oct 2026", 55.5), ("Sep 2026", 54.5), ("Aug 2026", 54.6)], title="October 2026")
    index = f'<a href="{october}">Past</a><a href="{SOURCE}">Current</a>'
    data = fetch_latest_pmi(date(2026, 12, 5), Session({ISM_REPORTS_URL: index, october: old, SOURCE: report()}))
    assert data["report_month"] == "2026-11"


def test_stale_report_is_flagged_in_release_week_and_rejected_after_day_seven():
    old = report(rows=[("Oct 2026", 55.5), ("Sep 2026", 54.5), ("Aug 2026", 54.6)], title="October 2026")
    session = Session({ISM_REPORTS_URL + "pmi/october/": old})
    assert fetch_latest_pmi(date(2026, 12, 5), session)["pending_release"] is True
    with pytest.raises(ValueError, match="過期"):
        fetch_latest_pmi(date(2026, 12, 8), session)


def test_http_failure_never_returns_numerical_defaults():
    with pytest.raises(ValueError):
        fetch_latest_pmi(date(2026, 12, 5), Session({}))


def press_release():
    html = report().replace('<h1>', '<h1>Manufacturing PMI® at 55.4%; ')
    # PR Newswire puts two Month/PMI column pairs in a single table.
    html = html.replace('<center>Manufacturing PMI<sup>&reg;</sup></center></th></tr>',
                        '<center>Manufacturing PMI<sup>&reg;</sup></center></th><th>Month</th><th>Manufacturing PMI®</th></tr>')
    for month, value in [("Nov 2026", "55.4"), ("Oct 2026", "55.5"), ("Sep 2026", "54.5")]:
        html = html.replace(f'<th scope="row">{month}</th><td>{value}</td></tr>',
                            f'<th scope="row">{month}</th><td>{value}</td><td>May 2026</td><td>54.0</td></tr>')
    return html + '<h2>News provided by</h2><a href="/news/institute-for-supply-management/">Institute for Supply Management</a>'


def test_official_press_release_fallback_decodes_utf8_and_reads_four_column_history():
    url = "https://www.prnewswire.com/news-releases/manufacturing-pmi-at-55-4-november-2026-ism-manufacturing-pmi-report-123.html"
    session = Session({ISM_NEWS_URL: f'<a href="{url}">Manufacturing PMI</a>', url: press_release()})
    data = fetch_latest_pmi(date(2026, 12, 5), session)
    assert data["source_url"] == url
    assert "PR Newswire" in data["source_label"]
    assert [o["value"] for o in data["observations"]] == [54.5, 55.5, 55.4]


def test_rejects_press_release_from_a_different_publisher():
    with pytest.raises(ValueError, match="發布者"):
        parse_ism_report(press_release().replace("Institute for Supply Management</a>", "Other Publisher</a>"),
                         "https://www.prnewswire.com/news-releases/test.html", date(2026, 12, 5))


@pytest.mark.parametrize("values,expected", [([54.5, 55.5, 55.4], "Flat"),
    ([49, 50, 51], "Up"), ([51, 50, 49], "Down"), ([50, 50, 50], "Flat"),
    ([None, 51, 52], "Unavailable"), ([50, float("nan"), 52], "Unavailable")])
def test_three_period_trend(values, expected):
    assert pmi_trend(values) == expected


def app(info):
    at = AppTest.from_string('''
import streamlit as st
from pmi_ui import render_pmi_sidebar
values, trend = render_pmi_sidebar(st.session_state.get("info"), "network failed")
st.write({"trend": trend, "values": values})
''')
    at.session_state["info"] = info
    return at.run()


def info():
    data = parse_ism_report(report(), SOURCE, date(2026, 12, 5))
    data.update(fetched_at="2026-12-05T00:00:00+00:00", pending_release=False, warnings=[])
    return data


def test_sidebar_shows_all_three_values_and_keeps_month_rollovers_and_revisions_fresh():
    data = info()
    at = app(data)
    assert not at.exception
    assert [x.value for x in at.number_input] == [54.5, 55.5, 55.4]
    assert all(x.disabled for x in at.number_input)
    data["observations"] = [{"month": "2026-10", "value": 55.5}, {"month": "2026-11", "value": 55.4}, {"month": "2026-12", "value": 55.6}]
    at.session_state["info"] = data
    at.run()
    assert [x.value for x in at.number_input] == [55.5, 55.4, 55.6]
    data["observations"][-1]["value"] = 55.7
    at.session_state["info"] = data
    at.run()
    assert at.number_input[-1].value == 55.7


def test_sidebar_failure_and_partial_manual_input_do_not_classify():
    at = app(None)
    assert not at.exception
    assert [x.value for x in at.number_input] == [None, None, None]
    assert "待核實" in at.info[0].value
    at.checkbox[0].check().run()
    at.number_input[2].set_value(55.4).run()
    assert "待核實" in at.info[0].value
    at.checkbox[0].uncheck().run()
    assert [x.value for x in at.number_input] == [None, None, None]


def test_pending_release_keeps_values_visible_but_disables_classification():
    data = info()
    data["pending_release"] = True
    at = app(data)
    assert [x.value for x in at.number_input] == [54.5, 55.5, 55.4]
    assert "待核實" in at.info[0].value


def test_missing_pmi_does_not_call_merrill_classifier_or_adjust_allocation():
    tree = ast.parse(Path("truthasset.py").read_text())
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "combine_merrill_subresults")
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), "truthasset.py", "exec"), namespace)
    result = namespace["combine_merrill_subresults"]("BLS/FRED", None, None, 3, 3, 3, 3, 4, 4)
    assert result["phase"] == "待核實"
    assert "滯脹" not in result["phase"]


@pytest.mark.parametrize("pmi_data,expected_phase", [(None, "待核實"), (info(), "📈 成長")])
def test_full_dashboard_with_available_and_missing_pmi(pmi_data, expected_phase):
    tree = ast.parse(Path("truthasset.py").read_text())
    fetchers = {"fetch_system_data", "fetch_macro_data", "fetch_pmi_data",
                "fetch_cnn_fear_greed", "fetch_native_ftd_history"}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in fetchers:
            node.body = ast.parse(f'return st.session_state["fixtures"]["{node.name}"]').body
            node.decorator_list = []
    script = ast.unparse(ast.fix_missing_locations(tree))
    index = pd.bdate_range(end="2026-12-03", periods=520)
    close = pd.DataFrame({symbol: np.linspace(90, 120, len(index))
                          for symbol in ["VT", "0050.TW", "QQQ", "^GSPC", "^VIX", "SPY"]}, index=index)
    fixtures = {
        "fetch_system_data": (close, close * 100, close - 1),
        "fetch_macro_data": (None, None, None),
        "fetch_pmi_data": (pmi_data, "fixture missing"),
        "fetch_cnn_fear_greed": None,
        "fetch_native_ftd_history": (pd.DataFrame(), "fixture missing"),
    }
    at = AppTest.from_string(script, default_timeout=30)
    at.session_state["fixtures"] = fixtures
    at.run()
    assert not at.exception
    assert [m.value for m in at.metric if "Clock Phase" in m.label] == [expected_phase, expected_phase]

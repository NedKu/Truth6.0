"""Fetch dated US ISM Manufacturing PMI observations, never substitute defaults."""

import calendar
from datetime import date, datetime, timezone
import math
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


ISM_REPORTS_URL = "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-pmi-reports/"
ISM_NEWS_URL = "https://www.prnewswire.com/news/institute-for-supply-management/"
REPORT_PATH = urlparse(ISM_REPORTS_URL).path + "pmi/"
MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): number for number, name in enumerate(calendar.month_abbr) if name})


def shift_month(month, offset):
    ordinal = month.year * 12 + month.month - 1 + offset
    year, month_index = divmod(ordinal, 12)
    return date(year, month_index + 1, 1)


def _text(element):
    return " ".join(element.get_text(" ", strip=True).replace("®", "").split())


def parse_ism_report(html, source_url, as_of=None):
    """Read only the headline PMI history tables, excluding subindexes/services."""
    as_of = as_of or date.today()
    soup = BeautifulSoup(html, "html.parser")
    distributed_release = urlparse(source_url).netloc == "www.prnewswire.com"
    if distributed_release:
        providers = [h.find_next_sibling("a") for h in soup.select("h2") if _text(h).lower() == "news provided by"]
        if not any(a and a.get("href") == "/news/institute-for-supply-management/"
                   and _text(a) == "Institute for Supply Management" for a in providers):
            raise ValueError("新聞稿發布者不是 Institute for Supply Management")
    report_months = set()
    for heading in soup.select("h1, h2"):
        match = re.fullmatch(r"(?:Manufacturing PMI at [0-9.]+%; )?([A-Za-z]+) (\d{4}) ISM Manufacturing PMI Report", _text(heading), re.I)
        if match and match[1].lower() in MONTHS:
            report_months.add(date(int(match[2]), MONTHS[match[1].lower()], 1))
    if len(report_months) != 1:
        raise ValueError("缺少明確的美國 ISM 製造業 PMI 報告月份")
    report_month = report_months.pop()
    if report_month >= as_of.replace(day=1):
        raise ValueError("PMI 報告屬於尚未完成或未來月份")

    observations = {}
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        headers = [_text(cell).lower() for cell in rows[0].find_all(["th", "td"])]
        if headers not in (["month", "manufacturing pmi"], ["month", "manufacturing pmi"] * 2):
            continue
        for row in rows[1:]:
            cells = [_text(cell) for cell in row.find_all(["th", "td"])]
            if cells and re.match(r"^(Average for 12 months|High|Low)\b", cells[0], re.I):
                continue
            if len(cells) != len(headers):
                raise ValueError("PMI 歷史表欄位不完整")
            for index in range(0, len(cells), 2):
                match = re.fullmatch(r"([A-Za-z]+) (\d{4})", cells[index])
                if not match or match[1].lower() not in MONTHS:
                    raise ValueError("PMI 歷史表月份無法識別")
                month = date(int(match[2]), MONTHS[match[1].lower()], 1)
                value = float(cells[index + 1])
                if not math.isfinite(value) or not 0 < value <= 100:
                    raise ValueError("PMI 數值超出有效範圍")
                if month in observations and observations[month] != value:
                    raise ValueError("PMI 同月份出現衝突數值")
                observations[month] = value
    months = [shift_month(report_month, offset) for offset in (-2, -1, 0)]
    if not observations or max(observations) != report_month or any(m not in observations for m in months):
        raise ValueError("PMI 必須包含報告當月及前兩個連續月份")
    return {
        "observations": [{"month": m.isoformat()[:7], "value": observations[m]} for m in months],
        "source_url": source_url,
        "source_label": ("ISM 官方新聞稿（PR Newswire）" if distributed_release else "ISM 官網") + "｜美國製造業 PMI（季節調整）",
        "report_month": report_month.isoformat()[:7],
    }


def _get_html(session, url, headers):
    response = session.get(url, timeout=(10, 20), headers=headers, allow_redirects=False)
    response.raise_for_status()
    if 300 <= response.status_code < 400:
        raise ValueError(f"{url} 轉向其他頁面，未取得公開月報")
    # Both publishers use UTF-8. Parsing bytes avoids requests' ISO-8859-1 fallback.
    return response.content


def fetch_latest_pmi(as_of=None, session=None):
    """Discover current reports; keep each three-month window from one release."""
    as_of = as_of or datetime.now(timezone.utc).date()
    if session is None:
        session = requests.Session()
        retry = Retry(total=1, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
        session.mount("https://", HTTPAdapter(max_retries=retry))
    headers = {"User-Agent": "Mozilla/5.0"}
    previous_month = shift_month(as_of.replace(day=1), -1)
    links, errors = [], []
    try:
        soup = BeautifulSoup(_get_html(session, ISM_REPORTS_URL, headers), "html.parser")
        for anchor in soup.find_all("a", href=True):
            url = urljoin(ISM_REPORTS_URL, anchor["href"])
            parsed = urlparse(url)
            if parsed.scheme == "https" and parsed.netloc == "www.ismworld.org" and re.fullmatch(
                re.escape(REPORT_PATH) + r"[a-z]+/", parsed.path
            ) and url not in links:
                links.append(url)
    except (requests.RequestException, ValueError) as exc:
        errors.append(f"ISM 目錄：{exc}")
    # The public reports also have stable month URLs; the directory can redirect
    # to the membership portal. The report's own year/month must still validate.
    for offset in (-1, -2):
        month = shift_month(as_of.replace(day=1), offset)
        url = urljoin(ISM_REPORTS_URL, f"pmi/{calendar.month_name[month.month].lower()}/")
        if url not in links:
            links.append(url)
    reports = []
    for url in links[:2]:
        try:
            report = parse_ism_report(_get_html(session, url, headers), url, as_of)
            reports.append(report)
            if report["report_month"] == previous_month.isoformat()[:7]:
                break
        except (requests.RequestException, ValueError) as exc:
            errors.append(f"{url}: {exc}")
    if not reports or max(r["report_month"] for r in reports) < previous_month.isoformat()[:7]:
        try:
            soup = BeautifulSoup(_get_html(session, ISM_NEWS_URL, headers), "html.parser")
            release_links = []
            for anchor in soup.find_all("a", href=True):
                url = urljoin(ISM_NEWS_URL, anchor["href"])
                parsed = urlparse(url)
                if parsed.scheme == "https" and parsed.netloc == "www.prnewswire.com" and re.fullmatch(
                    r"/news-releases/manufacturing-pmi-at-[a-z0-9-]+-ism-manufacturing-pmi-report-\d+\.html", parsed.path
                ) and url not in release_links:
                    release_links.append(url)
            for url in release_links[:2]:
                try:
                    report = parse_ism_report(_get_html(session, url, headers), url, as_of)
                    reports.append(report)
                    if report["report_month"] == previous_month.isoformat()[:7]:
                        break
                except (requests.RequestException, ValueError) as exc:
                    errors.append(f"{url}: {exc}")
            if not release_links:
                errors.append("ISM 官方新聞稿目錄未提供製造業月報")
        except (requests.RequestException, ValueError) as exc:
            errors.append(f"ISM 官方新聞稿：{exc}")
    if not reports:
        raise ValueError("；".join(errors))
    latest = max(reports, key=lambda report: report["report_month"])
    # In the release week the prior report may still be the latest published one.
    # After day 7, never silently use a report older than the preceding month.
    latest_month = date.fromisoformat(latest["report_month"] + "-01")
    oldest_allowed = shift_month(previous_month, -1) if as_of.day <= 7 else previous_month
    if latest_month < oldest_allowed:
        raise ValueError(f"PMI 資料過期：最新只到 {latest['report_month']}")
    latest["pending_release"] = latest_month < previous_month
    latest["warnings"] = errors if urlparse(latest["source_url"]).netloc != "www.ismworld.org" else []
    latest["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return latest


def pmi_trend(values):
    """Preserve the dashboard's existing three-observation comparison rule."""
    if len(values) != 3 or any(v is None or not math.isfinite(v) or not 0 < v <= 100 for v in values):
        return "Unavailable"
    older, previous, current = values
    if current > previous and current > older:
        return "Up"
    if current < previous and current < older:
        return "Down"
    return "Flat"

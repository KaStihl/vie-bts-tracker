"""
Scraper for Vienna Airport (VIE) monthly traffic results.

Source: https://viennaairport.com/en/company/investor_relations/news/traffic_results_1

The page lists ~190 news items. Monthly traffic headlines look like

  "June 2026 Traffic Results: 4,039,311 passengers handled by the Flughafen Wien
   Group (+0.2%) and 2,832,434 passengers at Vienna Airport (-5.9%)"

but the wording drifts over the years ("Traffic result:", "Traffic results -",
"... and 2,109,407 by Vienna Airport", "Passengers in the Flughafen-Wien Group"),
and from 2023 backwards the headline carries no percentage at all. The parser
therefore requires only what matters -- a month/year at the start and exact
passenger counts for the Group and for Vienna Airport -- and treats the
percentages as optional (year-over-year change can be derived from the previous
year's month downstream).

Headlines with rounded counts ("2.0 million passengers") or without both exact
counts (quarterly / annual business results) are returned as unparsed.
"""

import re
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .http_util import make_session

URL = "https://viennaairport.com/en/company/investor_relations/news/traffic_results_1"

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}

# A headline is monthly traffic only if it STARTS with "<Month> <Year>".
MONTH_YEAR_PATTERN = re.compile(
    r"^\s*(?P<month>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<year>\d{4})\b",
    re.IGNORECASE,
)

PCT = r"\(\s*([+\-−][\d.]+)\s*%\s*\)"
NUM = r"(\d{1,3}(?:,\d{3})+)"
GROUP_NAME = r"Flughafen[\s-]+Wien[\s-]+Group"

# "<n> passengers [(+x%)] [handled] by|in [the] Flughafen Wien Group [(+x%)]"
GROUP_PATTERN = re.compile(
    NUM + r"\s*passengers\s*(?:" + PCT + r"\s*)?(?:handled\s+)?(?:by|in)\s+(?:the\s+)?" + GROUP_NAME + r"\s*(?:" + PCT + r")?",
    re.IGNORECASE,
)

# "<n> passengers at Vienna Airport [(x%)]"  /  "<n> by Vienna (International) Airport"
VIE_PATTERN = re.compile(
    r"(?:and\s+)?" + NUM + r"\s*(?:passengers\s+)?(?:at|by)\s+Vienna\s+(?:International\s+)?Airport\s*(?:" + PCT + r")?",
    re.IGNORECASE,
)


def _pct(raw: Optional[str]) -> Optional[float]:
    return float(raw.replace("−", "-")) if raw else None


@dataclass
class VieMonthlyRecord:
    airport_code: str
    year: int
    month: int
    passengers: int
    yoy_change_pct: Optional[float]
    group_passengers: Optional[int]
    group_yoy_pct: Optional[float]
    source_url: str
    raw_headline: str


def fetch_html(url: str = URL, session=None) -> str:
    session = session or make_session()
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    return resp.text


def parse_headline(headline: str) -> Optional[VieMonthlyRecord]:
    """One monthly record from a headline, or None if it is not an exact monthly traffic headline."""
    my = MONTH_YEAR_PATTERN.search(headline)
    if not my:
        return None
    gm = GROUP_PATTERN.search(headline)
    vm = VIE_PATTERN.search(headline)
    if not (gm and vm):
        return None

    vie_passengers = int(vm.group(1).replace(",", ""))
    group_passengers = int(gm.group(1).replace(",", ""))
    # Sanity: Vienna Airport is always a strict subset of the Group.
    if not (0 < vie_passengers < group_passengers):
        return None

    return VieMonthlyRecord(
        airport_code="VIE",
        year=int(my.group("year")),
        month=MONTHS[my.group("month").lower()],
        passengers=vie_passengers,
        yoy_change_pct=_pct(vm.group(2)),
        group_passengers=group_passengers,
        group_yoy_pct=_pct(gm.group(2) or gm.group(3)),
        source_url=URL,
        raw_headline=headline,
    )


def parse(html: str) -> tuple[list[VieMonthlyRecord], list[str]]:
    """Returns (parsed_records, unparsed_headline_texts)."""
    soup = BeautifulSoup(html, "html.parser")
    full_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))

    item_pattern = re.compile(
        r"\d{2}/\d{2}/\d{4}\s*\|\s*IR-Traffic results\s*(.+?)more details", re.IGNORECASE
    )

    records: dict[tuple[int, int], VieMonthlyRecord] = {}
    unparsed: list[str] = []
    for headline in item_pattern.findall(full_text):
        headline = headline.strip()
        record = parse_headline(headline)
        if record is None:
            unparsed.append(headline)
        else:
            records.setdefault((record.year, record.month), record)  # newest item first wins

    return list(records.values()), unparsed


# --- results releases ("Flughafen Wien AG in Q1-3/2026: ...") -------------------------------------------------
# From autumn 2026 the airport put the October figures only into its nine-month results release; no separate
# "October 2026 Traffic Results" headline exists, so the monthly list above has no October. The release article
# itself carries the month in plain sentences:
#   "Passenger volume at Vienna Airport in the month of October 2026 equalled 2,827,597 travellers, a drop of 7.7%
#    from the previous year."
#   "In the month of October 2026, the Flughafen Wien Group (Vienna Airport, Malta Airport and Kosice Airport)
#    handled a total of 3,957,927 passengers (-3.3% vs. October 2025)."
_MONTH_NAMES = "January|February|March|April|May|June|July|August|September|October|November|December"
RELEASE_VIE_RE = re.compile(
    r"Passenger volume at Vienna Airport in the month of (?P<month>" + _MONTH_NAMES + r")\s+(?P<year>\d{4})\s+equalled\s+"
    + NUM + r"\s+travellers,\s+a\s+(?P<word>drop|decline|decrease|fall|increase|growth|rise|gain)\s+of\s+(?P<pct>[\d.]+)\s*%",
    re.IGNORECASE)
RELEASE_GROUP_RE = re.compile(
    r"In the month of (?P<month>" + _MONTH_NAMES + r")\s+(?P<year>\d{4}),\s+the\s+" + GROUP_NAME + r"\s*\([^)]*\)\s*handled a total of\s+"
    + NUM + r"\s+passengers\s*\(\s*(?P<pct>[+\-−]?[\d.]+)\s*%", re.IGNORECASE)
_NEGATIVE = {"drop", "decline", "decrease", "fall"}
RELEASE_MAX_AGE_DAYS = 120          # only look into recent releases: a release is useful right after it appears


def parse_results_release(text: str, url: str) -> Optional[VieMonthlyRecord]:
    """The month described in the plain sentences of a results release, or None."""
    text = re.sub(r"\s+", " ", text)
    vm = RELEASE_VIE_RE.search(text)
    if not vm:
        return None
    passengers = int(vm.group(3).replace(",", ""))
    pct = float(vm.group("pct"))
    yoy = -pct if vm.group("word").lower() in _NEGATIVE else pct
    month, year = MONTHS[vm.group("month").lower()], int(vm.group("year"))
    group_passengers = group_yoy = None
    gm = RELEASE_GROUP_RE.search(text)
    if gm and MONTHS[gm.group("month").lower()] == month and int(gm.group("year")) == year:
        group_passengers = int(gm.group(3).replace(",", ""))
        group_yoy = _pct(gm.group("pct"))
    if group_passengers is not None and not (0 < passengers < group_passengers):
        return None                  # Vienna Airport is always a strict subset of the Group
    return VieMonthlyRecord(
        airport_code="VIE", year=year, month=month, passengers=passengers, yoy_change_pct=yoy,
        group_passengers=group_passengers, group_yoy_pct=group_yoy, source_url=url,
        raw_headline=f"{vm.group('month')} {year} (from the results release): {passengers:,} passengers at Vienna Airport")


def results_release_links(html: str, today: Optional[date] = None, max_age_days: int = RELEASE_MAX_AGE_DAYS) -> list[str]:
    """Links of recent list items that are NOT exact monthly headlines (quarterly results releases)."""
    today = today or date.today()
    soup = BeautifulSoup(html, "html.parser")
    links: list[str] = []
    for a in soup.find_all("a", href=True):
        if "news_beitrag_id" not in a["href"]:
            continue
        node, text = a, ""
        for _ in range(6):                       # climb to the list item that holds date + headline
            node = node.parent
            if node is None:
                break
            text = re.sub(r"\s+", " ", node.get_text(" ", strip=True))
            if "IR-Traffic results" in text:
                break
        m = re.search(r"(\d{2})/(\d{2})/(\d{4})\s*\|\s*IR-Traffic results\s*(.+?)(?:more details|$)", text, re.IGNORECASE)
        if not m:
            continue
        item_date = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if today - item_date > timedelta(days=max_age_days) or parse_headline(m.group(4).strip()) is not None:
            continue
        links.append(urljoin(URL, a["href"]))
    return list(dict.fromkeys(links))


def scrape() -> tuple[list[dict], list[str]]:
    html = fetch_html()
    records, unparsed = parse(html)
    have = {(r.year, r.month) for r in records}
    session = make_session()
    for link in results_release_links(html):
        try:
            resp = session.get(link, timeout=30)
            resp.encoding = "utf-8"
            rec = parse_results_release(BeautifulSoup(resp.text, "html.parser").get_text(" ", strip=True), link)
        except Exception as exc:                  # a release that cannot be read must not stop the rest
            print(f"  (results release not read: {link}: {exc})")
            continue
        if rec and (rec.year, rec.month) not in have:
            records.append(rec)
            have.add((rec.year, rec.month))
            print(f"  month from results release: {rec.year}-{rec.month:02d} {rec.passengers:,}")
    return [asdict(r) for r in records], unparsed


if __name__ == "__main__":
    recs, skipped = scrape()
    print(f"Parsed {len(recs)} monthly records, skipped {len(skipped)} non-monthly/rounded headlines.")
    for r in recs[:5]:
        print(r)

"""
Scraper for Bratislava Airport (BTS) monthly passenger statistics.

Source: https://www.bts.aero/en/airport/press/latest-news/?year={year}&page={page}

BTS press releases are free-form natural language, not a consistent template.
extract_monthly_figure() turns one article into at most one MONTHLY passenger
figure, and is deliberately conservative -- it returns None rather than guess:

  * Cumulative / annual figures are rejected ("from January to the end of
    March", "first quarter", "in 2024 ... a total of", "one-millionth
    passenger"). Earlier versions stored these as monthly rows (e.g. the
    Q1-2025 total of 273,807 and the 2024 annual total of 1,948,008), which
    produced phantom spikes in the dashboard.
  * Rounded counts ("more than 360,000", "246,000") are ignored: they are not
    the airport's real count.
  * The growth percentage is OPTIONAL. Many releases only give the count; the
    year-over-year change can be derived downstream from last year's month.
  * The month must be unambiguous: exactly one distinct month name or ordinal
    ("the ninth month of the year") in the article lead. Otherwise the figure is
    kept as an unverified candidate for manual review.
  * The DATA year is derived from the publication date: a release is published
    after the month it reports on, so if the month is not earlier than the
    publication month it belongs to the previous year (a January release about
    December is December of last year, not of the current year).

Also grabs the static annual table from /en/airport/press/statistics/ for
yearly totals, which IS structured and fully reliable.
"""

import re
import time
from dataclasses import dataclass, asdict
from datetime import date
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .http_util import make_session

BASE = "https://www.bts.aero/en/airport/press/latest-news/"
STATS_URL = "https://www.bts.aero/en/airport/press/statistics/"

MONTH_NAMES = {
    "January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
    "July": 7, "August": 8, "September": 9, "October": 10, "November": 11, "December": 12,
}
ORDINAL_MONTHS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
}

_MONTH_ALT = "|".join(MONTH_NAMES)
LEAD_CHARS = 900  # the headline figure is always in the first paragraph

# A count with thousands separators: "625,742", "1 948 008", "163 949".
COUNT_RE = re.compile(r"(?<![\d,.])(\d{1,3}(?:[,  ]\d{3})+)(?![\d])")
# The count must be talking about passengers.
PASSENGER_NEAR_RE = re.compile(r"passenger|traveller|travelers|travellers", re.IGNORECASE)
APPROX_BEFORE_RE = re.compile(
    r"(more than|over|around|approximately|approx\.?|nearly|almost|about|exceeding|up to|at least)\s*$",
    re.IGNORECASE,
)

# Anything that makes the figure a total over several months or a whole year.
CUMULATIVE_RE = re.compile(
    rf"from\s+(?:{_MONTH_ALT})\s+(?:to|until|through)\b"
    r"|first\s+(?:quarter|half|three months|four months|\w+\s+months)"
    r"|since the beginning of the year|year[- ]to[- ]date|since the start of the year"
    r"|summer months|winter months|\bmillionth\b"
    r"|\bin\s+20\d{2}\b"                      # "... in 2024" => annual
    r"|closed\s+20\d{2}|the (?:whole|entire) year",
    re.IGNORECASE,
)

PCT_AFTER_RE = re.compile(
    r"(?P<num>\d{1,3}(?:[.,]\d+)?)\s*(?:%|percent)\s*(?:year[- ]on[- ]year\s+)?(?P<word>increase|growth|rise|decrease|decline|drop|fall)",
    re.IGNORECASE,
)
PCT_BEFORE_RE = re.compile(
    r"(?P<word>increase|growth|rise|decrease|decline|drop|fall)\s+of\s+(?P<num>\d{1,3}(?:[.,]\d+)?)\s*(?:%|percent)",
    re.IGNORECASE,
)
NEGATIVE_WORDS = {"decrease", "decline", "drop", "fall"}


@dataclass
class MonthlyFigure:
    passengers: int
    yoy_pct: Optional[float]
    month: Optional[int]
    approximate: bool


def _months_in(text: str) -> set[int]:
    """Month numbers named in `text` (capitalised names only, so the verb 'may' is ignored)
    plus ordinal forms such as 'the ninth month of the year'."""
    found = {MONTH_NAMES[m] for m in re.findall(rf"\b({_MONTH_ALT})\b", text)}
    for word, num in ORDINAL_MONTHS.items():
        if re.search(rf"\b{word}\s+month\b", text, re.IGNORECASE):
            found.add(num)
    return found


def infer_month(text: str) -> Optional[int]:
    """The month number if exactly one distinct month is referred to, else None."""
    found = _months_in(text)
    return found.pop() if len(found) == 1 else None


def data_year(month: int, published_day_month_year: str) -> int:
    """Year the figure belongs to, from the publication date ('DD. MM. YYYY').
    Releases come out after the month they describe, so month >= publication
    month means the previous calendar year."""
    parts = re.findall(r"\d+", published_day_month_year)
    pub_month, pub_year = int(parts[1]), int(parts[2])
    return pub_year if month < pub_month else pub_year - 1


def extract_monthly_figure(lead: str) -> Optional[MonthlyFigure]:
    """Extract one monthly passenger figure from an article lead, or None."""
    # The listing page appends the NEXT article's headline after each "More..."
    # link; cut the teaser there so that headline cannot leak into this one.
    lead = re.split(r"More\.\.\.", lead, maxsplit=1)[0]
    text = re.sub(r"\s+", " ", lead[:LEAD_CHARS]).strip()

    if CUMULATIVE_RE.search(text):
        return None

    count_match = None
    for m in COUNT_RE.finditer(text):
        window = text[max(0, m.start() - 60): m.end() + 60]
        if PASSENGER_NEAR_RE.search(window):
            count_match = m
            break
    if count_match is None:
        return None

    passengers = int(re.sub(r"[,  ]", "", count_match.group(1)))
    if passengers < 10_000:
        return None
    # "more than 360,000" or a round "246,000": a rounded figure, not the real count.
    approximate = passengers % 1000 == 0 or bool(
        APPROX_BEFORE_RE.search(text[max(0, count_match.start() - 20): count_match.start()])
    )

    yoy = None
    for regex in (PCT_AFTER_RE, PCT_BEFORE_RE):
        pm = regex.search(text)
        if pm:
            value = float(pm.group("num").replace(",", "."))
            if value <= 1000:
                yoy = -value if pm.group("word").lower() in NEGATIVE_WORDS else value
                break

    return MonthlyFigure(passengers=passengers, yoy_pct=yoy, month=infer_month(text), approximate=approximate)


CARDINAL_MONTHS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                   "ten": 10, "eleven": 11, "twelve": 12}
# "first nine months of 2026", "first quarter", "first half", "from January to September"
_THROUGH_RES = (
    (re.compile(r"first\s+(" + "|".join(CARDINAL_MONTHS) + r")\s+months", re.IGNORECASE),
     lambda m: CARDINAL_MONTHS[m.group(1).lower()]),
    (re.compile(r"first\s+quarter", re.IGNORECASE), lambda m: 3),
    (re.compile(r"first\s+half", re.IGNORECASE), lambda m: 6),
    (re.compile(rf"from\s+January\s+(?:to|until|through)\s+({_MONTH_ALT})\b"), lambda m: MONTH_NAMES[m.group(1)]),
)


@dataclass
class CumulativeFigure:
    through_month: int          # the total covers January .. through_month
    passengers: int
    yoy_pct: Optional[float]


def extract_cumulative_figure(lead: str) -> Optional[CumulativeFigure]:
    """A year-to-date total that starts in January ("handled 3,693,231 passengers in the first nine months").
    Only totals starting in January qualify: they are what lets a missing month be derived (see
    db.derive_bts_months_from_totals). Annual totals, rounded counts and other ranges are ignored."""
    lead = re.split(r"More\.\.\.", lead, maxsplit=1)[0]
    text = re.sub(r"\s+", " ", lead[:LEAD_CHARS]).strip()
    through = None
    for regex, to_month in _THROUGH_RES:
        m = regex.search(text)
        if m:
            through = to_month(m)
            break
    if through is None or through < 2:
        return None
    for m in COUNT_RE.finditer(text):
        window = text[max(0, m.start() - 60): m.end() + 60]
        if not PASSENGER_NEAR_RE.search(window):
            continue
        passengers = int(re.sub(r"[,  ]", "", m.group(1)))
        if (passengers < 100_000 or passengers % 1000 == 0
                or APPROX_BEFORE_RE.search(text[max(0, m.start() - 20): m.start()])):
            return None
        yoy = None
        for regex in (PCT_AFTER_RE, PCT_BEFORE_RE):
            pm = regex.search(text)
            if pm:
                value = float(pm.group("num").replace(",", "."))
                if value <= 1000:
                    yoy = -value if pm.group("word").lower() in NEGATIVE_WORDS else value
                    break
        return CumulativeFigure(through_month=through, passengers=passengers, yoy_pct=yoy)
    return None


@dataclass
class BtsCandidateRecord:
    airport_code: str
    published_date: str            # DD. MM. YYYY as shown on the site
    title: str
    passengers_mentioned: int
    yoy_pct_mentioned: Optional[float]
    article_url: str
    context_sentence: str
    inferred_month: Optional[int]  # None => ambiguous, needs manual review
    data_year: Optional[int]       # year the figure belongs to (None when month unknown)


@dataclass
class BtsAnnualRecord:
    airport_code: str
    year: int
    scheduled: int
    nonscheduled: int
    other: int
    total: int


def fetch(url: str, session=None) -> str:
    session = session or make_session()
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    return resp.text


def parse_news_page(html: str, url: str) -> list[BtsCandidateRecord]:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)
    blocks = re.split(r"(?=\d{2}\.\s*\d{2}\.\s*\d{4}\s*[–-])", text)

    records: list[BtsCandidateRecord] = []
    for block in blocks:
        date_match = re.match(r"(\d{2}\.\s*\d{2}\.\s*\d{4})", block)
        if not date_match:
            continue
        lead = block[date_match.end():]
        figure = extract_monthly_figure(lead)
        if figure is None or figure.approximate:
            continue
        published = date_match.group(1)
        records.append(
            BtsCandidateRecord(
                airport_code="BTS",
                published_date=published,
                title=lead.lstrip(" –-\n")[:80].split("\n")[0],
                passengers_mentioned=figure.passengers,
                yoy_pct_mentioned=figure.yoy_pct,
                article_url=url,
                context_sentence=re.sub(r"\s+", " ", lead[:300]).strip(),
                inferred_month=figure.month,
                data_year=data_year(figure.month, published) if figure.month else None,
            )
        )
    return records


ARTICLE_LOOKBACK_DAYS = 120  # only recent releases are worth opening in full (older ones are already stored)


@dataclass
class ListingItem:
    published_date: str   # DD. MM. YYYY as shown on the site
    title: str
    teaser: str
    article_url: str


def _published_on(published_day_month_year: str) -> date:
    d, m, y = (int(p) for p in re.findall(r"\d+", published_day_month_year)[:3])
    return date(y, m, d)


def listing_items(html: str, base_url: str = BASE) -> list[ListingItem]:
    """Items of a news listing page, with the link to the full article."""
    soup = BeautifulSoup(html, "html.parser")
    items: list[ListingItem] = []
    for li in soup.select("li.news-list-item"):
        link = li.select_one("a.news-list-title-link")
        date_tag = li.select_one(".news-list-date")
        intro = li.select_one(".news-list-introduction")
        if not (link and date_tag and link.get("href")):
            continue
        teaser = re.sub(r"\s+", " ", intro.get_text(" ", strip=True)) if intro else ""
        teaser = re.split(r"More\.\.\.", teaser, maxsplit=1)[0]
        teaser = re.sub(r"^\s*" + re.escape(date_tag.get_text(strip=True)) + r"\s*[–-]?\s*", "", teaser)
        items.append(ListingItem(
            published_date=date_tag.get_text(strip=True),
            title=link.get_text(strip=True),
            teaser=teaser,
            article_url=urljoin(base_url, link["href"]),
        ))
    return items


def items_needing_full_article(items: list[ListingItem], today: Optional[date] = None) -> list[ListingItem]:
    """Recent releases about passenger traffic whose teaser carries no usable figure.

    The listing shows only the first paragraph. For some releases (e.g. 11 Nov 2026,
    "Ten months, ten historic records") the number sits further down the article, so
    the teaser-only parser silently missed the whole month."""
    today = today or date.today()
    wanted = []
    for it in items:
        if extract_monthly_figure(it.teaser) or extract_cumulative_figure(it.teaser):
            continue  # the teaser already gave a figure (or a total the db can derive from)
        if not PASSENGER_NEAR_RE.search(it.title + " " + it.teaser):
            continue
        try:
            age = (today - _published_on(it.published_date)).days
        except (ValueError, IndexError):
            continue
        if 0 <= age <= ARTICLE_LOOKBACK_DAYS:
            wanted.append(it)
    return wanted


# A sentence whose passenger count comes AFTER words like these is about an earlier period
# ("The previous annual record was set last year, when it handled a total of 2,438,215 passengers").
PRIOR_PERIOD_RE = re.compile(r"last year|previous|previously|annual|all[- ]time|\bin\s+20\d{2}\b", re.IGNORECASE)
MAX_MONTHS_BACK = 3  # a monthly release describes the month just ended, a few months back at most


def _count_is_about_an_earlier_period(text: str, passengers: int) -> bool:
    """True when, in the sentence that holds the count, a prior-period phrase precedes it."""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        for m in COUNT_RE.finditer(sentence):
            if int(re.sub(r"[,  ]", "", m.group(1))) == passengers:
                return bool(PRIOR_PERIOD_RE.search(sentence[: m.start()]))
    return False


def _months_back(published_day_month_year: str, data_year_: int, month: int) -> int:
    parts = re.findall(r"\d+", published_day_month_year)
    return (int(parts[2]) * 12 + int(parts[1])) - (data_year_ * 12 + month)


def parse_article(html: str, item: ListingItem) -> Optional[BtsCandidateRecord]:
    """First exact monthly passenger figure in the article body.

    Paragraphs are judged one by one: the opening paragraph often talks about the
    year to date ("first ten months"), which would make a whole-text check reject
    the monthly figure in the next paragraph. Because the whole article is searched
    (not just its lead), a figure is only accepted when
      * its paragraph names exactly one month,
      * the count is not introduced as an earlier period's ("previous record ... last year"), and
      * the month it resolves to ended 1-3 months before publication.
    Without these, the 24 Aug 2026 milestone release ("previous annual record ... 2,438,215
    ... surpassed in early August 2026") was stored as August 2025 and overwrote the real
    355,658."""
    soup = BeautifulSoup(html, "html.parser")
    body = soup.select_one(".news-article") or soup
    for p in body.find_all("p"):
        text = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
        figure = extract_monthly_figure(text)
        if figure is None or figure.approximate or figure.month is None:
            continue
        if _count_is_about_an_earlier_period(text, figure.passengers):
            continue
        if not 1 <= _months_back(item.published_date, data_year(figure.month, item.published_date),
                                 figure.month) <= MAX_MONTHS_BACK:
            continue
        return BtsCandidateRecord(
            airport_code="BTS",
            published_date=item.published_date,
            title=item.title[:80],
            passengers_mentioned=figure.passengers,
            yoy_pct_mentioned=figure.yoy_pct,
            article_url=item.article_url,
            context_sentence=text[:300],
            inferred_month=figure.month,
            data_year=data_year(figure.month, item.published_date),
        )
    return None


def scrape_news_candidates(year: int = 2026, max_pages: int = 4) -> list[BtsCandidateRecord]:
    session = make_session()
    candidates: list[BtsCandidateRecord] = []
    seen: set[tuple[str, int]] = set()  # the site repeats the last page when paging past the end

    for page in range(1, max_pages + 1):
        url = f"{BASE}?page={page}&year={year}"
        html = fetch(url, session)
        page_records = parse_news_page(html, url)

        for item in items_needing_full_article(listing_items(html, url)):
            time.sleep(1)
            record = parse_article(fetch(item.article_url, session), item)
            if record is not None:
                page_records.append(record)

        new = [r for r in page_records if (r.published_date, r.passengers_mentioned) not in seen]
        for r in new:
            seen.add((r.published_date, r.passengers_mentioned))
        candidates.extend(new)
        time.sleep(1)  # be polite to a small airport website
    return candidates


def parse_cumulative_page(html: str, url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)
    blocks = re.split(r"(?=\d{2}\.\s*\d{2}\.\s*\d{4}\s*[–-])", text)
    out = []
    for block in blocks:
        date_match = re.match(r"(\d{2}\.\s*\d{2}\.\s*\d{4})", block)
        if not date_match:
            continue
        lead = block[date_match.end():]
        figure = extract_cumulative_figure(lead)
        if figure is None:
            continue
        published = date_match.group(1)
        out.append({"airport_code": "BTS", "published_date": published, "through_month": figure.through_month,
                    "data_year": data_year(figure.through_month, published), "passengers": figure.passengers,
                    "yoy_pct": figure.yoy_pct, "article_url": url,
                    "context_sentence": re.sub(r"\s+", " ", lead[:300]).strip()})
    return out


def scrape_cumulative_figures(year: int = 2026, max_pages: int = 2) -> list[dict]:
    """Year-to-date totals from the press releases (newest pages only: a total is useful right after it appears)."""
    session = make_session()
    found: list[dict] = []
    for page in range(1, max_pages + 1):
        url = f"{BASE}?page={page}&year={year}"
        found.extend(parse_cumulative_page(fetch(url, session), url))
        time.sleep(1)
    return found


def scrape_annual_stats() -> list[BtsAnnualRecord]:
    html = fetch(STATS_URL)
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    if table is None:
        return []

    records: list[BtsAnnualRecord] = []
    rows = table.find_all("tr")
    for row in rows[1:]:  # skip header
        cells = [c.get_text(strip=True).replace("\xa0", " ") for c in row.find_all(["td", "th"])]
        cells = [c for c in cells if c]
        if len(cells) < 5:
            continue
        try:
            year = int(re.sub(r"\D", "", cells[0]))
            scheduled = int(cells[1].replace(" ", "").replace(",", ""))
            nonscheduled = int(cells[2].replace(" ", "").replace(",", ""))
            other = int(cells[3].replace(" ", "").replace(",", ""))
            total = int(cells[4].replace(" ", "").replace(",", ""))
        except ValueError:
            continue

        records.append(
            BtsAnnualRecord(
                airport_code="BTS",
                year=year,
                scheduled=scheduled,
                nonscheduled=nonscheduled,
                other=other,
                total=total,
            )
        )

    return records


if __name__ == "__main__":
    annual = scrape_annual_stats()
    print(f"Annual records: {len(annual)}")
    for a in annual:
        print(asdict(a))

    print("\nMonthly candidates:")
    candidates = scrape_news_candidates(year=2026)
    auto = [c for c in candidates if c.inferred_month is not None]
    manual = [c for c in candidates if c.inferred_month is None]
    print(f"  {len(auto)} auto-resolved, {len(manual)} need manual review")
    for c in candidates:
        print(asdict(c))

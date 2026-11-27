"""Regression tests for the BTS press-release parser.

The sentences are shortened versions of real bts.aero releases (2024-2026); the
figures are the real ones. Each case documents a bug the old parser had.
"""
import pytest

from scraper.bts_scraper import data_year, extract_monthly_figure, infer_month


def test_monthly_figure_with_growth_in_same_sentence():
    f = extract_monthly_figure(
        "– M. R. Štefánik Airport Bratislava began 2026 with a historic triple-digit increase in "
        "passenger numbers. In January, the airport handled a total of 195,110 passengers, "
        "representing a 127% increase compared to January 2025, when 86,000 passengers were handled."
    )
    assert (f.passengers, f.yoy_pct, f.month, f.approximate) == (195_110, 127.0, 1, False)


def test_growth_in_following_sentence():
    f = extract_monthly_figure(
        "– Bratislava Airport recorded the busiest month in its history in August, handling a total "
        "of 625,742 arriving and departing passengers. This represents a 76% increase compared to last year."
    )
    assert (f.passengers, f.yoy_pct, f.month) == (625_742, 76.0, 8)


def test_growth_is_optional():
    f = extract_monthly_figure(
        "– M. R. Štefánik Airport handled a total of 147,441 passengers on arrivals and departures "
        "in the month of April. At the same time, air cargo transport grew."
    )
    assert (f.passengers, f.yoy_pct, f.month) == (147_441, None, 4)


def test_ordinal_month_name():
    f = extract_monthly_figure(
        "– In the seventh month of the year, M. R. Štefánik Airport processed a total of 327,686 "
        "passengers on departures and arrivals. That is a 7% increase compared to last year."
    )
    assert (f.passengers, f.month) == (327_686, 7)


def test_percentage_before_the_count():
    f = extract_monthly_figure(
        "– M. R. Štefánik Airport recorded a remarkable 69% year-on-year increase in passenger "
        "numbers in November. A total of 163,949 passengers were handled."
    )
    assert (f.passengers, f.yoy_pct, f.month) == (163_949, 69.0, 11)


def test_decrease_is_negative():
    f = extract_monthly_figure(
        "– In March the airport handled 120,345 passengers, a 5% decrease compared to last year."
    )
    assert f.yoy_pct == -5.0


def test_quarter_total_is_not_a_month():
    # The old parser stored this Q1-2025 total as a monthly row (the 273,807 spike).
    assert extract_monthly_figure(
        "– BTS handled a total of 273,807 passengers on arrivals and departures from January to "
        "the end of March. In the first quarter, the airport recorded a 14% increase."
    ) is None


def test_annual_total_is_not_a_month():
    # ... and this 2024 annual total (1,948,008) was the other phantom row.
    assert extract_monthly_figure(
        "– M. R. Štefánik Airport processed a total of 1,948,008 passengers on arrivals and "
        "departures in 2024, a 7% increase compared to the previous year."
    ) is None


def test_year_to_date_milestone_is_not_a_month():
    assert extract_monthly_figure(
        "– Since the beginning of the year, M. R. Štefánik Airport has handled over 1,000,000 "
        "passengers on arrivals and departures."
    ) is None


@pytest.mark.parametrize("lead", [
    "– M. R. Štefánik Airport handled more than 360,000 passengers in the fourth month of the year.",
    "– Bratislava airport processed a record 246,000 travellers in June, an increase of 14 percent.",
])
def test_rounded_counts_are_flagged_approximate(lead):
    assert extract_monthly_figure(lead).approximate is True


def test_ambiguous_months_stay_unresolved():
    f = extract_monthly_figure(
        "– In May, June, July, and now also in August, the airport recorded the highest monthly "
        "passenger numbers in its history. During August, 355,658 passengers were handled."
    )
    assert f.month is None


def test_next_headline_after_more_link_does_not_leak_in():
    # The listing appends the NEXT article's title after "More..."; its word
    # "millionth" used to veto this valid June-2026 figure.
    f = extract_monthly_figure(
        "– The airport reached a major milestone in June, handling more than half a million "
        "passengers in a single month. During the month, the airport welcomed 510,152 passengers, "
        "an 81% increase compared with June 2025, when it handled approximately 281,000 passengers. "
        "More... Airport welcomes its millionth passenger three months earlier than last year"
    )
    assert (f.passengers, f.yoy_pct, f.month) == (510_152, 81.0, 6)


def test_may_the_verb_is_not_the_month():
    assert infer_month("The airport may handle 200,345 passengers") is None
    assert infer_month("In May the airport handled it") == 5


@pytest.mark.parametrize("month,published,expected", [
    (1, "20. 02. 2026", 2026),    # January figure published in February
    (11, "12. 12. 2025", 2025),
    (12, "14. 01. 2025", 2024),   # December figure published the next January
    (6, "10. 07. 2026", 2026),
])
def test_data_year_comes_from_the_publication_date(month, published, expected):
    assert data_year(month, published) == expected


# ---- year-to-date totals -> a missing month (BTS 2026-10-12 published only "first nine months")
from scraper.bts_scraper import extract_cumulative_figure, parse_cumulative_page
from scraper.db import derive_month_from_total

JAN_AUG_2026 = {1: 195_110, 2: 212_945, 3: 270_986, 4: 360_798, 5: 398_639, 6: 510_152, 7: 619_902, 8: 625_742}


def test_cumulative_lead_is_read():
    f = extract_cumulative_figure("– Bratislava M. R. Štefánik Airport handled a record 3,693,231 passengers in the "
                                  "first nine months of 2026, representing a 99% increase compared with last year.")
    assert (f.through_month, f.passengers, f.yoy_pct) == (9, 3_693_231, 99.0)


def test_monthly_lead_is_not_a_cumulative_total():
    assert extract_cumulative_figure("– Bratislava Airport recorded the busiest month in its history in August, "
                                     "handling a total of 625,742 passengers.") is None


def test_rounded_or_annual_totals_are_ignored():
    assert extract_cumulative_figure("– The airport handled more than 3,000,000 passengers in the first nine months.") is None
    assert extract_cumulative_figure("– The airport handled 2,438,215 passengers in 2025.") is None


def test_missing_month_is_total_minus_earlier_months():
    assert derive_month_from_total(9, 3_693_231, JAN_AUG_2026) == 498_957


def test_no_derivation_when_an_earlier_month_is_missing():
    known = {m: p for m, p in JAN_AUG_2026.items() if m != 4}
    assert derive_month_from_total(9, 3_693_231, known) is None


def test_implausible_result_is_rejected():
    assert derive_month_from_total(9, 3_000_000, JAN_AUG_2026) is None            # negative
    assert derive_month_from_total(9, 3_194_274 + 5_000_000, JAN_AUG_2026) is None  # absurdly large


def test_page_parser_finds_the_total_with_data_year():
    html = ("<p>12. 10. 2026 – Bratislava M. R. Štefánik Airport handled a record 3,693,231 passengers in the first "
            "nine months of 2026, representing a 99% increase. More...</p>"
            "<p>16. 09. 2026 – Bratislava Airport recorded the busiest month in its history in August, handling "
            "625,742 passengers.</p>")
    out = parse_cumulative_page(html, "https://example/")
    assert [(o["data_year"], o["through_month"], o["passengers"]) for o in out] == [(2026, 9, 3_693_231)]


# --- releases whose monthly figure is below the first paragraph (11 Nov 2026) -------------------
from datetime import date

from scraper.bts_scraper import ListingItem, items_needing_full_article, listing_items, parse_article

LISTING_HTML = """
<ul>
<li class="news-list-item"><h2 class="news-list-title">
  <a href="/en/airport/press/latest-news/passenger-traffic-at-bratislava-airport-doubles-in-october-2026/"
     class="news-list-title-link">Passenger Traffic at Bratislava Airport Doubles in October 2026</a></h2>
  <div class="news-list-content"><div class="news-list-introduction"><p><span class="news-list-date">11. 11. 2026</span>
  – Ten months, ten historic records. Bratislava Airport has continued to break passenger traffic records every
  month since the beginning of 2026. Each of the first ten months of the year has recorded the highest passenger
  volume for that particular month in the airport’s 75-year history.
  <a href="/en/airport/press/latest-news/passenger-traffic-at-bratislava-airport-doubles-in-october-2026/">More...</a></p></div></div></li>
<li class="news-list-item"><h2 class="news-list-title">
  <a href="/en/airport/press/latest-news/bratislava-airport-handles-record-37-million/" class="news-list-title-link">Record 3.7 million</a></h2>
  <div class="news-list-content"><div class="news-list-introduction"><p><span class="news-list-date">12. 10. 2026</span>
  – Bratislava M. R. Štefánik Airport handled a record 3,693,231 passengers in the first nine months of 2026,
  representing a 99% increase. <a href="/x/">More...</a></p></div></div></li>
<li class="news-list-item"><h2 class="news-list-title">
  <a href="/en/airport/press/latest-news/ryanair-girona/" class="news-list-title-link">Ryanair announces Girona</a></h2>
  <div class="news-list-content"><div class="news-list-introduction"><p><span class="news-list-date">02. 11. 2026</span>
  – Ryanair continues to expand its summer 2027 network from Bratislava. <a href="/y/">More...</a></p></div></div></li>
<li class="news-list-item"><h2 class="news-list-title">
  <a href="/en/airport/press/latest-news/old-passenger-news/" class="news-list-title-link">Old passenger news</a></h2>
  <div class="news-list-content"><div class="news-list-introduction"><p><span class="news-list-date">11. 05. 2026</span>
  – Passenger traffic records keep falling. <a href="/z/">More...</a></p></div></div></li>
</ul>
"""

ARTICLE_HTML = """
<div class="news-article main-article">
<p>11. 11. 2026 – Ten months, ten historic records. Each of the first ten months of the year has recorded the
highest passenger volume for that particular month in the airport’s 75-year history.</p>
<p></p>
<p>October was no exception, with the airport welcoming a record 389,568 passengers, representing a remarkable
100% increase compared to October 2025.</p>
<p>“During October, we surpassed the historic milestone of four million passengers for the first time ever. In the
first ten months of 2026 alone, we handled 4,082,799 passengers – a year-on-year increase of 99%.”</p>
</div>
"""


def test_teaser_without_a_figure_is_selected_for_a_full_read():
    items = listing_items(LISTING_HTML)
    assert [i.published_date for i in items] == ["11. 11. 2026", "12. 10. 2026", "02. 11. 2026", "11. 05. 2026"]
    assert items[0].article_url.endswith("-doubles-in-october-2026/")
    assert items[0].article_url.startswith("https://www.bts.aero/")
    wanted = items_needing_full_article(items, today=date(2026, 11, 25))
    # not: the 12 Oct teaser (has a total), the Ryanair one (nothing about passengers), the May one (too old)
    assert [i.published_date for i in wanted] == ["11. 11. 2026"]


def test_article_paragraph_gives_the_monthly_figure_despite_a_ytd_opening():
    item = listing_items(LISTING_HTML)[0]
    rec = parse_article(ARTICLE_HTML, item)
    assert (rec.passengers_mentioned, rec.yoy_pct_mentioned, rec.inferred_month, rec.data_year) == (
        389_568, 100.0, 10, 2026)
    assert rec.article_url == item.article_url


def test_article_without_a_single_month_adds_nothing():
    item = listing_items(LISTING_HTML)[0]
    html = "<div class='news-article'><p>The airport handled 120,345 passengers in the first half of the year.</p></div>"
    assert parse_article(html, item) is None


# --- regression: the 24 Aug 2026 milestone release must not become "August 2025" ----------------
MILESTONE_ITEM = ListingItem(
    published_date="24. 08. 2026",
    title="Bratislava Airport surpasses the 3 million passenger milestone for the first time",
    teaser="", article_url="https://www.bts.aero/x/",
)
MILESTONE_HTML = """
<div class="news-article">
<p>The airport’s previous annual passenger record was set last year, when it handled a total of 2,438,215
passengers. This figure was already surpassed in early August 2026, and today the airport has reached the
three-million passenger milestone for the first time.</p>
</div>
"""


def test_previous_annual_record_is_not_a_monthly_figure():
    assert parse_article(MILESTONE_HTML, MILESTONE_ITEM) is None


def test_period_far_from_the_publication_date_is_rejected_even_without_prior_period_words():
    # same wording minus "previous ... last year": still 12 months back (Aug 2025 for an Aug 2026 release)
    html = ("<div class='news-article'><p>The airport handled a total of 2,438,215 passengers, surpassed "
            "in early August.</p></div>")
    assert parse_article(html, MILESTONE_ITEM) is None


def test_genuine_previous_month_still_accepted():
    item = ListingItem("16. 09. 2025", "Airport Records Historic Passenger Numbers", "", "https://x/")
    html = "<div class='news-article'><p>During August, airport staff handled a total of 355,658 passengers.</p></div>"
    rec = parse_article(html, item)
    assert (rec.passengers_mentioned, rec.inferred_month, rec.data_year) == (355_658, 8, 2025)

import pytest

from scraper.vie_scraper import parse_headline


def test_modern_headline():
    r = parse_headline(
        "June 2026 Traffic Results: 4,039,311 passengers handled by the Flughafen Wien Group (+0.2%) "
        "and 2,832,434 passengers at Vienna Airport (-5.9%)"
    )
    assert (r.year, r.month, r.passengers, r.yoy_change_pct) == (2026, 6, 2_832_434, -5.9)
    assert (r.group_passengers, r.group_yoy_pct) == (4_039_311, 0.2)


def test_percentage_placed_before_the_group_name():
    r = parse_headline(
        "May 2026 Traffic Results: 3,912,644 passengers (+0.7%) handled by the Flughafen Wien Group "
        "and 2,743,817 passengers at Vienna Airport (-5.4%)"
    )
    assert (r.month, r.passengers, r.group_yoy_pct, r.yoy_change_pct) == (5, 2_743_817, 0.7, -5.4)


def test_singular_result_and_missing_the():
    # Skipped by the old regex ("Traffic result", "by Flughafen Wien Group").
    r = parse_headline(
        "June 2024 - Traffic result: 3,970,365 passengers (+8.4%) handled by Flughafen Wien Group and "
        "3,020,849 passengers at Vienna Airport (+6.5%) - 28th of June 2024 strongest travel day"
    )
    assert (r.year, r.month, r.passengers, r.yoy_change_pct) == (2024, 6, 3_020_849, 6.5)


def test_no_traffic_results_wording():
    r = parse_headline(
        "November 2024 – 2,936,271 passengers (+10.0%) handled by the Flughafen Wien Group and "
        "2,264,936 passengers at Vienna Airport (+7.4%)"
    )
    assert (r.month, r.passengers) == (11, 2_264_936)


def test_older_headline_without_percentages():
    r = parse_headline(
        "November 2023 Traffic Results: 2,669,896 passengers handled by the Flughafen Wien Group and "
        "2,109,407 by Vienna Airport – Ongoing strong passenger growth"
    )
    assert (r.year, r.month, r.passengers, r.yoy_change_pct, r.group_yoy_pct) == (2023, 11, 2_109_407, None, None)


@pytest.mark.parametrize("headline", [
    "September 2021 traffic results show slight upward trend: 2.0 million passengers handled by the "
    "Flughafen Wien Group and 1.6 million at Vienna Airport",
    "Flughafen Wien AG in the first half of 2026: Earnings improvement of 7.0% thanks to growth",
    "Vienna Airport sets new passenger records in 2025 with 43.4 million (Flughafen Wien Group)",
])
def test_non_monthly_or_rounded_headlines_are_skipped(headline):
    assert parse_headline(headline) is None


# ---- months that exist only inside a results release (October 2026 was published in the 19 Nov results)
from datetime import date
from scraper.vie_scraper import parse_results_release, results_release_links

RELEASE_TEXT = (
    "Traffic development in October 2026: Growth in Malta and Kosice, decline in Vienna Flughafen Wien Group: "
    "3.9 million passengers in October 2026 In the month of October 2026, the Flughafen Wien Group (Vienna Airport, "
    "Malta Airport and Kosice Airport) handled a total of 3,957,927 passengers (-3.3% vs. October 2025). "
    "Vienna Airport: 2.8 million passengers in October 2026 Passenger volume at Vienna Airport in the month of "
    "October 2026 equalled 2,827,597 travellers, a drop of 7.7% from the previous year. Traffic results in detail"
)


def test_month_is_read_from_a_results_release():
    r = parse_results_release(RELEASE_TEXT, "https://example/x")
    assert (r.year, r.month, r.passengers, r.yoy_change_pct) == (2026, 10, 2_827_597, -7.7)
    assert (r.group_passengers, r.group_yoy_pct) == (3_957_927, -3.3)


def test_growth_word_gives_a_positive_change():
    r = parse_results_release("Passenger volume at Vienna Airport in the month of March 2027 equalled 2,300,000 "
                              "travellers, an increase of 4.2% from the previous year.".replace("an increase", "a growth"), "u")
    assert (r.month, r.yoy_change_pct) == (3, 4.2)


def test_text_without_the_sentence_gives_nothing():
    assert parse_results_release("Earnings improvement of 2.9% in Q1-3/2026", "u") is None


LIST_HTML = """
<div class="item">19/11/2026 | IR-Traffic results Flughafen Wien AG in Q1-3/2026: Earnings improvement of 2.9%
 <a href="/en/company/investor_relations/news/traffic_results_1?news_beitrag_id=111">more details</a></div>
<div class="item">13/10/2026 | IR-Traffic results September 2026 Traffic Results: 4,138,465 passengers handled by the
 Flughafen Wien Group (-2.0%) and 2,910,597 passengers at Vienna Airport (-7.5%)
 <a href="/en/company/investor_relations/news/traffic_results_1?news_beitrag_id=222">more details</a></div>
<div class="item">12/05/2025 | IR-Traffic results Flughafen Wien AG in Q1/2025: Earnings improvement
 <a href="/en/company/investor_relations/news/traffic_results_1?news_beitrag_id=333">more details</a></div>
"""


def test_only_recent_non_monthly_items_are_followed():
    links = results_release_links(LIST_HTML, today=date(2026, 11, 27))
    assert links == ["https://viennaairport.com/en/company/investor_relations/news/traffic_results_1?news_beitrag_id=111"]

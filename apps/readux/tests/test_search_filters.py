"""Test the applied-filter chips on the search results page."""
from urllib.parse import parse_qs, urlsplit

from django.http import QueryDict
from django.test import SimpleTestCase

from ..search_filters import build_active_filters

BASE = "/search/"
FACETS = {"collection": "Collection", "author": "Author", "language": "Language"}


def build(query):
    return build_active_filters(QueryDict(query), FACETS, BASE)


def query_of(url):
    return parse_qs(urlsplit(url).query)


class TestBuildActiveFilters(SimpleTestCase):
    def test_no_filters(self):
        filters, clear_url = build("q=&sort=title")
        self.assertEqual(filters, [])
        self.assertEqual(query_of(clear_url), {"sort": ["title"]})

    def test_search_terms_are_listed_first_and_removable(self):
        filters, _ = build("language=Latin&q=sacred+harp&sort=_score&scope=text")
        self.assertEqual(filters[0]["label"], "sacred harp")
        self.assertEqual(
            query_of(filters[0]["remove_url"]),
            {"language": ["Latin"], "scope": ["text"]},
        )

    def test_one_chip_per_facet_value(self):
        filters, _ = build("language=Latin&language=English&author=Smith")
        self.assertEqual(
            [(f["group"], f["label"]) for f in filters],
            [("Author", "Smith"), ("Language", "Latin"), ("Language", "English")],
        )

    def test_removing_one_value_keeps_the_others(self):
        filters, _ = build("q=hymn&language=Latin&language=English&author=Smith")
        latin = next(f for f in filters if f["label"] == "Latin")
        self.assertEqual(
            query_of(latin["remove_url"]),
            {"q": ["hymn"], "language": ["English"], "author": ["Smith"]},
        )

    def test_removing_last_value_drops_the_parameter(self):
        filters, _ = build("language=Latin")
        self.assertEqual(filters[0]["remove_url"], BASE)

    def test_removing_a_filter_resets_the_page(self):
        filters, clear_url = build("language=Latin&page=3")
        self.assertNotIn("page", filters[0]["remove_url"])
        self.assertNotIn("page", clear_url)

    def test_values_are_url_encoded(self):
        filters, _ = build("author=Smith%2C+John&language=Latin")
        author = next(f for f in filters if f["group"] == "Author")
        self.assertEqual(author["label"], "Smith, John")
        self.assertEqual(query_of(author["remove_url"]), {"language": ["Latin"]})

    def test_date_filters_show_only_the_year(self):
        filters, _ = build("start_date=0800-01-01&end_date=1900-12-31")
        self.assertEqual(
            [(f["group"], f["label"]) for f in filters],
            [("Published from", "800"), ("Published to", "1900")],
        )
        self.assertEqual(
            query_of(filters[0]["remove_url"]), {"end_date": ["1900-12-31"]}
        )

    def test_hide_undated_chip(self):
        filters, _ = build("hide_undated=on&q=hymn")
        self.assertEqual(filters[1]["label"], "Undated volumes hidden")
        self.assertEqual(filters[1]["remove_url"], f"{BASE}?q=hymn")

    def test_clear_all_drops_search_terms_and_keeps_display(self):
        _, clear_url = build(
            "q=hymn&scope=text&sort=_score&display=grid&per_page=20"
            "&language=Latin&start_date=1800-01-01&hide_undated=on&page=2"
        )
        self.assertEqual(
            query_of(clear_url),
            {
                "scope": ["text"],
                "display": ["grid"],
                "per_page": ["20"],
            },
        )

    def test_custom_metadata_facet(self):
        filters, _ = build_active_filters(
            QueryDict("hymnal_type=Shape+note"), {"hymnal_type": "Hymnal Type"}, BASE
        )
        self.assertEqual(filters[0]["group"], "Hymnal Type")
        self.assertEqual(filters[0]["label"], "Shape note")

    def test_sections_group_chips_for_the_filters_modal(self):
        filters, _ = build("language=Latin&start_date=1800-01-01&hide_undated=on")
        self.assertEqual(
            [f["section"] for f in filters],
            ["Language", "Date published", "Date published"],
        )

    def test_chips_carry_the_parameter_and_value_they_remove(self):
        filters, _ = build("language=Latin&start_date=1800-01-01&hide_undated=on")
        self.assertEqual(
            [(f["param"], f["value"]) for f in filters],
            [
                ("language", "Latin"),
                ("start_date", "1800-01-01"),
                ("hide_undated", "on"),
            ],
        )

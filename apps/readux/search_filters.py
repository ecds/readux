"""Applied search filters, so that each one can be removed individually.

Kept free of Elasticsearch and Django view code so it can be unit tested on its
own. The search view passes in the request's query string and gets back one
removable entry per applied filter value, plus a "clear all" link. The search terms are listed as a filter too.
"""
from django.http import QueryDict

# Heading under which the date-related filters are grouped in the filters modal
DATE_SECTION = "Date published"
# Filters that are not multi-value facets: query param -> label shown on the chip
DATE_FILTERS = (("start_date", "Published from"), ("end_date", "Published to"))
HIDE_UNDATED = "hide_undated"
# The results page number is dropped from every link: removing a filter changes
# the result set, so the old page may no longer exist.
PAGE_PARAM = "page"
# The keyword search, listed first so it can be removed like any other filter
SEARCH_PARAM = "q"
SEARCH_SECTION = "Search terms"


def _url(base_url, params):
    query = params.urlencode()
    return f"{base_url}?{query}" if query else base_url


def _year(value):
    """Show only the year of a YYYY-MM-DD date, without zero padding."""
    try:
        return str(int(value.split("-")[0]))
    except (ValueError, IndexError):
        return value


def _without(params, name, value=None):
    """Copy of params minus one value of `name`, or all of it if value is None."""
    remaining = params.copy()
    remaining.pop(PAGE_PARAM, None)
    if value is None:
        remaining.pop(name, None)
        return remaining
    values = [v for v in remaining.getlist(name) if v != value]
    if values:
        remaining.setlist(name, values)
    else:
        remaining.pop(name, None)
    return remaining


def _without_search(params):
    """Copy of params minus the search terms, and relevance sort, which needs them."""
    remaining = _without(params, SEARCH_PARAM)
    if remaining.get("sort") == "_score":
        remaining.pop("sort")
    return remaining


def build_active_filters(params, facet_labels, base_url):
    """Describe the filters applied in `params`.

    :param params: the request's GET QueryDict
    :param facet_labels: ordered mapping of multi-value facet param name to the
        label to show for it, e.g. {"language": "Language"}
    :param base_url: path of the search page
    :return: (filters, clear_url) where filters is a list of dicts with
        "section" (heading to group by), "param" and
        "value" (the query parameter and value it removes), "group"
        (prefix for the chip text, may be empty), "label" and "remove_url"; clear_url drops every filter and the
        search terms but keeps the scope, sort, view mode and page size
    """
    if not isinstance(params, QueryDict):
        params = QueryDict(mutable=True)
    filters = []

    search_terms = params.get(SEARCH_PARAM, "")
    if search_terms.strip():
        filters.append(
            {
                "section": SEARCH_SECTION,
                "param": SEARCH_PARAM,
                "value": search_terms,
                "group": "Search",
                "label": search_terms,
                "remove_url": _url(base_url, _without_search(params)),
            }
        )

    for name, group in facet_labels.items():
        for value in params.getlist(name):
            if value:
                filters.append(
                    {
                        "section": group,
                        "param": name,
                        "value": value,
                        "group": group,
                        "label": value,
                        "remove_url": _url(base_url, _without(params, name, value)),
                    }
                )

    for name, group in DATE_FILTERS:
        value = params.get(name)
        if value:
            filters.append(
                {
                    "section": DATE_SECTION,
                    "param": name,
                    "value": value,
                    "group": group,
                    "label": _year(value),
                    "remove_url": _url(base_url, _without(params, name)),
                }
            )

    if params.get(HIDE_UNDATED):
        filters.append(
            {
                "section": DATE_SECTION,
                "param": HIDE_UNDATED,
                "value": params.get(HIDE_UNDATED),
                "group": "",
                "label": "Undated volumes hidden",
                "remove_url": _url(base_url, _without(params, HIDE_UNDATED)),
            }
        )

    clear = _without_search(params)
    for name in [*facet_labels, *(n for n, _ in DATE_FILTERS), HIDE_UNDATED, PAGE_PARAM]:
        clear.pop(name, None)
    return filters, _url(base_url, clear)

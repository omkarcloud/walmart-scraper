"""Offline tests for walmart/api.py: the endpoint functions on the fixtures,
with the transport and the cache replaced by stand-ins.

    python -m pytest walmart/test_api.py -q
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from schema_fields import load_query  # noqa: E402
from walmart import api, fetch, parsers, schemas  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def page(name, status=200):
    with gzip.open(os.path.join(FIXTURES, name + ".html.gz"), "rt", encoding="utf-8") as f:
        return fetch.Page(status, parsers.next_data(f.read()), "https://www.walmart.com/")


def load(name):
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def params(schema, query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


@pytest.fixture
def calls(monkeypatch):
    """Every fetch_* of api.py recorded and answered from `answers`
    ({function name: a Page / payload, or a function of the call's args})."""
    made, answers, stored = [], {}, {}

    def stand_in(name):
        def call(*args, **kwargs):
            made.append((name, args, kwargs))
            answer = answers[name]
            return answer(*args, **kwargs) if callable(answer) else answer
        return call
    for name in ("fetch_search", "fetch_category", "fetch_deals", "fetch_seller_products", "fetch_product", "fetch_reviews",
                 "fetch_offers", "fetch_suggestions", "fetch_seller", "fetch_store", "fetch_stores"):
        monkeypatch.setattr(api, name, stand_in(name))

    def cached_call(namespace, data, fn, ttl, **kw):
        key = (namespace, json.dumps(data, sort_keys=True, default=str))
        if key not in stored:
            stored[key] = fn(**data)
        return stored[key]
    monkeypatch.setattr(api, "cached_call", cached_call)
    return made, answers


# ---- products/search -----------------------------------------------------------------

def test_search(calls):
    made, answers = calls
    answers["fetch_search"] = page("search_coffee_maker")
    answer = api.products_search(**params(schemas.ProductsSearchSchema, {"query": "coffee maker"}))
    assert made == [("fetch_search", ("coffee maker",), {"page": 1, "sort": "best_match", "min_price": None, "max_price": None,
                                                         "facet": None, "cat_id": None})]
    assert answer["query"] == "coffee maker" and answer["sort"] == "best_match" and len(answer["products"]) == 51
    assert answer["location"] == {"store_id": "3081", "zip": "95829", "city": "Sacramento", "state": "CA"}
    # the site counts 5,750 results and prints 13 pages, but answers nothing past page 10
    assert answer["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 10, "total_count": 5750}
    assert answer["applied_filters"]["brand"] == [] and answer["applied_filters"]["is_in_stock_only"] is False
    assert answer["filters"] and answer["related_searches"] and answer["more_sections"][0]["title"] == "Top deals"


def test_search_filters_reach_the_site(calls):
    made, answers = calls
    answers["fetch_search"] = page("search_brand_and_color")
    answer = api.products_search(**params(schemas.ProductsSearchSchema, {
        "query": "coffee maker", "brand": "Keurig", "filter": "color:Red", "condition": "new", "rating": "4-5",
        "deal_type": "clearance", "retailer": "walmart", "in_stock": "true", "in_store": "true", "delivery": "tomorrow",
        "category": "4044", "sort": "price_low", "min_price": "10", "max_price": "500", "page": "1"}))
    sent = made[0][2]
    assert sent["facet"] == ("brand:Keurig||offer_condition_group_codes_filter_v0:1||customer_rating_range_facet_new_filter_v0:4 - 5 Stars"
                             "||special_offers:Clearance||retailer_type:Walmart||exclude_oos:Show available items only"
                             "||fulfillment_method_in_store:In-store||fulfillment_speed:Tomorrow||color:Red")
    assert sent["cat_id"] == "4044" and sent["sort"] == "price_low" and sent["min_price"] == 10 and sent["max_price"] == 500
    assert answer["applied_filters"] == {
        "min_price": 10, "max_price": 500, "brand": ["Keurig"], "condition": "new", "rating": "4-5", "deal_type": "clearance",
        "retailer": "walmart", "is_in_stock_only": True, "is_in_store_only": True, "delivery": "tomorrow", "filter": ["color:Red"]}
    assert answer["sort"] == "price_low" and answer["category"] == {"id": "4044", "name": None, "path": []}
    assert answer["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 1, "total_count": 12}


def test_search_delivery_reaches_the_site(calls):
    made, answers = calls
    answers["fetch_search"] = page("search_coffee_maker")
    for public, site in (("today", "Today"), ("tomorrow", "Tomorrow"), ("two_days", "2 days")):
        answer = api.products_search(**params(schemas.ProductsSearchSchema, {"query": "laptop", "delivery": public}))
        assert made[-1][2]["facet"] == f"fulfillment_speed:{site}" and answer["applied_filters"]["delivery"] == public


def test_search_by_upc_sends_the_gtin(calls):
    # the site's search finds a product by its 14-digit GTIN only; the answer names the query as asked
    made, answers = calls
    answers["fetch_search"] = page("search_coffee_maker")
    for upc in ("785123464488", "0785123464488"):
        answer = api.products_search(**params(schemas.ProductsSearchSchema, {"query": upc}))
        assert made[-1][1] == ("00785123464488",) and answer["query"] == upc
    for words in ("785123464487", "12345", "airpods 4"):            # a wrong check digit, a short number, words
        api.products_search(**params(schemas.ProductsSearchSchema, {"query": words}))
        assert made[-1][1] == (words,)


def test_search_unknown_filter_is_a_bad_request(calls):
    made, answers = calls
    answers["fetch_search"] = page("search_coffee_maker")         # the site ignores a filter it does not have
    with pytest.raises(fetch.WalmartBadRequest, match="'zzz' is not a filter of this result"):
        api.products_search(**params(schemas.ProductsSearchSchema, {"query": "coffee maker", "filter": "zzz:1"}))


def test_search_no_result_and_past_end(calls):
    made, answers = calls
    answers["fetch_search"] = page("search_no_result")
    answer = api.products_search(**params(schemas.ProductsSearchSchema, {"query": "zxqvjkwpflmn"}))
    assert answer["products"] == [] and answer["filters"] == [] and answer["more_sections"] == [] and answer["related_searches"] == []
    assert answer["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 0, "total_count": 0}
    answers["fetch_search"] = page("search_past_end")
    answer = api.products_search(**params(schemas.ProductsSearchSchema, {"query": "laptop", "page": "11"}))
    assert answer["products"] == [] and answer["filters"] == [] and answer["pagination"]["page"] == 11
    # a filter cannot be judged on a page without rows
    answers["fetch_search"] = page("search_no_result")
    assert api.products_search(**params(schemas.ProductsSearchSchema, {"query": "zxqvjkwpflmn", "filter": "zzz:1"}))["products"] == []


def test_search_seller_filter_takes_the_code_of_a_seller_id(calls):
    made, answers = calls
    answers["fetch_seller"] = page("seller_101077439")
    answers["fetch_search"] = page("search_seller_rows_without_price")
    api.products_search(**params(schemas.ProductsSearchSchema, {"query": "coffee maker", "seller": "101077439"}))
    assert made[0] == ("fetch_seller", ("101077439",), {"reviews_page": 1, "reviews_sort": None})
    assert made[1][2]["facet"] == "seller_id:4381F1BC0E1F4498BBEB00976D74E639"
    # the code itself needs no lookup, and the id's code is looked up once
    api.products_search(**params(schemas.ProductsSearchSchema, {"query": "tv", "seller": "4381F1BC0E1F4498BBEB00976D74E639"}))
    api.products_search(**params(schemas.ProductsSearchSchema, {"query": "mug", "seller": "101077439"}))
    assert [name for name, _, _ in made] == ["fetch_seller", "fetch_search", "fetch_search", "fetch_search"]
    answers["fetch_seller"] = page("seller_not_found", 404)
    with pytest.raises(fetch.WalmartNotFound, match="seller 999999999 not found"):
        api.products_search(**params(schemas.ProductsSearchSchema, {"query": "tv", "seller": "999999999"}))


# ---- categories ----------------------------------------------------------------------

def test_category_products_and_list_share_the_first_page(calls):
    made, answers = calls
    answers["fetch_category"] = page("category_computers")
    listing = api.categories_products(**params(schemas.CategoriesProductsSchema, {"category": "3944_1089430"}))
    tree = api.categories_list(**params(schemas.CategoriesListSchema, {"category": "3944_1089430"}))
    assert len(made) == 1 and made[0] == ("fetch_category", ("3944_1089430",), {})
    assert listing["category"]["name"] == "Computers, Laptops and Tablets" and len(listing["products"]) == 44
    assert listing["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 11, "total_count": 900004}
    assert tree["category"]["id"] == "3944_1089430" and tree["products_count"] == 900004 and tree["count"] == 20
    assert tree["categories"][1] == {"id": "3944_1089430_3951", "name": "Laptops", "level": 3, "parent_id": "3944_1089430",
                                     "link": "https://www.walmart.com/browse/electronics/laptops/3944_1089430_3951"}
    deep = next(c for c in tree["categories"] if c["level"] == 4)
    assert deep["parent_id"] == deep["id"].rsplit("_", 1)[0]


def test_category_products_filtered_page_is_its_own_fetch(calls):
    made, answers = calls
    answers["fetch_category"] = page("category_computers")
    api.categories_products(**params(schemas.CategoriesProductsSchema, {"category": "3944_1089430", "brand": "HP", "page": "2"}))
    assert made[0][2] == {"page": 2, "sort": "best_match", "min_price": None, "max_price": None, "facet": "brand:HP"}


def test_category_not_found_and_past_end(calls):
    made, answers = calls
    answers["fetch_category"] = page("category_not_found")
    with pytest.raises(fetch.WalmartNotFound, match="category 9999999_8888888 not found"):
        api.categories_products(**params(schemas.CategoriesProductsSchema, {"category": "9999999_8888888"}))
    with pytest.raises(fetch.WalmartNotFound):
        api.categories_list(**params(schemas.CategoriesListSchema, {"category": "9999999_8888888"}))
    answers["fetch_category"] = page("category_past_end")
    answer = api.categories_products(**params(schemas.CategoriesProductsSchema, {"category": "3944_1089430", "page": "12"}))
    assert answer["products"] == [] and answer["category"]["id"] == "3944_1089430" and answer["pagination"]["page"] == 12


def test_landing_department(calls):
    # Toys, Cell Phones, Auto & Tires: walmart.com shows them as landing pages, without a product list
    made, answers = calls
    answers["fetch_category"] = page("category_landing_toys_4171")
    answers["fetch_deals"] = page("deals")
    for query in ({"category": "4171"}, {"category": "4171", "brand": "LEGO"}):
        with pytest.raises(fetch.WalmartBadRequest, match="category 4171 is a landing page .*/categories/list[?]category=4171"):
            api.categories_products(**params(schemas.CategoriesProductsSchema, query))
    tree = api.categories_list(**params(schemas.CategoriesListSchema, {"category": "4171"}))
    assert tree["category"] == {"id": "4171", "name": "Toys", "path": []} and tree["products_count"] is None
    assert tree["count"] == 164 and tree["categories"][0] == {
        "id": "4171_4172", "name": "Action Figures & Playsets", "link": "https://www.walmart.com/browse/4171_4172", "level": 2,
        "parent_id": "4171"}
    assert [m[0] for m in made] == ["fetch_category", "fetch_category", "fetch_deals"]    # the plain page is read once


def test_category_off_site(calls):
    made, answers = calls
    answers["fetch_category"] = fetch.Page(200, None, "https://photos3.walmart.com/")     # 5426, Photo Center
    for query in ({"category": "5426"}, {"category": "5426", "page": "2"}):
        with pytest.raises(fetch.WalmartBadRequest, match="category 5426 leads off walmart.com, to photos3.walmart.com"):
            api.categories_products(**params(schemas.CategoriesProductsSchema, query))


def test_departments_come_from_the_deals_page(calls):
    made, answers = calls
    answers["fetch_deals"] = page("deals")
    tree = api.categories_list(**params(schemas.CategoriesListSchema, {}))
    assert tree["category"] is None and tree["count"] == 37
    assert {"id": "3944", "name": "Electronics", "link": "https://www.walmart.com/browse/electronics/3944", "level": 1,
            "parent_id": None} in tree["categories"]


# ---- deals ---------------------------------------------------------------------------

def test_deals(calls):
    made, answers = calls
    answers["fetch_deals"] = page("deals")
    answer = api.deals_list(**params(schemas.DealsListSchema, {"category": "3944", "deal_type": "rollback", "brand": "LEGO"}))
    assert made[0] == ("fetch_deals", (), {"page": 1, "sort": "best_match", "min_price": None, "max_price": None,
                                           "facet": "brand:LEGO||special_offers:Rollback", "cat_id": "3944"})
    assert answer["title"] == "Deals" and len(answer["products"]) == 50
    assert answer["pagination"] == {"page": 1, "items_per_page": 60, "total_pages": 17, "total_count": 1924}
    assert answer["applied_filters"] == {
        "min_price": None, "max_price": None, "brand": ["LEGO"], "condition": None, "rating": None, "deal_type": "rollback",
        "retailer": None, "is_in_stock_only": False, "delivery": None, "filter": []}
    # the deals page lists an in-store toggle, which leads to another page: not a filter of this list
    assert answer["filters"] and all(row["param"] != "in_store" for row in answer["filters"])
    delivery = next(row for row in answer["filters"] if row["param"] == "delivery")
    assert [v["value"] for v in delivery["values"]] == ["today", "tomorrow", "two_days"]
    # past its last page the deals list answers rows again: the site's own last page decides
    answer = api.deals_list(**params(schemas.DealsListSchema, {"page": "25"}))
    assert answer["products"] == [] and answer["filters"] == [] and answer["pagination"]["total_pages"] == 17


def test_deals_filters_reach_the_site(calls):
    made, answers = calls
    answers["fetch_deals"] = page("deals")
    answer = api.deals_list(**params(schemas.DealsListSchema, {
        "rating": "4-5", "retailer": "walmart", "in_stock": "true", "delivery": "today", "condition": "restored"}))
    assert made[0][2]["facet"] == ("offer_condition_group_codes_filter_v0:2||customer_rating_range_facet_new_filter_v0:4 - 5 Stars"
                                   "||retailer_type:Walmart||exclude_oos:Show available items only||fulfillment_speed:Today")
    assert answer["applied_filters"]["delivery"] == "today" and answer["applied_filters"]["condition"] == "restored"
    assert answer["applied_filters"]["is_in_stock_only"] is True and "is_in_store_only" not in answer["applied_filters"]


# ---- products ------------------------------------------------------------------------

def test_details(calls):
    made, answers = calls
    answers["fetch_product"] = page("product_12516374178_variants")
    answer = api.products_details(product="12516374178")
    assert answer["id"] == "12516374178" and answer["price"] == 35 and made == [("fetch_product", ("12516374178",), {})]


@pytest.mark.parametrize("name, status", [("product_not_found_404", 404), ("product_not_found_410", 410),
                                          ("product_not_found_empty_shell", 404)])
def test_details_not_found(calls, name, status):
    made, answers = calls
    answers["fetch_product"] = page(name, status)
    with pytest.raises(fetch.WalmartNotFound, match="product 99999999999 not found"):
        api.products_details(product="99999999999")


def test_a_letter_id_is_looked_up_once(calls):
    made, answers = calls
    answers["fetch_product"] = lambda item: page("product_letter_id_shell") if item == "2ZRAMD27J84J" else page("product_12516374178_variants")
    answers["fetch_offers"] = load("offers_12516374178")
    assert api.products_details(product="2ZRAMD27J84J")["id"] == "12516374178"
    assert api.products_offers(product="2ZRAMD27J84J")["product"]["id"] == "12516374178"
    assert [(name, args) for name, args, _ in made] == [("fetch_product", ("2ZRAMD27J84J",)), ("fetch_product", ("12516374178",)),
                                                        ("fetch_offers", ("12516374178",))]
    answers["fetch_product"] = page("product_not_found_empty_shell", 404)
    with pytest.raises(fetch.WalmartNotFound, match="product ZZZZZZZZZZZ1 not found"):
        api.products_details(product="ZZZZZZZZZZZ1")


def test_offers(calls):
    made, answers = calls
    answers["fetch_offers"] = load("offers_12516374178")
    answer = api.products_offers(product="12516374178")
    assert answer["product"] == {"id": "12516374178", "link": "https://www.walmart.com/ip/12516374178"}
    assert answer["offers_count"] == 9 and answer["lowest_price"] == 35 and answer["currency"] == "USD"
    answers["fetch_offers"] = load("offers_not_found")
    with pytest.raises(fetch.WalmartNotFound, match="product 99999999999 not found"):
        api.products_offers(product="99999999999")


def test_reviews(calls):
    made, answers = calls
    answers["fetch_reviews"] = page("reviews_12516374178_page_2")
    answer = api.products_reviews(**params(schemas.ProductsReviewsSchema, {
        "product": "12516374178", "page": "2", "limit": "10", "sort": "newest", "rating": "1,2", "verified": "true", "aspect": "48"}))
    assert made[0] == ("fetch_reviews", ("12516374178",), {"page": 2, "limit": 10, "sort": "submission-desc", "ratings": [1, 2],
                                                          "verified": True, "aspect": "48"})
    assert answer["sort"] == "newest" and answer["applied_filters"] == {"rating": [1, 2], "is_verified_only": True, "aspect": "48"}
    assert len(answer["reviews"]) == 10 and answer["product"]["id"] == "12516374178"
    # 22,984 reviews match, the site pages through 10,000 of them
    assert answer["pagination"] == {"page": 2, "items_per_page": 10, "total_pages": 1000, "total_count": 22984}


def test_reviews_past_the_end_are_empty(calls):
    made, answers = calls
    # past its last page the site answers the FIRST page again: the same fixture stands in for that answer
    answers["fetch_reviews"] = page("reviews_12516374178_page_2")
    answer = api.products_reviews(**params(schemas.ProductsReviewsSchema, {"product": "12516374178", "page": "501", "limit": "20"}))
    assert answer["reviews"] == [] and answer["pagination"] == {"page": 501, "items_per_page": 20, "total_pages": 500, "total_count": 22984}
    answers["fetch_reviews"] = page("reviews_past_end")
    answer = api.products_reviews(**params(schemas.ProductsReviewsSchema, {"product": "12516374178", "page": "200", "limit": "10", "rating": "2"}))
    assert answer["reviews"] == [] and answer["pagination"]["total_count"] == 887 and answer["pagination"]["total_pages"] == 89
    answers["fetch_reviews"] = page("reviews_none")
    answer = api.products_reviews(**params(schemas.ProductsReviewsSchema, {"product": "21454107471"}))
    assert answer["reviews"] == [] and answer["pagination"] == {"page": 1, "items_per_page": 20, "total_pages": 0, "total_count": 0}
    answers["fetch_reviews"] = page("reviews_not_found")
    with pytest.raises(fetch.WalmartNotFound):
        api.products_reviews(**params(schemas.ProductsReviewsSchema, {"product": "99999999999"}))


def test_suggestions(calls):
    made, answers = calls
    answers["fetch_suggestions"] = load("suggestions_coff")
    answer = api.products_suggestions(query="coff", limit=3)
    assert made[0] == ("fetch_suggestions", ("coff", 3), {})
    assert answer["count"] == 3 and [s["query"] for s in answer["suggestions"]] == ["coffee", "coffee creamer", "coffee maker"]
    assert len(answer["shortcuts"]) == 11
    api.products_suggestions(query="coffe", limit=40)
    assert made[1] == ("fetch_suggestions", ("coffe", api.SUGGESTIONS_ASKED), {})       # more than the box's ten: ask for its most
    answers["fetch_suggestions"] = load("suggestions_no_result")
    assert api.products_suggestions(query="zxqv", limit=10) == {"query": "zxqv", "count": 0, "suggestions": [], "shortcuts": []}


# ---- sellers -------------------------------------------------------------------------

def test_seller_details_and_first_reviews_page_share_one_fetch(calls):
    made, answers = calls
    answers["fetch_seller"] = page("seller_101077439")
    details = api.sellers_details(seller="101077439")
    reviews = api.sellers_reviews(**params(schemas.SellersReviewsSchema, {"seller": "101077439"}))
    assert len(made) == 1 and made[0] == ("fetch_seller", ("101077439",), {"reviews_page": 1, "reviews_sort": None})
    assert details["name"] == "Airmsen Appliances" and "reviews" not in details
    assert reviews["seller"] == {"id": "101077439", "name": "Airmsen Appliances", "link": "https://www.walmart.com/seller/101077439",
                                 "rating": 4.5, "ratings_count": 3479}
    assert reviews["sort"] == "newest" and len(reviews["reviews"]) == 10
    assert reviews["pagination"] == {"page": 1, "items_per_page": 10, "total_pages": 71, "total_count": 708, "has_next": True}
    api.sellers_reviews(**params(schemas.SellersReviewsSchema, {"seller": "101077439", "page": "2", "sort": "rating_low"}))
    assert made[1] == ("fetch_seller", ("101077439",), {"reviews_page": 2, "reviews_sort": "RATING_ASC"})


def test_a_page_without_the_record_is_asked_again_not_called_missing(calls):
    made, answers = calls
    # HTTP 200 with the page's data but no seller in it: the site failed to fill it (an unknown seller is HTTP 404)
    pages = [page("seller_not_found", 200), page("seller_101077439")]
    answers["fetch_seller"] = lambda *a, **k: pages.pop(0)
    assert api.sellers_details(seller="101077439")["name"] == "Airmsen Appliances" and len(made) == 2
    answers["fetch_seller"] = page("seller_not_found", 200)
    with pytest.raises(fetch.WalmartUpstreamError, match="seller 102687265"):
        api.sellers_details(seller="102687265")
    assert len(made) == 4                                                        # asked twice, then a 502
    answers["fetch_seller"] = page("seller_not_found", 404)
    with pytest.raises(fetch.WalmartNotFound, match="seller 999999999 not found"):
        api.sellers_details(seller="999999999")
    assert len(made) == 5                                                        # the site's own 404: asked once
    answers["fetch_product"] = page("product_not_found_empty_shell", 200)
    with pytest.raises(fetch.WalmartUpstreamError, match="product 12516374178"):
        api.products_details(product="12516374178")
    answers["fetch_seller_products"] = page("seller_not_found", 200)
    with pytest.raises(fetch.WalmartUpstreamError):
        api.sellers_products(**params(schemas.SellersProductsSchema, {"seller": "10541"}))


def test_seller_reviews_edges(calls):
    made, answers = calls
    answers["fetch_seller"] = page("seller_reviews_past_end")
    answer = api.sellers_reviews(**params(schemas.SellersReviewsSchema, {"seller": "101077439", "page": "500"}))
    assert answer["reviews"] == [] and answer["pagination"]["total_count"] == 708 and answer["pagination"]["has_next"] is False
    # the site counts 708 reviews (71 pages) and serves a 72nd page with two more: its own pager says where the list ends
    answers["fetch_seller"] = page("seller_reviews_last_page")
    answer = api.sellers_reviews(**params(schemas.SellersReviewsSchema, {"seller": "101077439", "page": "72"}))
    assert len(answer["reviews"]) == 2 and answer["pagination"]["has_next"] is False
    answers["fetch_seller"] = page("seller_101077439")          # stands in for page 71: its pager offers a next page
    answer = api.sellers_reviews(**params(schemas.SellersReviewsSchema, {"seller": "101077439", "page": "71"}))
    assert answer["pagination"]["total_pages"] == 71 and answer["pagination"]["has_next"] is True
    answers["fetch_seller"] = page("seller_0_walmart")
    answer = api.sellers_reviews(**params(schemas.SellersReviewsSchema, {"seller": "0"}))
    assert answer["reviews"] == [] and answer["pagination"] == {"page": 1, "items_per_page": 10, "total_pages": 0, "total_count": 0,
                                                                "has_next": False}
    answers["fetch_seller"] = page("seller_not_found", 404)
    with pytest.raises(fetch.WalmartNotFound, match="seller 999999999 not found"):
        api.sellers_details(seller="999999999")


def test_seller_products(calls):
    made, answers = calls
    answers["fetch_seller_products"] = page("seller_products_10541")
    answer = api.sellers_products(**params(schemas.SellersProductsSchema, {"seller": "10541", "sort": "price_low"}))
    assert made[0] == ("fetch_seller_products", ("10541",), {"page": 1, "sort": "price_low"})
    assert answer["seller"] == {"id": "10541", "code": "531021E771DA4019924CB6C2BAF63660", "name": "LoneStar COMPUTER",
                                "link": "https://www.walmart.com/seller/10541"}
    assert len(answer["products"]) == 40 and answer["sort"] == "price_low"
    assert answer["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 25, "total_count": 1260}
    answers["fetch_seller_products"] = page("seller_products_past_end")
    answer = api.sellers_products(**params(schemas.SellersProductsSchema, {"seller": "101002280", "page": "2"}))
    assert answer["products"] == [] and answer["pagination"] == {"page": 2, "items_per_page": 40, "total_pages": 1, "total_count": 28}
    answers["fetch_seller_products"] = page("seller_not_found", 404)
    with pytest.raises(fetch.WalmartNotFound):
        api.sellers_products(**params(schemas.SellersProductsSchema, {"seller": "999999999"}))


# ---- stores --------------------------------------------------------------------------

def test_stores(calls):
    made, answers = calls
    answers["fetch_stores"] = load("stores_search_72712")
    answer = api.stores_search(**params(schemas.StoresSearchSchema, {"zip": "72712"}))
    assert made[0] == ("fetch_stores", (), {"zip_code": "72712", "latitude": None, "longitude": None, "radius": 50})
    assert answer["zip"] == "72712" and answer["radius_miles"] == 50 and answer["count"] == 39 and answer["stores"][0]["id"] == "4376"
    answers["fetch_store"] = page("store_5260")
    assert api.stores_details(store="5260")["name"] == "Rogers Pleasant Crossing Blvd Supercenter"
    answers["fetch_store"] = page("store_not_found")
    with pytest.raises(fetch.WalmartNotFound, match="store 99999 not found"):
        api.stores_details(store="99999")

"""Offline tests for the /walmart/* request schemas and the reference
resolvers.

    python -m pytest walmart/test_schemas.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from schema_fields import load_query  # noqa: E402
from walmart import refs, schemas  # noqa: E402

PRODUCT_LINK = "https://www.walmart.com/ip/Keurig-K-Express-Essentials-Black-Single-Serve-K-Cup-Pod-Coffee-Maker/12516374178"


def ok(schema, query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


def bad(schema, query, field):
    data, error = load_query(schema, query)
    assert data is None and field in error["errors"], error
    return " ".join(error["errors"][field])


# ---- refs --------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("12516374178", "12516374178"),
    (" 10450114 ", "10450114"),
    (PRODUCT_LINK, "12516374178"),
    (PRODUCT_LINK + "?classType=VARIANT&athbdg=L1800#reviews", "12516374178"),
    ("https://www.walmart.com/ip/12516374178", "12516374178"),
    ("www.walmart.com/ip/Fresh-Banana-Each/44390948/", "44390948"),
    ("walmart.com/reviews/product/12516374178?page=2", "12516374178"),
    ("2ZRAMD27J84J", "2ZRAMD27J84J"),          # the letter id: api.py looks its item id up
    ("2zramd27j84j", "2ZRAMD27J84J"),
    ("https://www.walmart.com/ip/2ZRAMD27J84J", "2ZRAMD27J84J"),
])
def test_resolve_product(value, expected):
    assert refs.resolve_product(value) == expected


@pytest.mark.parametrize("value", ["", "coffee maker", "12-34", "https://www.amazon.com/dp/B00000", "https://www.walmart.com/search?q=1",
                                    "https://www.walmart.com/ip/", "ABCDEFGHIJKL1", "https://www.walmart.com/seller/101077439"])
def test_resolve_product_refuses(value):
    with pytest.raises(ValueError):
        refs.resolve_product(value)


def test_is_item_id():
    assert refs.is_item_id("12516374178") and not refs.is_item_id("2ZRAMD27J84J") and not refs.is_item_id(None)


@pytest.mark.parametrize("value, expected", [
    ("3944", "3944"),
    ("3944_1089430", "3944_1089430"),
    ("https://www.walmart.com/browse/electronics/laptops/3944_1089430_3951", "3944_1089430_3951"),
    ("https://www.walmart.com/browse/3944_1089430?page=2&sort=price_low", "3944_1089430"),
    ("https://www.walmart.com/cp/electronics/3944", "3944"),
    ("0:4044:90548:90546:1115306:3298657", "4044_90548_90546_1115306_3298657"),     # a product's category path
])
def test_resolve_category(value, expected):
    assert refs.resolve_category(value) == expected


@pytest.mark.parametrize("value", ["", "electronics", "3944-1089430", "https://www.walmart.com/browse/electronics",
                                    "https://www.bestbuy.com/site/abcat0500000.c", "0", "0:0"])
def test_resolve_category_refuses(value):
    with pytest.raises(ValueError):
        refs.resolve_category(value)


def test_category_id_of():
    assert refs.category_id_of("0:4044:90548") == "4044_90548" and refs.category_id_of("0") is None
    assert refs.category_id_of(None) is None and refs.category_id_of("a:b") is None


@pytest.mark.parametrize("value, expected", [
    ("101077439", "101077439"),
    ("0", "0"),
    ("https://www.walmart.com/seller/101077439", "101077439"),
    ("https://www.walmart.com/global/seller/102687265/cp/shopall?page=2", "102687265"),
    ("walmart.com/seller/10541?reviewsCursor=2", "10541"),
])
def test_resolve_seller(value, expected):
    assert refs.resolve_seller(value) == expected


def test_resolve_seller_refuses_the_code_and_junk():
    with pytest.raises(ValueError, match="32-character code"):
        refs.resolve_seller("4381F1BC0E1F4498BBEB00976D74E639")
    for value in ("", "airmsen", "https://www.walmart.com/ip/1", "https://www.ebay.com/usr/x"):
        with pytest.raises(ValueError):
            refs.resolve_seller(value)
    # the search filter takes the code as well as the id
    assert refs.resolve_seller_filter("4381f1bc0e1f4498bbeb00976d74e639") == "4381F1BC0E1F4498BBEB00976D74E639"
    assert refs.resolve_seller_filter("https://www.walmart.com/seller/101077439") == "101077439"


@pytest.mark.parametrize("value, expected", [
    ("5260", "5260"), ("05260", "5260"), ("https://www.walmart.com/store/5260-rogers-ar", "5260"),
    ("https://www.walmart.com/store/100", "100"), ("walmart.com/store/3081-sacramento-ca/search?query=milk", "3081"),
])
def test_resolve_store(value, expected):
    assert refs.resolve_store(value) == expected


@pytest.mark.parametrize("value", ["", "rogers", "123456", "https://www.walmart.com/store-finder?location=72712"])
def test_resolve_store_refuses(value):
    with pytest.raises(ValueError):
        refs.resolve_store(value)


def test_resolve_zip():
    assert refs.resolve_zip("72712") == "72712" and refs.resolve_zip(" 72712-1234 ") == "72712"
    for value in ("", "7271", "727123", "abcde", "L5P 1B2"):
        with pytest.raises(ValueError):
            refs.resolve_zip(value)


def test_links():
    assert refs.absolute("/ip/x/1") == "https://www.walmart.com/ip/x/1" and refs.absolute("//i5.walmartimages.com/a.jpg") == "https://i5.walmartimages.com/a.jpg"
    assert refs.absolute("") is None and refs.absolute(None) is None and refs.absolute("javascript:void(0)") is None
    assert refs.without_query("https://x/y?a=1#b") == "https://x/y"
    assert refs.seller_link("0") == "https://www.walmart.com/seller/0" and refs.seller_link(None) is None


def test_facet_string_and_listing_query():
    pairs = refs.facet_pairs(brand=["Keurig", "Ninja"], condition="2", rating="4 - 5 Stars", deal_type=("special_offers", "Rollback"),
                             retailer="Walmart", in_stock=True, in_store=True, delivery="Tomorrow",
                             seller_code="4381F1BC0E1F4498BBEB00976D74E639", filters=[("color", "Red")])
    assert refs.facet_string(pairs) == (
        "brand:Keurig||brand:Ninja||offer_condition_group_codes_filter_v0:2||customer_rating_range_facet_new_filter_v0:4 - 5 Stars"
        "||special_offers:Rollback||retailer_type:Walmart||exclude_oos:Show available items only"
        "||fulfillment_method_in_store:In-store||fulfillment_speed:Tomorrow||seller_id:4381F1BC0E1F4498BBEB00976D74E639||color:Red")
    assert refs.facet_string([]) is None and refs.facet_pairs() == []
    assert refs.listing_query(q="coffee maker") == "q=coffee%20maker"
    assert refs.listing_query(q="tv", cat_id="3944", page=2, sort="price_low", min_price=20.0, max_price=49.99,
                              facet="brand:LG||color:Red") == (
        "q=tv&cat_id=3944&page=2&sort=price_low&min_price=20&max_price=49.99&facet=brand%3ALG%7C%7Ccolor%3ARed")
    assert refs.listing_query(page=1, sort="best_match", cat_id=None) == ""


# ---- listings ------------------------------------------------------------------------

def test_search_schema_defaults_and_mapping():
    data = ok(schemas.ProductsSearchSchema, {"query": "coffee maker"})
    assert data["query"] == "coffee maker" and data["page"] == 1 and data["sort"] == "best_match"
    assert all(data[k] is None for k in ("min_price", "max_price", "brand", "condition", "rating", "deal_type", "retailer",
                                         "in_stock", "in_store", "delivery", "filter", "category", "seller"))
    data = ok(schemas.ProductsSearchSchema, {
        "query": "laptop", "page": "3", "sort": "PRICE_LOW", "min_price": "300", "max_price": "500.5", "brand": "HP, Dell,HP",
        "condition": "restored", "rating": "4-5", "deal_type": "rollback", "retailer": "fulfilled_by_walmart",
        "in_stock": "true", "in_store": "0", "delivery": "tomorrow", "filter": "color:Red, features:Touch Screen",
        "category": "https://www.walmart.com/browse/electronics/3944", "seller": "https://www.walmart.com/seller/10541"})
    assert data["page"] == 3 and data["sort"] == "price_low" and data["min_price"] == 300 and data["max_price"] == 500.5
    assert data["brand"] == ["HP", "Dell"] and data["condition"] == "2" and data["rating"] == "4 - 5 Stars"
    assert tuple(data["deal_type"]) == ("special_offers", "Rollback")
    assert data["retailer"] == "Marketplace Sellers fulfilled by Walmart"
    assert data["in_stock"] is True and data["in_store"] is False and data["delivery"] == "Tomorrow"
    assert data["filter"] == [("color", "Red"), ("features", "Touch Screen")]
    assert data["category"] == "3944" and data["seller"] == "10541"
    assert ok(schemas.ProductsSearchSchema, {"query": "x", "sort": ""})["sort"] == "best_match"
    assert tuple(ok(schemas.ProductsSearchSchema, {"query": "x", "deal_type": "all"})["deal_type"]) == ("all_deals", "true")


@pytest.mark.parametrize("query, field", [
    ({}, "query"),
    ({"query": ""}, "query"),
    ({"query": "x", "sort": "cheapest"}, "sort"),
    ({"query": "x", "page": "0"}, "page"),
    ({"query": "x", "page": "26"}, "page"),
    ({"query": "x", "min_price": "-1"}, "min_price"),
    ({"query": "x", "min_price": "50", "max_price": "10"}, "min_price"),
    ({"query": "x", "condition": "used"}, "condition"),
    ({"query": "x", "rating": "5"}, "rating"),
    ({"query": "x", "deal_type": "sale"}, "deal_type"),
    ({"query": "x", "retailer": "amazon"}, "retailer"),
    ({"query": "x", "delivery": "anytime"}, "delivery"),     # the site's "Anytime" filters nothing
    ({"query": "x", "delivery": "2 days"}, "delivery"),
    ({"query": "x", "in_stock": "maybe"}, "in_stock"),
    ({"query": "x", "filter": "Red"}, "filter"),
    ({"query": "x", "filter": "brand:HP"}, "filter"),
    ({"query": "x", "filter": "color:Red||size:L"}, "filter"),
    ({"query": "x", "category": "electronics"}, "category"),
    ({"query": "x", "seller": "nobody"}, "seller"),
    ({"query": "x", "zip": "72712"}, "zip"),              # an unknown param is refused, not ignored
])
def test_search_schema_rejects(query, field):
    bad(schemas.ProductsSearchSchema, query, field)


def test_filter_messages():
    assert "use brand" in bad(schemas.ProductsSearchSchema, {"query": "x", "filter": "brand:HP"}, "filter")
    assert "facet:value" in bad(schemas.ProductsSearchSchema, {"query": "x", "filter": "Red"}, "filter")
    assert "min_price is higher" in bad(schemas.ProductsSearchSchema, {"query": "x", "min_price": "5", "max_price": "1"}, "min_price")
    too_many = ",".join(f"f{i}:v" for i in range(11))
    assert "At most 10" in bad(schemas.ProductsSearchSchema, {"query": "x", "filter": too_many}, "filter")


def test_category_and_deals_schemas():
    data = ok(schemas.CategoriesProductsSchema, {"category": "3944_1089430", "brand": "HP"})
    assert data["category"] == "3944_1089430" and data["brand"] == ["HP"] and "query" not in data
    bad(schemas.CategoriesProductsSchema, {}, "category")
    bad(schemas.CategoriesProductsSchema, {"category": "3944", "query": "x"}, "query")
    assert ok(schemas.DealsListSchema, {}) == {
        "category": None, "page": 1, "sort": "best_match", "min_price": None, "max_price": None, "brand": None,
        "condition": None, "rating": None, "deal_type": None, "retailer": None, "in_stock": None, "delivery": None, "filter": None}
    data = ok(schemas.DealsListSchema, {"condition": "restored", "rating": "4-5", "retailer": "walmart", "in_stock": "true",
                                        "delivery": "two_days"})
    assert (data["condition"], data["rating"], data["retailer"], data["in_stock"], data["delivery"]) == (
        "2", "4 - 5 Stars", "Walmart", True, "2 days")
    bad(schemas.DealsListSchema, {"in_store": "true"}, "in_store")     # on the deals page it leads to another page
    assert tuple(ok(schemas.DealsListSchema, {"deal_type": "clearance"})["deal_type"]) == ("special_offers", "Clearance")
    bad(schemas.DealsListSchema, {"deal_type": "all"}, "deal_type")        # every row of the deals page is a deal already
    # the site's first page of deals by lowest price drops most of them, with or without a department
    for query in ({"sort": "price_low"}, {"sort": "price_low", "category": "3944"}):
        bad(schemas.DealsListSchema, query, "sort")
    assert [ok(schemas.DealsListSchema, {"sort": v})["sort"] for v in ("price_high", "best_seller", "rating_high", "new")] == [
        "price_high", "best_seller", "rating_high", "new"]
    assert ok(schemas.CategoriesListSchema, {}) == {"category": None}
    assert ok(schemas.CategoriesListSchema, {"category": "0:3944:1089430"}) == {"category": "3944_1089430"}
    bad(schemas.CategoriesListSchema, {"category": "abc"}, "category")


# ---- products ------------------------------------------------------------------------

def test_product_schemas():
    for schema in (schemas.ProductsDetailsSchema, schemas.ProductsOffersSchema):
        assert ok(schema, {"product": PRODUCT_LINK}) == {"product": "12516374178"}
        assert "item id" in bad(schema, {"product": "coffee maker"}, "product")
        bad(schema, {}, "product")
        bad(schema, {"product": "1", "zip": "72712"}, "zip")


def test_reviews_schema():
    data = ok(schemas.ProductsReviewsSchema, {"product": "12516374178"})
    assert data == {"product": "12516374178", "page": 1, "limit": 20, "sort": "relevancy", "rating": None, "verified": None, "aspect": None}
    data = ok(schemas.ProductsReviewsSchema, {"product": "1", "page": "1000", "limit": "50", "sort": "newest", "rating": "2,1,2",
                                              "verified": "true", "aspect": "48"})
    assert data["page"] == 1000 and data["limit"] == 50 and data["sort"] == "submission-desc" and data["rating"] == [1, 2]
    assert data["verified"] is True and data["aspect"] == "48"
    assert [ok(schemas.ProductsReviewsSchema, {"product": "1", "sort": s})["sort"] for s in
            ("relevancy", "newest", "oldest", "helpful", "rating_high", "rating_low")] == [
        "relevancy", "submission-desc", "submission-asc", "helpful", "rating-desc", "rating-asc"]
    for query, field in (({"product": "1", "limit": "51"}, "limit"), ({"product": "1", "page": "1001"}, "page"),
                         ({"product": "1", "rating": "6"}, "rating"), ({"product": "1", "sort": "best"}, "sort"),
                         ({"product": "1", "aspect": "value"}, "aspect"), ({"product": "1", "verified": "x"}, "verified")):
        bad(schemas.ProductsReviewsSchema, query, field)


def test_delivery_values():
    for public, site in (("today", "Today"), ("tomorrow", "Tomorrow"), ("two_days", "2 days")):
        assert ok(schemas.ProductsSearchSchema, {"query": "x", "delivery": public})["delivery"] == site
        assert ok(schemas.CategoriesProductsSchema, {"category": "3944", "delivery": public})["delivery"] == site
        assert ok(schemas.DealsListSchema, {"delivery": public})["delivery"] == site


def test_suggestions_schema():
    assert ok(schemas.ProductsSuggestionsSchema, {"query": "coff"}) == {"query": "coff", "limit": 10}
    assert ok(schemas.ProductsSuggestionsSchema, {"query": "coff", "limit": "40"})["limit"] == 40
    bad(schemas.ProductsSuggestionsSchema, {"query": "coff", "limit": "41"}, "limit")
    bad(schemas.ProductsSuggestionsSchema, {"query": "x" * 101}, "query")


# ---- sellers and stores --------------------------------------------------------------

def test_seller_schemas():
    assert ok(schemas.SellersDetailsSchema, {"seller": "https://www.walmart.com/seller/101077439"}) == {"seller": "101077439"}
    assert "32-character code" in bad(schemas.SellersDetailsSchema, {"seller": "4381F1BC0E1F4498BBEB00976D74E639"}, "seller")
    data = ok(schemas.SellersReviewsSchema, {"seller": "101077439"})
    assert data == {"seller": "101077439", "page": 1, "sort": "SUBMISSIONTIME_DESC"}
    assert [ok(schemas.SellersReviewsSchema, {"seller": "1", "sort": s})["sort"] for s in ("newest", "oldest", "rating_high", "rating_low")] == [
        "SUBMISSIONTIME_DESC", "SUBMISSIONTIME_ASC", "RATING_DESC", "RATING_ASC"]
    bad(schemas.SellersReviewsSchema, {"seller": "1", "sort": "helpful"}, "sort")      # the site drops its reviews for a sort it does not know
    assert ok(schemas.SellersProductsSchema, {"seller": "10541", "page": "26", "sort": "price_low"}) == {
        "seller": "10541", "page": 26, "sort": "price_low"}
    bad(schemas.SellersProductsSchema, {"seller": "10541", "min_price": "300"}, "min_price")    # the seller page ignores a price range
    bad(schemas.SellersProductsSchema, {"seller": "10541", "sort": "x"}, "sort")
    # the seller's page answers its default order for these two: refused, not answered unsorted
    for ignored in ("rating_high", "new"):
        bad(schemas.SellersProductsSchema, {"seller": "10541", "sort": ignored}, "sort")
    assert [ok(schemas.SellersProductsSchema, {"seller": "1", "sort": s})["sort"] for s in ("price_low", "price_high", "best_seller")] == [
        "price_low", "price_high", "best_seller"]


def test_stores_schemas():
    assert ok(schemas.StoresSearchSchema, {"zip": "72712"}) == {"zip": "72712", "latitude": None, "longitude": None, "radius": 50}
    assert ok(schemas.StoresSearchSchema, {"latitude": "30.2672", "longitude": "-97.7431", "radius": "100"}) == {
        "zip": None, "latitude": 30.2672, "longitude": -97.7431, "radius": 100}
    assert "zip" in bad(schemas.StoresSearchSchema, {}, "zip")
    bad(schemas.StoresSearchSchema, {"zip": "abc"}, "zip")
    bad(schemas.StoresSearchSchema, {"zip": "72712", "radius": "101"}, "radius")
    bad(schemas.StoresSearchSchema, {"zip": "72712", "radius": "0"}, "radius")
    bad(schemas.StoresSearchSchema, {"zip": "72712", "latitude": "1", "longitude": "2"}, "zip")
    assert "go together" in bad(schemas.StoresSearchSchema, {"latitude": "30.2"}, "latitude")
    bad(schemas.StoresSearchSchema, {"latitude": "95", "longitude": "0"}, "latitude")
    bad(schemas.StoresSearchSchema, {"latitude": "0", "longitude": "181"}, "longitude")
    assert ok(schemas.StoresDetailsSchema, {"store": "https://www.walmart.com/store/5260-rogers-ar"}) == {"store": "5260"}
    bad(schemas.StoresDetailsSchema, {"store": "abc"}, "store")


def test_every_field_is_described():
    for name in dir(schemas):
        schema = getattr(schemas, name)
        if isinstance(schema, type) and issubclass(schema, schemas.BaseSchema) and name.endswith("Schema") and not name.startswith("_"):
            for field_name, field in schema().fields.items():
                assert field.metadata.get("description"), f"{name}.{field_name} has no description"

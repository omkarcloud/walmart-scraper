"""Offline tests for walmart/parsers.py against the raw captures in
fixtures/ (taken 2026-12-01; pages are kept packed, as the site sent them).

    python -m pytest walmart/test_parsers.py -q
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from walmart import parsers  # noqa: E402
from walmart.refs import param_value as refs_param_value  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def html(name):
    with gzip.open(os.path.join(FIXTURES, name + ".html.gz"), "rt", encoding="utf-8") as f:
        return f.read()


def page(name):
    return parsers.next_data(html(name))


def load(name):
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def row(rows, item_id):
    return next(r for r in rows if r["id"] == item_id)


# ---- the page's data ------------------------------------------------------------------

def test_next_data():
    assert page("search_coffee_maker")["page"] == "/search"
    assert page("refused_hold_tight_429")["page"] == "/waiting-hallway"
    assert page("refused_robot_or_human") is None
    assert parsers.next_data("") is None and parsers.next_data(None) is None
    assert parsers.next_data('<script id="__NEXT_DATA__" type="application/json">[1]</script>') is None
    assert parsers.next_data('<script id="__NEXT_DATA__" type="application/json">{broken</script>') is None


# ---- listings ------------------------------------------------------------------------

def test_search_page():
    listing = parsers.parse_listing(page("search_coffee_maker"))
    rows = listing["products"]
    assert listing["title"] == 'Results for "coffee maker"' and listing["query"] == "coffee maker"
    assert listing["total_count"] == 5750 and listing["site_last_page"] == 13
    assert len(rows) == 51 and sum(r["is_sponsored"] for r in rows) == 12
    assert len([r for r in rows if not r["is_sponsored"]]) == 39
    assert [r["position"] for r in rows] == list(range(1, 52))
    assert listing["location"] == {"store_id": "3081", "zip": "95829", "city": "Sacramento", "state": "CA"}
    assert [s["title"] for s in listing["more_sections"]] == ["Top deals"] and len(listing["more_sections"][0]["products"]) == 10
    assert listing["related_searches"][0]["query"] == "coffee filters" and len(listing["related_searches"]) == 10
    assert listing["category"] is None and listing["corrected_query"] is None

    keurig = next(r for r in rows if r["id"] == "12516374178" and not r["is_sponsored"])
    assert keurig["product_id"] == "2ZRAMD27J84J"
    assert keurig["name"] == "Keurig K-Express Essentials Black Single-Serve K-Cup Pod Coffee Maker"
    assert keurig["link"] == ("https://www.walmart.com/ip/Keurig-K-Express-Essentials-Black-Single-Serve-K-Cup-Pod-"
                              "Coffee-Maker/12516374178")
    assert keurig["image"].startswith("https://i5.walmartimages.com/seo/") and keurig["image"].endswith(".jpeg")
    assert keurig["price"] == 35 and keurig["was_price"] == 68.99 and keurig["currency"] == "USD"
    assert keurig["rating"] == 4.4 and keurig["reviews_count"] == 61675
    assert keurig["availability"] == "in_stock" and keurig["is_in_stock"] is True
    assert keurig["condition"] == "new" and keurig["has_variants"] is True and keurig["variant_kind"] == "actual_color"
    assert keurig["flags"] == ["Deal"] and keurig["stock_note"] == "Low stock"
    assert keurig["fulfillment_notes"] == ["Delivery as soon as 3pm", "Free shipping, arrives tomorrow", "Free pickup tomorrow"]
    assert keurig["membership_note"] == "Save with Walmart plus"
    assert keurig["other_offers_count"] == 21 and keurig["fulfilled_from"] == "store" and keurig["sales_unit"] == "each"
    assert keurig["seller"] == {"id": "0", "code": "F55CDC31AB754BB68FE0B39041159D63", "name": "Walmart.com", "link": None}
    assert keurig["category"]["id"] == "4044_90548_90546_1115306_3298657"
    assert keurig["category"]["path"][:2] == ["Home", "Appliances"]
    assert keurig["short_description"].startswith("- Fresh, hot coffee in minutes.") and "<" not in keurig["short_description"]
    assert [v["name"] for v in keurig["variants"]][:2] == ["Black", "Bluebell"]
    assert keurig["variants"][0]["id"] == "12516374178" and keurig["variants"][0]["product_id"] == "1VBPWK95CE2G"
    assert keurig["variants"][0]["link"] == "https://www.walmart.com/ip/KEUR-BRWR-K-EXPE-GEN2-BLACK/12516374178"
    assert {f["type"] for f in keurig["fulfillment"]} == {"delivery", "pickup"}
    assert keurig["fulfillment"][-1] == {"type": "delivery", "store_id": None, "arrives_by": "2026-12-01T22:59:00Z",
                                         "methods": ["unscheduled"]}

    marketplace = next(r for r in rows if r["seller"] and r["seller"]["name"] == "Ecohom")
    assert marketplace["seller"]["id"] == "102687265" and marketplace["seller"]["link"] == "https://www.walmart.com/seller/102687265"
    ranged = next(r for r in rows if r["price_range"])
    assert ranged["price_range"]["min"] <= ranged["price_range"]["max"]
    assert any(r["promotion"] for r in rows) and any(r["other_conditions_from"] for r in rows)
    for r in rows:
        assert r["id"].isdigit() and r["name"] and r["link"].startswith("https://www.walmart.com/ip/")
        assert "?" not in r["link"] and "?" not in (r["image"] or "")
        assert r["name"] == r["name"].strip() and "<" not in r["name"]


def test_search_filters():
    listing = parsers.parse_listing(page("search_coffee_maker"))
    by_facet = {f["facet"]: f for f in listing["filters"]}
    assert "sort" not in by_facet and "suggested" not in by_facet
    assert by_facet["price"]["min"] == 0 and by_facet["price"]["max"] == 200 and by_facet["price"]["param"] == "min_price / max_price"
    assert by_facet["brand"]["param"] == "brand" and len(by_facet["brand"]["values"]) > 100
    assert {"value": "Keurig", "name": "Keurig", "is_selected": False} in by_facet["brand"]["values"]
    # a filter with a param of its own lists the values that param takes (the site's own are codes and labels)
    assert [v["value"] for v in by_facet["offer_condition_group_codes_filter_v0"]["values"]] == ["new", "pre_owned", "restored"]
    assert [v["name"] for v in by_facet["offer_condition_group_codes_filter_v0"]["values"]] == ["New", "Pre-Owned", "Restored"]
    assert by_facet["offer_condition_group_codes_filter_v0"]["param"] == "condition"
    assert [v["value"] for v in by_facet["customer_rating_range_facet_new_filter_v0"]["values"]] == ["4-5", "3-3.9"]
    assert [v["name"] for v in by_facet["customer_rating_range_facet_new_filter_v0"]["values"]] == ["4 - 5 Stars", "3 - 3.9 Stars"]
    assert by_facet["color"]["param"] == "filter" and by_facet["features"]["param"] == "filter"
    assert {"value": "Red", "name": "Red", "is_selected": False} in by_facet["color"]["values"]     # `filter` takes the site's own value
    assert [v["value"] for v in by_facet["special_offers"]["values"]] == ["reduced_price", "rollback", "clearance"]
    assert [v["value"] for v in by_facet["retailer_type"]["values"]] == ["walmart", "pro_sellers", "fulfilled_by_walmart"]
    assert by_facet["exclude_oos"]["values"] == [{"value": "true", "name": "Show available items only", "is_selected": False}]
    # the toggles above the result: their one value is read from their link
    assert by_facet["fulfillment_method_in_store"]["values"][0]["value"] == "true"
    assert by_facet["fulfillment_method_in_store"]["param"] == "in_store"
    assert by_facet["fulfillment_speed"]["values"][0]["value"] == "tomorrow" and by_facet["fulfillment_speed"]["param"] == "delivery"
    assert by_facet["all_deals"]["values"][0]["value"] == "all" and by_facet["all_deals"]["param"] == "deal_type"
    assert by_facet["holiday_deals"]["param"] == "filter" and by_facet["holiday_deals"]["values"][0]["value"] == "true"
    for f in listing["filters"]:
        for value in f["values"]:
            assert value["name"].lower() not in ("n/a", "none")


def test_deals_filters_and_delivery_values():
    by_facet = {f["facet"]: f for f in parsers.parse_listing(page("deals"))["filters"]}
    speed = by_facet["fulfillment_speed"]
    # the site's Today / Tomorrow / 2 days / Anytime: "Anytime" filters nothing and is not offered
    assert speed["param"] == "delivery" and [(v["value"], v["name"]) for v in speed["values"]] == [
        ("today", "Today"), ("tomorrow", "Tomorrow"), ("two_days", "2 days")]
    assert [v["value"] for v in by_facet["customer_rating_range_facet_new_filter_v0"]["values"]] == ["4-5", "3-3.9"]


def test_param_value():
    assert refs_param_value("fulfillment_speed", "2 days") == "two_days"
    assert refs_param_value("fulfillment_speed", "Anytime") is None
    assert refs_param_value("offer_condition_group_codes_filter_v0", "2") == "restored"
    assert refs_param_value("special_offers", "Reduced Price") == "reduced_price"
    assert refs_param_value("all_deals", "true") == "all"
    assert refs_param_value("fulfillment_method", "In-store") == "true"
    assert refs_param_value("brand", "Keurig") == "Keurig" and refs_param_value("color", "Red") == "Red"


def test_search_selected_filters_stay_listed():
    listing = parsers.parse_listing(page("search_brand_and_color"))
    selected = {f["facet"]: [v["value"] for v in f["values"] if v["is_selected"]] for f in listing["filters"]}
    assert selected["brand"] == ["Keurig"] and selected["color"] == ["Red"]
    assert listing["total_count"] == 12 and len(listing["products"]) == 12 and listing["site_last_page"] == 1
    # this capture came through a US home address: the site answered for that address's own store
    assert listing["location"] == {"store_id": "4410", "zip": "28601", "city": "Hickory", "state": "NC"}


def test_search_only_the_first_stack_is_the_result():
    listing = parsers.parse_listing(page("search_in_store_several_stacks"))
    assert listing["total_count"] == 8 and len(listing["products"]) == 7
    assert [(s["title"], len(s["products"])) for s in listing["more_sections"]] == [("Other options to consider", 8), ("Top deals", 5)]


def test_search_result_cut_in_two_is_one_list():
    listing = parsers.parse_listing(page("search_result_split_over_two_stacks"))
    rows = listing["products"]
    assert [(s["title"], len(s["products"])) for s in listing["more_sections"]] == [("4 stars and above", 5), ("Top deals", 10)]
    assert len(rows) == 51 and len([r for r in rows if not r["is_sponsored"]]) == 39
    assert [r["position"] for r in rows] == list(range(1, 52))
    assert listing["total_count"] == 51605


def test_search_rows_out_of_stock_and_without_price():
    rows = parsers.parse_listing(page("search_out_of_stock_rows"))["products"]
    assert [(r["id"], r["availability"], r["is_in_stock"]) for r in rows] == [
        ("1736740710", "out_of_stock", False), ("20888517730", "out_of_stock", False),
        ("21239020004", "in_stock", True), ("15404702993", "out_of_stock", False)]
    rows = parsers.parse_listing(page("search_seller_rows_without_price"))["products"]
    bare = [r for r in rows if r["price"] is None]
    assert bare and all(r["was_price"] is None and r["price_range"] is None for r in bare)
    assert all(r["price"] != 0 for r in rows)


def test_search_no_result_and_past_end():
    empty = page("search_no_result")
    listing = parsers.parse_listing(empty)
    assert parsers.has_listing(empty) is True                 # a search with no match still is a result page
    assert listing["products"] == [] and listing["total_count"] == 0 and listing["site_last_page"] == 0
    past = page("search_past_end")
    listing = parsers.parse_listing(past)
    assert parsers.has_listing(past) is False                 # past the end the page carries no stack at all
    assert listing["products"] == [] and listing["total_count"] == 0 and listing["more_sections"] == []


def test_category_page():
    data = page("category_computers")
    listing = parsers.parse_listing(data)
    assert listing["category"] == {
        "id": "3944_1089430", "name": "Computers, Laptops and Tablets",
        "path": [{"id": "3944", "name": "Electronics", "link": "https://www.walmart.com/browse/3944"},
                 {"id": "3944_1089430", "name": "Computers, Laptops and Tablets", "link": "https://www.walmart.com/browse/3944_1089430"}]}
    assert listing["total_count"] == 900004 and listing["site_last_page"] == 25 and len(listing["products"]) == 44
    children = parsers.parse_categories(data)
    assert len(children) == 20
    assert children[1] == {"id": "3944_1089430_3951", "name": "Laptops",
                           "link": "https://www.walmart.com/browse/electronics/laptops/3944_1089430_3951", "level": 3}
    assert {c["level"] for c in children} == {3, 4}


def test_category_not_found_and_past_end():
    missing = page("category_not_found")
    assert parsers.has_listing(missing) is False
    listing = parsers.parse_listing(missing)
    assert listing["category"] is None and listing["products"] == [] and parsers.parse_categories(missing) == []
    past = page("category_past_end")
    listing = parsers.parse_listing(past)
    assert parsers.has_listing(past) is False and listing["products"] == []
    assert listing["category"]["id"] == "3944_1089430"        # the category itself is still named


def test_landing_page():
    # Toys: the site sends /browse/4171 to its landing page /cp/toys/4171, carousels and links, no product list
    data = page("category_landing_toys_4171")
    assert parsers.is_landing_page(data) and not parsers.has_listing(data)
    assert not parsers.is_landing_page(page("category_computers")) and not parsers.is_landing_page(page("category_not_found"))
    rows = parsers.parse_landing_categories(data, "4171")
    assert len(rows) == 164 and len({r["id"] for r in rows}) == 164 and all(r["id"].startswith("4171_") for r in rows)
    assert rows[0] == {"id": "4171_4172", "name": "Action Figures & Playsets", "link": "https://www.walmart.com/browse/4171_4172",
                       "level": 2}
    # a link that reads "Shop All" takes its section's name
    assert {"id": "4171_4173", "name": "Pretend Play", "link": "https://www.walmart.com/browse/4171_4173", "level": 2} in rows
    assert {r["level"] for r in rows} == {2, 3, 4, 5, 6}
    assert parsers.parse_landing_categories(data, "3944") == []


def test_deals_page():
    data = page("deals")
    listing = parsers.parse_listing(data)
    assert listing["title"] == "Deals" and listing["total_count"] == 1924 and listing["site_last_page"] == 17
    assert len(listing["products"]) == 50
    departments = parsers.parse_categories(data)
    assert len(departments) == 37 and all(d["level"] == 1 for d in departments)
    assert {"id": "3944", "name": "Electronics", "link": "https://www.walmart.com/browse/electronics/3944", "level": 1} in departments
    one = parsers.parse_listing(page("deals_one_row"))
    assert len(one["products"]) == 1 and one["products"][0]["id"] == "18730109627" and one["products"][0]["price"] == 12.23


def test_seller_products_page():
    data = page("seller_products_10541")
    listing = parsers.parse_listing(data)
    assert listing["total_count"] == 1260 and listing["site_last_page"] == 25 and len(listing["products"]) == 40
    first = listing["products"][0]
    assert first["id"] == "20514001627" and first["price"] == 599.79
    assert first["seller"] == {"id": "10541", "code": "531021E771DA4019924CB6C2BAF63660", "name": "LoneStar COMPUTER",
                               "link": "https://www.walmart.com/seller/10541"}
    assert parsers.parse_seller(data)["name"] == "LoneStar COMPUTER"
    past = parsers.parse_listing(page("seller_products_past_end"))
    assert past["products"] == [] and past["total_count"] == 28 and past["site_last_page"] == 1


def test_parse_row_tolerates_junk():
    assert parsers.parse_row(None) is None and parsers.parse_row({}) is None
    assert parsers.parse_row({"__typename": "AdPlaceholder", "type": "SponsoredVideoAd"}) is None
    bare = parsers.parse_row({"usItemId": "1"}, 3)
    assert bare["id"] == "1" and bare["position"] == 3 and bare["link"] == "https://www.walmart.com/ip/1"
    assert bare["price"] is None and bare["seller"] is None and bare["category"] is None and bare["variants"] == []
    marked = parsers.parse_row({"usItemId": "2", "name": 'Mug <span Style="background:red"></span> Set', "price": 0})
    assert marked["name"] == "Mug Set" and marked["price"] is None


# ---- products ------------------------------------------------------------------------

def test_pre_order_release_date():
    # a product page writes the release date in epoch milliseconds: {"isPreOrder": true, "releaseDate": "1822348800000"}
    product = parsers.parse_product(page("product_21182460884_pre_order"))
    assert product["name"].startswith("The Social Reckoning (Blu-ray + Digital Copy)")
    assert product["is_pre_order"] is True and product["release_date"] == "2027-10-01"
    assert parsers._release_date("2026-12-05") == "2026-12-05" and parsers._release_date(None) is None


def test_product_with_variants():
    product = parsers.parse_product(page("product_12516374178_variants"))
    assert product["id"] == "12516374178" and product["product_id"] == "1VBPWK95CE2G" and product["group_id"] == "2ZRAMD27J84J"
    assert product["name"] == "Keurig K-Express Essentials Black Single-Serve K-Cup Pod Coffee Maker"
    assert product["link"].endswith("/12516374178") and product["reviews_link"] == "https://www.walmart.com/reviews/product/12516374178"
    assert product["brand"] == "Keurig" and product["brand_link"] == "https://www.walmart.com/brand/keurig/10011386"
    assert product["model"] == "5000382288" and product["upc"] == "611247404881"
    assert product["product_type"] == "Single-Serve Brewers" and product["condition"] == "new"
    assert product["price"] == 35 and product["was_price"] == 68.99 and product["list_price"] == 68.99
    assert product["savings"] == 33.99 and product["currency"] == "USD"
    assert product["is_price_shown_in_cart_only"] is False and product["price_note"] is None
    assert product["availability"] == "in_stock" and product["is_in_stock"] is True
    assert product["rating"] == 4.4 and product["reviews_count"] == 61675
    assert product["max_order_quantity"] == 99 and product["min_order_quantity"] == 1
    assert product["flags"] == ["Deal", "10K+ bought since yesterday", "Overall pick"]
    assert product["perks"] == ["free_shipping", "free_return", "free_pickup"]
    assert product["store_aisle"] == "H22" and product["is_sold_in_stores"] is True
    assert product["seller"]["id"] == "0" and product["seller"]["name"] == "Walmart.com" and product["seller"]["type"] == "walmart"
    assert product["seller"]["link"] is None
    assert product["offers_count"] == 9 and product["other_offers_from"] == 45
    assert [(o["condition"], o["condition_text"], o["price"], o["is_in_stock"]) for o in product["condition_offers"]] == [
        ("new", "New", 35, True), ("pre_owned", "Open Box", 39, False)]
    assert len(product["images"]) == 15 and all(i.startswith("https://i5.walmartimages.com/") for i in product["images"])
    assert product["main_image"] == product["images"][0]
    assert product["videos"][0]["link"].endswith(".mp4") and len(product["infographics"]) == 1
    assert product["description"].startswith("- COMPACT COFFEE MAKER FOR SMALL SPACES") and "<" not in product["description"]
    assert product["short_description"].startswith("Easy brewing. Delicious coffee.")
    assert product["key_features"][0] == {"title": "Saves Counter Space",
                                          "text": "At only 6.5 inches wide, it fits easily in tight kitchen or office spaces."}
    assert product["category"]["id"] == "4044_90548_90546_1115306_3298657" and product["category"]["name"] == "Keurig Coffee Makers"
    assert product["category"]["path"][0] == {"id": "4044", "name": "Home", "link": "https://www.walmart.com/browse/4044"}
    assert product["return_policy"] == {"is_returnable": True, "is_free": True, "window_days": 90,
                                        "is_returnable_to_store": True, "text": "Free 90-day returns"}
    shipping, pickup, delivery = product["fulfillment"]
    assert shipping["type"] == "shipping" and shipping["is_free"] is True and shipping["arrives_by"] == "2026-12-01T22:59:00Z"
    assert shipping["order_cutoff"] == "2026-12-01T19:00:00Z" and shipping["location"] == "Sacramento, 95829"
    assert pickup["type"] == "pickup" and pickup["location"] == "Sacramento Supercenter" and pickup["max_order_quantity"] == 12
    assert pickup["arrives_by"] == "2026-12-01T15:00:00Z"            # 07:00 Pacific, written with its offset by the site
    assert delivery["price"] == 7.95 and delivery["is_free"] is False and delivery["speed"] == "Tomorrow"
    assert product["fulfillment_notes"][0] == "Free pickup, tomorrow at Sacramento Supercenter"
    assert [k["name"] for k in product["variant_options"]] == ["Actual Color"]
    assert [v["name"] for v in product["variant_options"][0]["values"]] == ["Black", "Bluebell", "Red", "Seafoam", "Warm Stone"]
    assert len(product["variants"]) == 5
    black = next(v for v in product["variants"] if v["is_selected"])
    assert black["id"] == "12516374178" and black["options"] == [{"name": "Actual Color", "value": "Black"}] and black["price"] == 35
    assert {v["id"] for v in product["variants"]} == {"12516374178", "13883356007", "17400009688", "17437211058", "18495305619"}
    assert product["specifications"][0]["name"] == "Brand" and product["specifications"][0]["value"] == "Keurig"
    assert product["specifications"][0]["note"].startswith("Keurig is renowned")
    assert len(product["specifications"]) == 10 and len(product["highlights"]) == 6
    assert product["warranty"].startswith("LIMITED ONE YEAR WARRANTY")
    assert product["protection_plans"] and product["protection_plans"][0]["group"] == "Walmart Protection Plan"
    assert product["financing_offers"] == ["Pay in 4 payments at 0% interest"]
    summary = product["reviews_summary"]
    assert summary["rating"] == 4.4 and summary["ratings_count"] == 61675 and summary["reviews_with_text_count"] == 22984
    assert summary["rating_counts"][0] == {"stars": 5, "count": 47493, "with_text_count": None}
    assert summary["recommended_percent"] == 59 and summary["media_count"] == 1490 and len(summary["customer_media"]) == 11
    assert summary["aspects"][0] == {"id": "48", "name": "Value For Money", "mentions_count": 2749}
    assert summary["top_positive_review"]["author"]["name"] == "Kayla" and summary["top_negative_review"]["rating"] == 1
    assert len(product["top_reviews"]) == 10 and product["top_reviews"][0]["date"] == "2026-10-21"
    assert product["location"] == {"store_id": "3081", "zip": "95829", "city": "Sacramento", "state": "CA"}


def test_product_brand_links():
    assert parsers.parse_product(page("product_10450114_grocery"))["brand_link"] == "https://www.walmart.com/cp/great-value/3495493"
    # a brand without a page of its own: the link is every product of it, its query is the link
    assert parsers.parse_product(page("product_1659153148_book"))["brand_link"] == (
        "https://www.walmart.com/browse/0?facet=brand:J.+K.+Rowling")
    data = page("product_12516374178_variants")
    data["props"]["pageProps"]["initialData"]["data"]["seoItemMetaData"]["brandCanonical"] = "/browse/0"
    assert parsers.parse_product(data)["brand_link"] is None and parsers.parse_product(data)["brand"] == "Keurig"


def test_product_two_variant_kinds():
    product = parsers.parse_product(page("product_5253661825_two_variant_kinds"))
    assert [(k["name"], len(k["values"])) for k in product["variant_options"]] == [("Color", 2), ("Clothing Size", 6)]
    assert len(product["variants"]) == 10
    selected = next(v for v in product["variants"] if v["is_selected"])
    assert selected["id"] == "5253661825"
    assert selected["options"] == [{"name": "Color", "value": "Black, Grey, White, Navy, Green, Blue"},
                                   {"name": "Clothing Size", "value": "XL"}]


def test_product_marketplace_seller():
    product = parsers.parse_product(page("product_19360562631_marketplace_seller"))
    assert product["seller"] == {
        "id": "102687265", "code": "176514A4D0D842A7905373E169E2405F", "name": "Ecohom", "business_name": None,
        "type": "marketplace", "link": "https://www.walmart.com/seller/102687265",
        "logo": "https://i5.walmartimages.com/asr/08746a77-4fef-4837-839a-b7d50f02f76c.ba79481df9cf0fda276f4f628e0ef3f3.jpeg",
        "rating": 4.32, "reviews_count": 3834, "is_pro_seller": True, "is_fulfilled_by_walmart": True}
    assert product["price"] == 62.99 and product["was_price"] == 120.99 and product["brand"] == "Patbrela"
    assert [(f["type"], f["availability"]) for f in product["fulfillment"]] == [
        ("shipping", "in_stock"), ("pickup", "out_of_stock"), ("delivery", "not_available")]


def test_product_price_in_cart_and_no_reviews():
    product = parsers.parse_product(page("product_21454107471_no_reviews_price_in_cart"))
    assert product["price"] == 110.49 and product["is_price_shown_in_cart_only"] is True
    assert product["price_note"] == "See price in cart"
    assert product["rating"] is None and product["reviews_count"] is None and product["top_reviews"] == []
    assert product["reviews_summary"]["ratings_count"] == 0 and product["reviews_summary"]["rating"] is None
    assert product["reviews_summary"]["top_positive_review"] is None and product["reviews_summary"]["aspects"] == []


def test_product_grocery():
    product = parsers.parse_product(page("product_10450114_grocery"))
    assert product["name"].startswith("Great Value Whole Vitamin D Milk") and product["brand"] == "Great Value"
    assert product["price"] == 3.3 and product["unit_price"] == {"amount": 0.026, "text": "2.6 ¢/fl oz"}
    assert product["ingredients"] == {"ingredients": "MILK, VITAMIN D3", "active_ingredients": None, "inactive_ingredients": None}
    nutrition = product["nutrition"]
    assert nutrition["calories"] == 150 and nutrition["serving"][1] == {"name": "Serving Size", "value": "1 cup (240mL)"}
    assert nutrition["nutrients"][0] == {"name": "Total Fat", "amount": "8g", "daily_value": "10%", "children": []}
    sugars = next(n for n in nutrition["nutrients"] if n["name"] == "Total Sugars")
    assert sugars["children"] == [{"name": "Added Sugars", "amount": "0g", "daily_value": "0%", "children": []}]
    assert product["directions"][0] == {"name": "Instructions", "value": "Keep refrigerated."}
    assert product["store_aisle"] == "A33" and product["upc"] == "078742351865"
    shipping, pickup, _ = product["fulfillment"]
    assert shipping["availability"] == "out_of_stock" and pickup["availability"] == "in_stock" and pickup["speed"] == "Today"


def test_product_out_of_stock_and_book():
    gone = parsers.parse_product(page("product_1736740710_out_of_stock"))
    assert gone["availability"] == "out_of_stock" and gone["is_in_stock"] is False and gone["price"] == 304.58
    assert gone["variants"] == [] and gone["variant_options"] == [] and gone["store_aisle"] is None
    book = parsers.parse_product(page("product_1659153148_book"))
    assert book["upc"] is None and book["model"] is None and book["product_type"] == "Books"
    assert book["specifications"][1] == {"name": "Author", "value": "J. K. Rowling", "about": None, "note": None}
    assert len(book["specifications"]) == 34


@pytest.mark.parametrize("name", ["product_not_found_404", "product_not_found_410", "product_not_found_empty_shell"])
def test_product_not_found(name):
    data = page(name)
    assert parsers.product_of(data) is None and parsers.parse_product(data) is None
    assert parsers.primary_item_id(data) is None


def test_product_letter_id_shell_names_the_item():
    data = page("product_letter_id_shell")
    assert parsers.parse_product(data) is None            # the shell has no price and no item id of its own
    assert parsers.primary_item_id(data) == "12516374178"
    assert parsers.primary_item_id(page("product_12516374178_variants")) == "12516374178"
    assert parsers.primary_item_id({}) is None and parsers.parse_product({}) is None


# ---- reviews -------------------------------------------------------------------------

def test_reviews_page():
    parsed = parsers.parse_reviews(page("reviews_12516374178_page_2"))
    assert parsed["product"]["id"] == "12516374178" and parsed["product"]["name"].startswith("Keurig K-Express")
    assert parsed["sort"] == "relevancy" and parsed["matching_count"] == 22984 and parsed["pageable_count"] == 10000
    assert len(parsed["reviews"]) == 10
    review = parsed["reviews"][1]
    assert review["id"] == "448950903" and review["title"] == "Good purchase. Happy with it!" and review["rating"] == 4
    assert review["date"] == "2026-11-10" and review["is_verified_purchase"] is True and review["badges"] == ["Verified Purchase"]
    assert review["text"].startswith("I like it, but feel it is a bit overpriced.")
    assert review["author"] == {"name": "SheilaM", "location": None, "is_top_reviewer": True, "reviews_count": 50}
    assert review["product"]["id"] == "17437211058" and review["product"]["options"] == [{"name": "Color", "value": "Seafoam"}]
    assert review["seller"] == {"id": "0", "name": "Walmart.com"} and review["fulfilled_by"] == "Walmart"
    assert review["source"] == "bazaarvoice" and review["language"] == "English"
    assert review["aspects"] == [{"id": "178", "sentiment": "positive"}]
    assert review["replies"][0]["from"] == "Keurig Care" and review["replies"][0]["text"].startswith("Thank you for taking the time")
    assert "author_id" not in review and "authorId" not in json.dumps(parsed)
    with_media = next(r for r in parsed["reviews"] if r["media"])
    assert with_media["media"][0]["type"] == "image" and with_media["media"][0]["link"].startswith("https://i5.walmartimages.com/")
    summary = parsed["summary"]
    assert summary["rating_counts"] == [
        {"stars": 5, "count": 47493, "with_text_count": 15196}, {"stars": 4, "count": 4865, "with_text_count": 1862},
        {"stars": 3, "count": 2056, "with_text_count": 974}, {"stars": 2, "count": 1412, "with_text_count": 887},
        {"stars": 1, "count": 5849, "with_text_count": 4065}]
    assert summary["feature_scores"][0] == {"id": "44", "name": "Morning coffee", "score": 4, "sentiment": "positive"}
    assert summary["summary_points"][0] == {"aspect_id": "165", "title": "Reservoir access", "sentiment": "neutral",
                                            "text": "Side tank fills easily but requires frequent refills."}


def test_reviews_none_not_found_and_past_end():
    none = parsers.parse_reviews(page("reviews_none"))
    assert none["product"]["id"] == "21454107471" and none["reviews"] == [] and none["matching_count"] == 0
    assert none["summary"]["ratings_count"] == 0 and none["summary"]["rating"] is None
    assert parsers.parse_reviews(page("reviews_not_found")) is None
    past = parsers.parse_reviews(page("reviews_past_end"))
    assert past["reviews"] == [] and past["matching_count"] == 887 and past["pageable_count"] == 887


def test_parse_review_tolerates_junk():
    assert parsers.parse_review(None) is None and parsers.parse_review({}) is None
    bare = parsers.parse_review({"reviewId": 7, "rating": "5", "reviewSubmissionTime": "1/2/2026"})
    assert bare["id"] == "7" and bare["rating"] == 5 and bare["date"] == "2026-01-02"
    assert bare["title"] is None and bare["media"] == [] and bare["replies"] == [] and bare["seller"] is None
    assert bare["product"] is None         # a review that names no variant is of the product itself


# ---- offers --------------------------------------------------------------------------

def test_offers():
    payload = load("offers_12516374178")
    offers = parsers.parse_offers(payload)
    assert parsers.offers_product(payload) is not None and len(offers) == 9
    assert [o["price"] for o in offers] == [35, 45, 65.99, 68.99, 68.79, 71, 71, 77, 79.99]
    first, second = offers[0], offers[1]
    assert first["seller"]["id"] == "0" and first["seller"]["type"] == "walmart" and first["is_sold_in_stores"] is True
    assert first["shipping_price"] is None and first["condition"] == "new"
    assert second["seller"]["id"] == "103229485" and second["seller"]["name"] == "First Class Distributors LLC"
    assert second["seller"]["link"] == "https://www.walmart.com/seller/103229485" and second["seller"]["type"] == "marketplace"
    assert second["shipping_price"] == 10.98 and second["was_price"] == 68.99 and second["currency"] == "USD"
    assert second["arrives_by"] == "2026-12-05T22:59:00Z" and second["arrives_by_latest"] == "2026-12-08T22:59:00Z"
    assert second["return_policy"]["window_days"] == 30 and second["return_policy"]["text"] == "Free Holiday returns until Jan 31"
    assert second["fulfillment"][0] == {
        "type": "shipping", "availability": "in_stock", "is_available": True, "is_free": False, "price": 10.98,
        "speed": None, "arrives_by": "2026-12-05T22:59:00Z", "order_cutoff": None, "location": "Sacramento, 95829",
        "available_quantity": None, "max_order_quantity": 17, "is_low_in_stock": None}
    assert offers[2]["shipping_price"] == 0                     # free shipping is a price of 0, not a missing one
    assert len(parsers.parse_offers(load("offers_single_seller"))) == 1


def test_offers_not_found():
    payload = load("offers_not_found")
    assert parsers.offers_product(payload) is None and parsers.parse_offers(payload) == []


# ---- suggestions ---------------------------------------------------------------------

def test_suggestions():
    parsed = parsers.parse_suggestions(load("suggestions_coff"))
    assert [s["query"] for s in parsed["suggestions"]][:3] == ["coffee", "coffee creamer", "coffee maker"]
    assert parsed["suggestions"][1]["link"] == "https://www.walmart.com/search?q=coffee+creamer"
    assert parsed["suggestions"][0]["image"].startswith("https://i5.walmartimages.com/")
    assert len(parsed["suggestions"]) == 10 and len(parsed["shortcuts"]) == 11
    assert parsed["shortcuts"][1] == {
        "name": "Shop all coffee", "link": "https://www.walmart.com/browse/food/coffee/976759_1086446_8753286",
        "image": "https://i5.walmartimages.com/dfw/4ff9c6c9-4747/k2-_6ed5bc40-a317-4397-a771-4830e7991249.v1.png",
        "category_id": "976759_1086446_8753286"}
    assert parsers.parse_suggestions(load("suggestions_no_result")) == {"suggestions": [], "shortcuts": []}
    assert parsers.parse_suggestions({}) == {"suggestions": [], "shortcuts": []}
    # a suggestion's own '&' or '#' must not cut the search link short
    marked = parsers.parse_suggestions({"queries": [{"displayName": "m&m's candy"}]})["suggestions"][0]
    assert marked["link"] == "https://www.walmart.com/search?q=m%26m%27s+candy"


# ---- sellers -------------------------------------------------------------------------

def test_seller_page():
    data = page("seller_101077439")
    seller = parsers.parse_seller(data)
    assert seller["id"] == "101077439" and seller["code"] == "4381F1BC0E1F4498BBEB00976D74E639"
    assert seller["name"] == "Airmsen Appliances" and seller["business_name"] == "AIRMSEN"
    assert seller["link"] == "https://www.walmart.com/seller/101077439"
    assert seller["products_link"] == "https://www.walmart.com/seller/101077439/cp/shopall"
    assert seller["type"] == "marketplace" and seller["is_active"] is True and seller["is_pro_seller"] is True
    assert seller["phone"] == "8447252333" and seller["phone_country_code"] == "+1"
    assert seller["address"] == {"line1": "Shenzhenshi Longgangqu Jihuajiedao Gankengshequ", "city": "Shenzhen",
                                 "state": "GD", "zip": "518112", "country": "CN"}
    assert seller["about"].startswith("STEP FORWARD TO SMART LIFE!")
    assert seller["rating"] == 4.5 and seller["ratings_count"] == 3479 and seller["reviews_count"] == 697
    assert seller["rating_counts"][0] == {"stars": 5, "count": 2668} and seller["rating_counts"][-1] == {"stars": 1, "count": 281}
    assert len(seller["top_products"]) == 15 and seller["top_products"][0]["id"] == "2179826827"
    assert seller["top_products"][0]["price"] == 37.99 and seller["top_products"][0]["brand"] == "Biemlerfn"
    # what the page keeps from its visitors stays out: the seller's email and second address line
    assert "email" not in seller and "walmart@eanxa.com" not in json.dumps(seller) and "Room 2212" not in json.dumps(seller)
    reviews = parsers.parse_seller_reviews(data)
    assert reviews["matching_count"] == 708 and reviews["has_next"] is True and reviews["sort"] == "SUBMISSIONTIME_DESC"
    first = reviews["reviews"][0]
    assert first["id"] == "46615c67-1eb7-35da-8f57-87e76bd0e069" and first["rating"] == 4 and first["date"] == "2026-11-29"
    assert first["text"] == "fine" and first["author"] == {"name": "Oldsalt"} and first["is_verified_purchase"] is True
    assert first["product"]["id"] == "16903456907" and first["product"]["link"] == "https://www.walmart.com/ip/16903456907"


def test_seller_edge_pages():
    walmart = page("seller_0_walmart")
    assert parsers.parse_seller(walmart)["id"] == "0" and parsers.parse_seller(walmart)["name"] == "Walmart.com"
    assert parsers.parse_seller(walmart)["products_link"] is None and parsers.parse_seller_reviews(walmart) is None
    assert parsers.parse_seller(page("seller_not_found")) is None
    last = parsers.parse_seller_reviews(page("seller_reviews_last_page"))
    assert len(last["reviews"]) == 2 and last["has_next"] is False
    past = parsers.parse_seller_reviews(page("seller_reviews_past_end"))
    assert past["reviews"] == [] and past["matching_count"] == 708
    # a sort the site does not know: the page comes back without the seller and without reviews
    unknown = page("seller_reviews_unknown_sort")
    assert parsers.parse_seller(unknown) is None and parsers.parse_seller_reviews(unknown) is None


# ---- stores --------------------------------------------------------------------------

def test_store_page():
    store = parsers.parse_store_page(page("store_5260"))
    assert store["id"] == "5260" and store["name"] == "Rogers Pleasant Crossing Blvd Supercenter"
    assert store["format"] == "Walmart Supercenter" and store["link"] == "https://www.walmart.com/store/5260"
    assert store["phone"] == "479-621-9769" and "distance_miles" not in store
    assert store["address"] == {"line1": "4208 Pleasant Crossing Blvd", "line2": None, "city": "Rogers", "state": "AR",
                                "zip": "72758", "country": "US"}
    assert store["coordinates"] == {"latitude": 36.278817, "longitude": -94.151181} and store["is_open_24_hours"] is False
    assert store["hours"][0] == {"day": "sunday", "opens": "06:00", "closes": "23:00", "is_closed": False} and len(store["hours"]) == 7
    assert store["special_hours"] == [
        {"name": "Thanksgiving 2026", "date": "2026-11-26", "opens": None, "closes": None, "is_closed": True},
        {"name": "Christmas Eve 2026", "date": "2026-12-24", "opens": "06:00", "closes": "18:00", "is_closed": False},
        {"name": "Christmas Day 2026", "date": "2026-12-25", "opens": None, "closes": None, "is_closed": True}]
    pharmacy = next(s for s in store["services"] if s["code"] == "pharmacy")
    assert pharmacy["phone"] == "479-621-0629" and pharmacy["hours"][0] == {"day": "sunday", "opens": "10:00", "closes": "18:00", "is_closed": False}
    assert len(store["services"]) == 37 and "pickup_instore" in store["pickup_and_delivery"]
    assert store["fuel_prices"][1] == {"name": "Unleaded", "price": 2.779, "currency": "USD"}
    assert store["fuel_prices_updated_at"] == "2026-11-30T08:18:57Z"
    assert store["about"].startswith("Whether you're looking for new furniture") and "<" not in store["about"]
    assert len(store["nearby_stores"]) == 32 and store["nearby_stores"][0]["id"] == "5837"
    assert store["nearby_stores"][0]["distance_miles"] == 2.26
    assert all(n["id"] != "5260" for n in store["nearby_stores"])


def test_store_not_found():
    data = page("store_not_found")
    assert parsers.store_node(data) is None and parsers.parse_store_page(data) is None


def test_stores_search():
    stores = parsers.parse_stores(load("stores_search_72712"))
    assert len(stores) == 39 and stores[0]["id"] == "4376" and stores[0]["distance_miles"] == 0.51
    assert stores[0]["name"] == "Bentonville N Walton Blvd Neighborhood Market" and stores[0]["format"] == "Neighborhood Market"
    assert stores[0]["address"]["zip"] == "72712" and stores[0]["coordinates"] == {"latitude": 36.389152, "longitude": -94.219316}
    assert [s["distance_miles"] for s in stores] == sorted(s["distance_miles"] for s in stores)
    assert stores[0]["services"][1] == {"code": "pharmacy", "name": "Pharmacy", "phone": "479-268-9830",
                                        "is_open_24_hours": None, "hours": []}
    assert parsers.parse_stores(load("stores_search_radius_error")) == []
    assert parsers.parse_stores({}) == []
    # a ZIP code the site cannot place (00000) is not an error there: it answers stores somewhere else
    elsewhere = parsers.parse_stores(load("stores_search_bad_zip"))
    assert [(s["id"], s["address"]["zip"], s["distance_miles"]) for s in elsewhere] == [("1550", "81230", 26.79), ("921", "81201", 33.32)]


# ---- values --------------------------------------------------------------------------

def test_location():
    assert parsers.parse_location(None) is None and parsers.parse_location({}) is None
    assert parsers.parse_location({"postalCode": "95829", "city": "Sacramento", "stateOrProvinceCode": "CA", "storeIds": ["3081"]}) == {
        "store_id": "3081", "zip": "95829", "city": "Sacramento", "state": "CA"}

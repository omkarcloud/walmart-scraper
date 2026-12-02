"""The /walmart/* endpoint functions (route_glue's route_table calls them
with the schema's loaded kwargs).

Caching (cache.cached_call) sits here, on the upstream pages as well as on
the answers, so endpoints that read the same page pay one fetch:

  walmart.seller_page     a seller's page (the seller and one page of its
                          reviews): sellers/details and the first page of
                          sellers/reviews are two views of it
  walmart.category_page   a category's first page: categories/list and the
                          first unfiltered page of categories/products
  walmart.seller_code     the 32-character code the search's seller filter
                          takes, looked up from the seller's page once

Every answer names the store the site made it for (`location`): requests
leave as first visits, so that is the store the site gives a visitor it
cannot place (Sacramento CA 95829, store 3081).
"""
import math
from urllib.parse import urlparse

from cache import cached_call
from walmart import cache_config as ttl
from walmart import parsers
from walmart import refs
from walmart.fetch import (SITE_HOST, WalmartBadRequest, WalmartNotFound, WalmartUpstreamError, fetch_category,
                           fetch_deals, fetch_offers, fetch_product, fetch_reviews, fetch_search, fetch_seller,
                           fetch_seller_products, fetch_store, fetch_stores, fetch_suggestions)

_SORT_NAMES = {token: name for name, token in refs.SORTS.items()}
_REVIEW_SORT_NAMES = {token: name for name, token in refs.REVIEW_SORTS.items()}
_SELLER_REVIEW_SORT_NAMES = {token: name for name, token in refs.SELLER_REVIEW_SORTS.items()}
_CONDITION_NAMES = {code: name for name, code in refs.CONDITIONS.items()}
_RATING_NAMES = {label: name for name, label in refs.RATINGS.items()}
_DEAL_NAMES = {pair: name for name, pair in refs.DEAL_TYPES.items()}
_RETAILER_NAMES = {label: name for name, label in refs.RETAILERS.items()}
_DELIVERY_NAMES = {label: name for name, label in refs.DELIVERY.items()}

# How deep the site lets a walk go (measured 2026-12-01): a search answered
# 40 rows on page 10 and none on pages 11-13 although it printed 13 pages;
# a category answered 9 rows on page 11 and none on page 12 (it printed 25).
SEARCH_LAST_PAGE = 10
CATEGORY_LAST_PAGE = 11
SUGGESTIONS_ASKED = 50      # the search box's own call takes num up to here (it answered 46)


# ---- one record's page ---------------------------------------------------------------

def _record_page(fetch, find, label):
    """fetch() -> (the page, find(its data)). A seller or a product the
    site answers HTTP 404 / 410 for does not exist. An HTTP 200 page
    without the record is a page the site failed to fill: it is asked once
    more, and the call fails (502) rather than calling the record missing
    (2026-12-01: a seller page came back so once, and whole the next six
    times)."""
    for _ in range(2):
        page = fetch()
        found = find(page.data or {})
        if found is not None:
            return page, found
        if page.status in (404, 410):
            raise WalmartNotFound(f"{label} not found")
    raise WalmartUpstreamError(f"the site sent the page of {label} without it")


# ---- listings ------------------------------------------------------------------------

def _facets(data, seller_code=None):
    return refs.facet_pairs(
        brand=data.get("brand"), condition=data.get("condition"), rating=data.get("rating"),
        deal_type=data.get("deal_type"), retailer=data.get("retailer"), in_stock=data.get("in_stock"),
        in_store=data.get("in_store"), delivery=data.get("delivery"), seller_code=seller_code,
        filters=data.get("filter"))


def _listing_params(data, pairs, **extra):
    return dict(page=data.get("page") or 1, sort=data.get("sort"), min_price=data.get("min_price"),
                max_price=data.get("max_price"), facet=refs.facet_string(pairs), **extra)


def _applied(data):
    """The filters of a listing request, as the caller wrote them."""
    return {
        "min_price": data.get("min_price"),
        "max_price": data.get("max_price"),
        "brand": list(data.get("brand") or []),
        "condition": _CONDITION_NAMES.get(data.get("condition")),
        "rating": _RATING_NAMES.get(data.get("rating")),
        "deal_type": _DEAL_NAMES.get(tuple(data["deal_type"])) if data.get("deal_type") else None,
        "retailer": _RETAILER_NAMES.get(data.get("retailer")),
        "is_in_stock_only": bool(data.get("in_stock")),
        "is_in_store_only": bool(data.get("in_store")),
        "delivery": _DELIVERY_NAMES.get(data.get("delivery")),
        "filter": [f"{name}:{value}" for name, value in (data.get("filter") or [])],
    }


def _check_filters(parsed, data):
    """A `filter` the result page does not offer filters nothing there: say
    so instead of answering the unfiltered list. (A page without rows
    offers no filters, so nothing can be said about it.)"""
    offered = {row["facet"] for row in parsed["filters"]}
    if not parsed["products"]:
        return
    for name, _ in data.get("filter") or []:
        if name not in offered:
            raise WalmartBadRequest(
                f"'{name}' is not a filter of this result. Its filters are in `filters` of the unfiltered answer: "
                + ", ".join(sorted(row["facet"] for row in parsed["filters"] if row["param"] == "filter")[:25]) + ".")


def _pagination(parsed, page, per_page, last_page=None):
    """The pagination block of a listing. `total_count` is what the site
    counts; `total_pages` is how far it lets a walk go."""
    total = parsed["total_count"]
    pages = parsed["site_last_page"] or (math.ceil(total / per_page) if total else 0)
    if last_page:
        pages = min(pages, last_page)
    if not parsed["products"] and page == 1:
        pages, total = 0, 0
    return {"page": page, "items_per_page": per_page, "total_pages": pages, "total_count": total}


def _page_rows(parsed, page):
    """The rows of the page that was asked for. Past its last page the
    deals list answers rows again (page 25 of 17 answered 58): the site's
    own last page decides."""
    last = parsed["site_last_page"]
    if page > 1 and last and page > last:
        return []
    return parsed["products"]


def _listing_answer(head, parsed, data, per_page, last_page=None):
    page = data.get("page") or 1
    products = _page_rows(parsed, page)
    return {
        **head,
        "sort": _SORT_NAMES.get(data.get("sort"), "best_match"),
        "applied_filters": _applied(data),
        "location": parsed["location"],
        "products": products,
        # what the site puts around a result belongs to a page that has one
        "more_sections": parsed["more_sections"] if products else [],
        "filters": parsed["filters"] if products else [],
        "related_searches": parsed["related_searches"] if products else [],
        "pagination": _pagination(parsed, page, per_page, last_page),
    }


def _seller_code(seller):
    """The 32-character code of a seller id (what the search filter takes)."""
    if refs.SELLER_CODE_RE.match(seller):
        return seller

    def lookup(seller):
        record = _seller_page(seller, 1, None)["seller"]
        if not record.get("code"):
            raise WalmartNotFound(f"seller {seller} not found")
        return record["code"]
    return cached_call("walmart.seller_code", {"seller": seller}, lookup, ttl.SELLER_CODE_CACHE)


def _products_search(**data):
    query, page = data["query"], data.get("page") or 1
    seller_code = _seller_code(data["seller"]) if data.get("seller") else None
    pairs = _facets(data, seller_code)
    page_answer = fetch_search(refs.search_term(query), **_listing_params(data, pairs, cat_id=data.get("category")))
    parsed = parsers.parse_listing(page_answer.data or {})
    _check_filters(parsed, data)
    head = {
        "query": query,
        "corrected_query": parsed["corrected_query"],
        "category": parsed["category"] or ({"id": data["category"], "name": None, "path": []} if data.get("category") else None),
        "seller": data.get("seller"),
    }
    return _listing_answer(head, parsed, data, refs.LISTING_PAGE_SIZE, SEARCH_LAST_PAGE)


def products_search(**data):
    return cached_call("walmart.search", data, _products_search, ttl.LISTING_CACHE)


def _is_plain(data):
    """A category's first page with nothing set: the page categories/list reads too."""
    return (data.get("page") or 1) == 1 and data.get("sort") in (None, "best_match") and not any(
        data.get(key) not in (None, [], False) for key in
        ("min_price", "max_price", "brand", "condition", "rating", "deal_type", "retailer", "in_stock", "in_store",
         "delivery", "filter"))


def _fetch_category_page(category):
    page_answer = fetch_category(category)
    data = page_answer.data or {}
    if parsers.is_landing_page(data):
        return {"listing": None, "children": parsers.parse_landing_categories(data, category)}
    _refuse_off_site(category, page_answer)
    if not parsers.has_listing(data):
        raise WalmartNotFound(f"category {category} not found")
    return {"listing": parsers.parse_listing(data), "children": parsers.parse_categories(data)}


def _refuse_off_site(category, page_answer):
    host = urlparse(page_answer.link or "").hostname
    if page_answer.data is None and host and host != SITE_HOST:
        raise WalmartBadRequest(f"category {category} leads off walmart.com, to {host}: it lists no products")


def _landing(category):
    return WalmartBadRequest(f"category {category} is a landing page on walmart.com, without a product list of its own: "
                             f"/categories/list?category={category} lists its subcategories, whose products this endpoint lists")


def _category_page(category):
    return cached_call("walmart.category_page", {"category": category}, _fetch_category_page, ttl.LISTING_CACHE)


def _categories_products(**data):
    category, page = data["category"], data.get("page") or 1
    if _is_plain(data):
        parsed = _category_page(category)["listing"]
        if parsed is None:
            raise _landing(category)
    else:
        page_answer = fetch_category(category, **_listing_params(data, _facets(data)))
        raw = page_answer.data or {}
        if parsers.is_landing_page(raw):
            raise _landing(category)
        _refuse_off_site(category, page_answer)
        parsed = parsers.parse_listing(raw)
        if not parsers.has_listing(raw) and not parsed["category"] and page == 1 and not _has_filters(data):
            raise WalmartNotFound(f"category {category} not found")
    _check_filters(parsed, data)
    head = {"category": parsed["category"] or {"id": category, "name": None, "path": []}}
    return _listing_answer(head, parsed, data, refs.LISTING_PAGE_SIZE, CATEGORY_LAST_PAGE)


def _has_filters(data):
    return any(data.get(key) not in (None, [], False) for key in
               ("min_price", "max_price", "brand", "condition", "rating", "deal_type", "retailer", "in_stock", "in_store",
                "delivery", "filter"))


def categories_products(**data):
    return cached_call("walmart.category_products", data, _categories_products, ttl.LISTING_CACHE)


def _deals_list(**data):
    pairs = _facets(data)
    page_answer = fetch_deals(**_listing_params(data, pairs, cat_id=data.get("category")))
    raw = page_answer.data or {}
    parsed = parsers.parse_listing(raw)
    _check_filters(parsed, data)
    head = {
        "title": parsed["title"],
        "category": parsed["category"] or ({"id": data["category"], "name": None, "path": []} if data.get("category") else None),
    }
    answer = _listing_answer(head, parsed, data, refs.DEALS_PAGE_SIZE)
    answer["applied_filters"] = {key: value for key, value in answer["applied_filters"].items() if key != "is_in_store_only"}
    # the page's in-store toggle leads to another page, not a filter of this
    # list (schemas.DealsListSchema has no in_store)
    answer["filters"] = [row for row in answer["filters"] if row["param"] != "in_store"]
    return answer


def deals_list(**data):
    return cached_call("walmart.deals", data, _deals_list, ttl.LISTING_CACHE)


def _sellers_products(seller, page, sort):
    page_answer, record = _record_page(lambda: fetch_seller_products(seller, page=page, sort=sort), parsers.parse_seller,
                                       f"seller {seller}")
    parsed = parsers.parse_listing(page_answer.data or {})
    return {
        "seller": {"id": record["id"], "code": record["code"], "name": record["name"], "link": record["link"]},
        "sort": _SORT_NAMES.get(sort, "best_match"),
        "location": parsed["location"],
        "products": _page_rows(parsed, page),
        "pagination": _pagination(parsed, page, refs.LISTING_PAGE_SIZE),
    }


def sellers_products(**data):
    return cached_call("walmart.seller_products", data, _sellers_products, ttl.LISTING_CACHE)


# ---- products ------------------------------------------------------------------------

def _lookup_item_id(product):
    item_id = parsers.primary_item_id(fetch_product(product).data or {})
    if not item_id:
        raise WalmartNotFound(f"product {product} not found")
    return item_id


def _item_id(product):
    """The item id of a `product` param: itself, or the one the page of a
    letter id names (looked up once, then cached)."""
    if refs.is_item_id(product):
        return product
    return cached_call("walmart.item_id", {"product": product}, _lookup_item_id, ttl.ITEM_ID_CACHE)


def _products_details(product):
    product = _item_id(product)
    _, record = _record_page(lambda: fetch_product(product), parsers.parse_product, f"product {product}")
    return record


def products_details(**data):
    return cached_call("walmart.details", data, _products_details, ttl.PRODUCT_CACHE)


def _products_offers(product):
    product = _item_id(product)
    payload = fetch_offers(product)
    if parsers.offers_product(payload) is None:
        raise WalmartNotFound(f"product {product} not found")
    offers = parsers.parse_offers(payload)
    return {
        "product": {"id": product, "link": refs.product_link(product)},
        "offers_count": len(offers),
        "lowest_price": min((o["price"] for o in offers if o["price"] is not None), default=None),
        "currency": parsers.CURRENCY,
        "offers": offers,
    }


def products_offers(**data):
    return cached_call("walmart.offers", data, _products_offers, ttl.OFFERS_CACHE)


def _products_reviews(product, page, limit, sort, rating, verified, aspect):
    product = _item_id(product)
    page_answer = fetch_reviews(product, page=page, limit=limit, sort=sort, ratings=rating, verified=verified,
                                aspect=aspect)
    parsed = parsers.parse_reviews(page_answer.data or {})
    if parsed is None:
        raise WalmartNotFound(f"product {product} not found")
    # What the site pages through: the matching reviews, up to its cap. A
    # page past that answers the FIRST page again, so it is emptied here.
    pageable = min(parsed["pageable_count"] or parsed["matching_count"], refs.MAX_REVIEWS)
    reviews = parsed["reviews"] if (page - 1) * limit < pageable else []
    parsed["product"]["id"] = parsed["product"]["id"] or product
    return {
        "product": parsed["product"],
        "sort": _REVIEW_SORT_NAMES.get(sort, "relevancy"),
        "applied_filters": {"rating": rating or [], "is_verified_only": bool(verified), "aspect": aspect},
        "summary": parsed["summary"],
        "reviews": reviews,
        "pagination": {
            "page": page,
            "items_per_page": limit,
            "total_pages": math.ceil(pageable / limit) if pageable else 0,
            "total_count": parsed["matching_count"],
        },
    }


def products_reviews(**data):
    return cached_call("walmart.reviews", data, _products_reviews, ttl.REVIEWS_CACHE)


def _products_suggestions(query, limit):
    parsed = parsers.parse_suggestions(fetch_suggestions(query, SUGGESTIONS_ASKED if limit > 10 else limit))
    suggestions = parsed["suggestions"][:limit]
    return {"query": query, "count": len(suggestions), "suggestions": suggestions, "shortcuts": parsed["shortcuts"]}


def products_suggestions(**data):
    return cached_call("walmart.suggestions", data, _products_suggestions, ttl.SUGGESTIONS_CACHE)


# ---- categories ----------------------------------------------------------------------

def _fetch_departments():
    """The departments: the deals page lists every one that has a deal."""
    return [row for row in parsers.parse_categories(fetch_deals().data or {}) if row["level"] == 1]


def _categories_list(category):
    if category is None:
        rows = _fetch_departments()
        return {"category": None, "count": len(rows), "categories": [{**row, "parent_id": None} for row in rows]}
    page = _category_page(category)
    listing = page["listing"]       # None on a landing page: no product list, its subcategories only
    rows = []
    for row in page["children"]:
        if row["id"] == category or not row["id"].startswith(category + "_"):
            continue
        rows.append({**row, "parent_id": row["id"].rsplit("_", 1)[0]})
    return {
        "category": (listing or {}).get("category") or {"id": category, "name": _department_name(category), "path": []},
        "products_count": listing["total_count"] if listing else None,
        "count": len(rows),
        "categories": rows,
    }


def _department_name(category):
    """A department's name off the departments list (a landing page names none)."""
    if "_" in category:
        return None
    try:
        return next((row["name"] for row in categories_list(category=None)["categories"] if row["id"] == category), None)
    except WalmartUpstreamError:      # the name is a nicety: the subcategories answer without it
        return None


def categories_list(**data):
    return cached_call("walmart.categories", data, _categories_list, ttl.CATEGORIES_CACHE)


# ---- sellers -------------------------------------------------------------------------

def _fetch_seller_page(seller, page, sort):
    page_answer, record = _record_page(lambda: fetch_seller(seller, reviews_page=page, reviews_sort=sort),
                                       parsers.parse_seller, f"seller {seller}")
    return {"seller": record, "reviews": parsers.parse_seller_reviews(page_answer.data or {})}


def _seller_page(seller, page, sort):
    """One seller page (cached): the seller and page `page` of its reviews.
    The newest-first sort is the page's own, asked without the param."""
    if sort == refs.SELLER_REVIEW_SORTS["newest"]:
        sort = None
    return cached_call("walmart.seller_page", {"seller": seller, "page": page, "sort": sort}, _fetch_seller_page,
                       ttl.SELLER_CACHE)


def sellers_details(seller):
    return dict(_seller_page(seller, 1, None)["seller"])


def sellers_reviews(seller, page, sort):
    found = _seller_page(seller, page, sort)
    record, block = found["seller"], found["reviews"] or {"matching_count": 0, "has_next": False, "reviews": []}
    total = block["matching_count"]
    return {
        "seller": {"id": record["id"], "name": record["name"], "link": record["link"], "rating": record["rating"],
                   "ratings_count": record["ratings_count"]},
        "sort": _SELLER_REVIEW_SORT_NAMES.get(sort, "newest"),
        "reviews": block["reviews"],
        "pagination": {
            "page": page,
            "items_per_page": refs.SELLER_REVIEWS_PAGE_SIZE,
            "total_pages": math.ceil(total / refs.SELLER_REVIEWS_PAGE_SIZE) if total else 0,
            "total_count": total,
            # the site's own pager says whether a page follows: its count can fall short of the
            # pages it serves (708 reviews, and a 72nd page with two more)
            "has_next": block["has_next"],
        },
    }


# ---- stores --------------------------------------------------------------------------

def _stores_search(zip, latitude, longitude, radius):
    stores = parsers.parse_stores(fetch_stores(zip_code=zip, latitude=latitude, longitude=longitude, radius=radius))
    return {
        "zip": zip,
        "latitude": latitude,
        "longitude": longitude,
        "radius_miles": radius,
        "count": len(stores),
        "stores": stores,
    }


def stores_search(**data):
    return cached_call("walmart.stores", data, _stores_search, ttl.STORES_CACHE)


def _stores_details(store):
    page_answer = fetch_store(store)
    record = parsers.parse_store_page(page_answer.data or {})
    if record is None:
        raise WalmartNotFound(f"store {store} not found")
    return record


def stores_details(**data):
    return cached_call("walmart.store", data, _stores_details, ttl.STORES_CACHE)

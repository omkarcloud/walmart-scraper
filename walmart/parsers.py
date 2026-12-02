"""Walmart parsers: the __NEXT_DATA__ of www.walmart.com's pages and the
answers of its JSON calls -> clean dicts for every /walmart/* endpoint.
Pure functions, no I/O.

Fixtures (walmart/fixtures/, captured 2026-12-01 through datacenter and US
residential exits; pages are kept packed, name.html.gz, as the site sent
them; a parser takes the page's __NEXT_DATA__, see fetch.next_data):

  search_coffee_maker.html              /search?q=coffee+maker: 40 organic rows + 12 sponsored, every filter
  search_brand_and_color.html           …&facet=brand:Keurig||color:Red (12 rows, one page)
  search_in_store_several_stacks.html   …&facet=fulfillment_method_in_store:In-store: the result and two more sections
  search_result_split_over_two_stacks.html   the result cut in two (17 + 39 tiles) by a carousel
  search_out_of_stock_rows.html         rows that are out of stock
  search_seller_rows_without_price.html …&facet=seller_id:<code>: rows without a price
  search_no_result.html                 a nonsense word: one empty stack
  search_past_end.html                  page 11: no stack at all
  category_computers.html               /browse/3944_1089430 (20 child categories)
  category_not_found.html               /browse/9999999_8888888: an empty result, no category
  category_past_end.html                page 12
  deals.html, deals_one_row.html        /shop/deals (60 rows a page; 37 departments)
  seller_products_10541.html            /seller/10541/cp/shopall (1,260 items)
  seller_products_past_end.html         page 2 of a seller with 28 items
  product_12516374178_variants.html     a Walmart-sold product with five colours
  product_19360562631_marketplace_seller.html
  product_21454107471_no_reviews_price_in_cart.html   "See price in cart", no reviews
  product_10450114_grocery.html         milk: unit price, nutrition, ingredients, store aisle
  product_1736740710_out_of_stock.html
  product_5253661825_two_variant_kinds.html   colour x size
  product_1659153148_book.html          no UPC, no model
  product_not_found_404.html            HTTP 404, errors and no product
  product_not_found_410.html            HTTP 410, the site's /404 page
  product_not_found_empty_shell.html    HTTP 404, a product object without an item id
  reviews_12516374178_page_2.html, reviews_none.html, reviews_not_found.html, reviews_past_end.html
  offers_12516374178.json (9 sellers), offers_single_seller.json, offers_not_found.json
  suggestions_coff.json, suggestions_no_result.json
  seller_101077439.html, seller_0_walmart.html, seller_not_found.html (HTTP 404)
  seller_reviews_last_page.html, seller_reviews_past_end.html, seller_reviews_unknown_sort.html
  store_5260.html, store_not_found.html
  stores_search_72712.json, stores_search_bad_zip.json, stores_search_radius_error.json
  refused_hold_tight_429.html, refused_robot_or_human.html   the two refusals (fetch.read_page)

Units and forms: prices are US dollars as numbers; a review date is
M/D/YYYY and comes out as YYYY-MM-DD; delivery times are UTC; a store's
hours are local clock times; descriptions arrive as HTML and leave as text.
"""
import json
import re
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from scraper_utils.dates import epoch_utc, iso_date, iso_utc
from scraper_utils.text import clean, html_to_text, plain, text_list
from scraper_utils.values import amount, as_dict, as_list, bool_or_none, g, number, rating as _rating, to_int

from walmart import refs

CURRENCY = "USD"

_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def next_data(html):
    """The __NEXT_DATA__ JSON of a page's HTML, or None when it has none
    (the "Robot or human?" page) or it is not an object."""
    match = _NEXT_DATA_RE.search(html or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# ---- small value helpers -------------------------------------------------------------

def _text(value):
    """HTML or plain text -> readable plain text; '' -> None."""
    if not isinstance(value, str) or not value.strip():
        return None
    if "<" in value and ">" in value:
        return html_to_text(value)
    return clean(value)


def _name(value):
    """A product or seller name: a few sellers put markup in theirs."""
    if isinstance(value, str) and "<" in value and ">" in value:
        return plain(value)
    return clean(value)


_NO_VALUE = {"n/a", "na", "none", "null", "not applicable", "-"}


def _release_date(value):
    """A pre-order's release date: a product page writes it in epoch
    milliseconds ('1822348800000' -> '2027-10-01'), a tile sometimes as a date."""
    text = str(value).strip() if value is not None else ""
    if text.isdigit():
        stamp = epoch_utc(int(text) // 1000 if len(text) > 11 else int(text))
        return stamp[:10] if stamp else None
    return iso_date(text) if text else None


def _money(value):
    """A price as the site writes it (59, '59.00', {'price': 59}) -> a number; 0, '' and junk -> None."""
    if isinstance(value, dict):
        value = value.get("price") if "price" in value else value.get("amount")
    if isinstance(value, str):
        value = value.replace("$", "").replace(",", "").strip()
    out = amount(value)
    return out if out else None


def _fee(value):
    """Like _money, but 0 stays 0 (a free delivery is a price of 0)."""
    if isinstance(value, dict):
        value = value.get("price")
    out = amount(value)
    return out if out is not None else None


def _code(value):
    """'IN_STOCK' / 'Pre-Owned' -> 'in_stock' / 'pre_owned'; '' -> None."""
    if not isinstance(value, str) or not value.strip():
        return None
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_") or None


def _image(link):
    """An image link without the resize params the page adds (?odnHeight=180…)."""
    link = refs.absolute(link) if isinstance(link, str) else None
    return refs.without_query(link) if link else None


def _link(path):
    """A site-relative or full link -> a full one, without tracking params."""
    return refs.without_query(refs.absolute(path)) if isinstance(path, str) and path else None


def _clock(value):
    """'06:00' / '06.00.00' -> '06:00'; junk -> None."""
    match = re.match(r"^(\d{1,2})[:.](\d{2})", value) if isinstance(value, str) else None
    return f"{int(match.group(1)):02d}:{match.group(2)}" if match else None


def _names(pairs):
    """[{name, value}] -> the same, cleaned; rows without both are dropped."""
    out = []
    for row in as_list(pairs):
        name, value = clean(g(row, "name")), _text(g(row, "value"))
        if name and value:
            out.append({"name": name, "value": value})
    return out


def _condition(code_block):
    """{code, groupCode, text, groupText} -> ('restored', 'Restored: Like New')."""
    block = as_dict(code_block)
    name = refs.CONDITION_NAMES.get(to_int(block.get("groupCode")))
    return name, clean(block.get("text")) or clean(block.get("groupText"))


# ---- the store an answer was made for ------------------------------------------------

def parse_location(location):
    """The store and place the site answered for (a visitor it cannot place
    gets Sacramento CA 95829, store 3081)."""
    loc = as_dict(location)
    store = loc.get("storeId") or g(loc, "storeIds", 0) or g(loc, "pickupLocation", "storeId")
    if not (loc.get("postalCode") or store):
        return None
    return {
        "store_id": str(store) if store else None,
        "zip": clean(loc.get("postalCode")),
        "city": clean(loc.get("city")),
        "state": clean(loc.get("stateOrProvinceCode")),
    }


# ---- listing rows (search, category, deals, seller products) -------------------------

def _badge_text(member):
    words = [clean(part.get("value")) for part in as_list(g(member, "content"))
             if isinstance(part, dict) and part.get("type") == "TEXT"]
    icons = [clean(part.get("contDesc")) for part in as_list(g(member, "content"))
             if isinstance(part, dict) and part.get("type") == "ICON"]
    return " ".join(w for w in words + icons if w) or None


def _row_badges(item):
    """A row's badge groups -> (flags, fulfillment notes, stock note,
    condition note, member note). The groups are named by their place on
    the tile: `flags` (Rollback, Best seller), Module5 (shipping / pickup /
    delivery lines), Module6 (Only 3 left), Module7 (Restored: Like New),
    Module4 (Save with Walmart plus)."""
    flags, fulfillment, stock, condition, member = [], [], None, None, None
    for group in as_list(g(item, "badges", "groupsV2")) or as_list(item.get("groupsV2")):
        name = g(group, "name") or ""
        for part in as_list(g(group, "members")):
            text = _badge_text(part)
            if not text:
                continue
            if name == "flags":
                flags.append(text)
            elif name.endswith("Module5"):
                fulfillment.append(text)
            elif name.endswith("Module6"):
                stock = stock or text
            elif name.endswith("Module7"):
                condition = condition or text
            elif name.endswith("Module4"):
                member = member or text
            else:
                flags.append(text)
    for flag in as_list(g(item, "badges", "flags")):
        text = clean(g(flag, "text"))
        if text and text not in flags:
            flags.append(text)
    flag = clean(item.get("flag"))
    if flag and flag not in flags:
        flags.insert(0, flag)
    return flags, fulfillment, stock, condition, member


def _row_prices(item):
    """A row's price lines -> the pricing fields. A row without a price
    (the site prints none, or keeps it for the cart) has them all null."""
    info = as_dict(item.get("priceInfo"))
    lines = {}
    for line in as_list(g(info, "priceDetails", "priceLines")):
        for value in as_list(g(line, "values")):
            lines[(g(line, "lineType"), g(value, "key"))] = g(value, "value")
    price = (_money(item.get("price")) or _money(lines.get(("CURRENT_PRICE", "PRICE")))
             or _money(lines.get(("DISCOUNTED_PRICE", "PRICE"))) or _money(info.get("currentPrice"))
             or _money(info.get("linePrice")) or _money(info.get("itemPrice")))
    low = _money(lines.get(("OPTIONS_RANGE", "LOW_PRICE"))) or _money(lines.get(("OPTIONS", "LOW_PRICE")))
    high = _money(lines.get(("OPTIONS_RANGE", "HIGH_PRICE")))
    was = _money(lines.get(("COMPARISON", "WAS_PRICE"))) or _money(info.get("wasPrice")) or _money(info.get("listPrice"))
    return {
        "price": price,
        "was_price": was,
        "price_range": {"min": low, "max": high} if (low or high) else None,
        "unit_price": clean(lines.get(("UNIT_PRICE", "UNIT_PRICE"))) or clean(info.get("unitPrice") if isinstance(info.get("unitPrice"), str) else None),
        "shipping_price": _money(lines.get(("SHIPPING", "PRICE"))) or _money(info.get("shipPrice")),
        "subscription_price": _money(lines.get(("SUBSCRIPTION_DUAL_PRICE", "DUAL_PRICE"))),
        "currency": CURRENCY,
    }


def _row_variants(item):
    out = []
    for option in as_list(item.get("variantList")):
        name = clean(g(option, "name"))
        if not name or name.lower() in _NO_VALUE:
            continue
        out.append({
            "id": clean(g(option, "usItemId")),
            "product_id": clean(g(option, "productId")),
            "name": name,
            "link": _link(g(option, "canonicalUrl")),
            "image": _image(g(option, "image")),
            "swatch_image": _image(g(option, "swatchImageUrl")),
        })
    return out


def _row_fulfillment(item):
    out = []
    for way in as_list(item.get("fulfillmentSummary")):
        kind = _code(g(way, "fulfillment"))
        if not kind:
            continue
        store = clean(g(way, "storeId"))
        out.append({
            "type": kind,
            "store_id": store if store and store != "0" else None,
            "arrives_by": iso_utc(g(way, "deliveryDate")),
            "methods": [m for m in (_code(x) for x in as_list(g(way, "fulfillmentMethods"))) if m],
        })
    return out


_FULFILLED_FROM = {"FC": "fulfillment_center", "STORE": "store", "MARKETPLACE": "marketplace_seller"}


def _promotion(promo):
    """A buy-more-save-more offer on a tile -> {type, min_quantity, discount}."""
    promo = as_dict(promo)
    kind = _code(promo.get("type"))
    if not kind:
        return None
    return {"type": kind, "min_quantity": to_int(promo.get("min")), "discount": number(promo.get("awardValue"))}


def parse_row(item, position=None):
    """One product tile of a listing -> a row. None for a placeholder (an
    ad slot) and for anything without an item id."""
    if not isinstance(item, dict):
        return None
    item_id = clean(item.get("usItemId"))
    if not item_id:
        return None
    flags, fulfillment_notes, stock_note, condition_note, member_note = _row_badges(item)
    condition, _ = _condition(item.get("conditionV2"))
    availability = _code(g(item, "availabilityStatusV2", "value") or item.get("availabilityStatus"))
    category_id = refs.category_id_of(g(item, "category", "categoryPathId"))
    path = [p for p in (clean(x) for x in (g(item, "category", "categoryPath") or "").split("/")) if p and p != "Home Page"]
    seller_id = clean(str(item["catalogSellerId"])) if item.get("catalogSellerId") is not None else None
    seller_name = clean(item.get("sellerName"))
    release = g(item, "preOrder", "releaseDate") or g(item, "preOrder", "streetDate")
    link = _link(item.get("canonicalUrl")) or refs.product_link(item_id)
    product_id = clean(item.get("id"))
    return {
        "position": position,
        "id": item_id,
        "product_id": product_id if product_id != item_id else None,
        "name": _name(item.get("name")),
        "link": link,
        "image": _image(item.get("image") or g(item, "imageInfo", "thumbnailUrl")),
        "brand": clean(item.get("brand")),
        "product_type": clean(item.get("catalogProductType")),
        "short_description": _text(item.get("shortDescription") or item.get("description")),
        "condition": condition,
        "condition_note": condition_note,
        "other_conditions_from": _money(g(item, "conditionPriceRange", "minPriceDisplay")),
        **_row_prices(item),
        "rating": _rating(item.get("averageRating") or g(item, "rating", "averageRating")),
        "reviews_count": to_int(item.get("numberOfReviews") if item.get("numberOfReviews") is not None
                                else g(item, "rating", "numberOfReviews")),
        "availability": availability,
        "is_in_stock": availability == "in_stock" if availability else None,
        "stock_note": stock_note,
        "is_sponsored": bool(item.get("isSponsoredFlag") or item.get("sponsoredProduct")),
        "has_variants": (item.get("classType") or item.get("type")) == "VARIANT" if (item.get("classType") or item.get("type")) else None,
        "variant_kind": clean(g(item, "variantCriteria", 0, "name")),
        "sales_unit": _code(item.get("salesUnit") or item.get("salesUnitType")),
        "fulfilled_from": _FULFILLED_FROM.get(item.get("fulfillmentType"), _code(item.get("fulfillmentType"))),
        "promotion": _promotion(item.get("promoDiscount")),
        "is_pre_order": bool_or_none(g(item, "preOrder", "isPreOrder")),
        "release_date": _release_date(release),
        "flags": flags,
        "fulfillment_notes": fulfillment_notes,
        "membership_note": member_note,
        "other_offers_count": to_int(item.get("additionalOfferCount")),
        "store_aisle": clean(item.get("productLocationDisplayValue") or g(item, "productLocation", 0, "displayValue")),
        "seller": {
            "id": seller_id,
            "code": clean(item.get("sellerId")),
            "name": seller_name,
            "link": refs.seller_link(seller_id) if seller_id and seller_id != refs.WALMART_SELLER_ID else None,
        } if (seller_name or item.get("sellerId")) else None,
        "category": {"id": category_id, "path": path, "link": refs.category_link(category_id)} if (category_id or path) else None,
        "fulfillment": _row_fulfillment(item),
        "variants": _row_variants(item),
    }


def parse_rows(items):
    """The tiles of one stack -> rows, numbered from 1 in page order."""
    rows = []
    for item in as_list(items):
        row = parse_row(item, len(rows) + 1)
        if row:
            rows.append(row)
    return rows


# ---- a listing page -------------------------------------------------------------------

def _initial(data):
    return as_dict(g(data, "props", "pageProps", "initialData"))


def _modules(initial):
    return [m for m in as_list(g(initial, "contentLayout", "modules")) if isinstance(m, dict)]


def listing_result(data):
    """The search-result object of a listing page, wherever the page keeps
    it: `searchResult` on a search / category / deals page, the ItemStack
    module of a seller's page. {} when the page has none."""
    initial = _initial(data)
    result = as_dict(initial.get("searchResult"))
    if result.get("itemStacks") is not None or result.get("aggregatedCount") is not None:
        return result
    for module in _modules(initial):
        if module.get("type") == "ItemStack":
            inner = as_dict(g(module, "configs", "itemStacks"))
            if inner:
                return inner
    return result


def _facet_value(value):
    token = clean(str(value.get("id"))) if value.get("id") not in (None, "") else clean(value.get("name"))
    name = clean(value.get("name")) or clean(value.get("title"))
    if not token or not name or name.lower() in _NO_VALUE:
        return None
    return {
        "value": token,
        "name": name,
        "is_selected": bool(value.get("isSelected")),
    }


def _toggle_pair(url, kind):
    """The (facet, value) a toggle's link adds: 'facet=fulfillment_speed%3ATomorrow&query=…'.
    The link repeats the filters already set, so the pair is the one named
    like the toggle itself."""
    raw = parse_qs(url or "").get("facet", [None])[0]
    if not raw:
        return None
    pairs = [part.partition(":") for part in unquote(raw).split("||") if ":" in part]
    for name, _, value in pairs:
        if name == kind and value:
            return name, value
    return None


def _sendable(kind, values):
    """A filter's values as a caller sends them (refs.param_value); a value
    the param does not take is left out."""
    out = []
    for value in values:
        sent = refs.param_value(kind, value["value"])
        if sent is not None:
            out.append({**value, "value": sent})
    return out


def parse_filters(data):
    """Every filter the result page offers, with the values it takes. `param`
    names the request param that sets it, and each value is what that param
    takes; the filters whose `param` is "filter" go into `filter` as
    facet:value."""
    out, seen = [], set()
    for module in _modules(_initial(data)):
        configs = as_dict(module.get("configs"))
        if "allSortAndFilterFacets" not in configs:
            continue
        for facet in as_list(configs.get("allSortAndFilterFacets")):
            kind = clean(g(facet, "type"))
            if not kind or kind in refs.HIDDEN_FACETS or kind in seen:
                continue
            seen.add(kind)
            values = _sendable(kind, [v for v in (_facet_value(x) for x in as_list(g(facet, "values")) if isinstance(x, dict)) if v])
            low, high = number(g(facet, "min")), number(g(facet, "max"))
            if not values and low is None and high is None:
                continue
            out.append({
                "facet": kind,
                "name": clean(g(facet, "title")) or clean(g(facet, "name")),
                "param": refs.NAMED_FACETS.get(kind, "filter"),
                "min": low,
                "max": high,
                "values": values,
            })
        for facet in as_list(configs.get("topNavFacets")):
            kind = clean(g(facet, "type"))
            if not kind or kind in seen or kind in refs.HIDDEN_FACETS:
                continue
            values = [v for v in (_facet_value(x) for x in as_list(g(facet, "values")) if isinstance(x, dict)) if v]
            pair = _toggle_pair(g(facet, "url"), kind)
            if not values and pair:        # a toggle: its one value is in its link
                values = [{"value": pair[1], "name": clean(g(facet, "title")) or pair[1],
                           "is_selected": bool(g(facet, "isSelected"))}]
            values = _sendable(kind, values)
            if not values:
                continue
            seen.add(kind)
            out.append({
                "facet": kind,
                "name": clean(g(facet, "title")) or clean(g(facet, "name")),
                "param": refs.NAMED_FACETS.get(kind, "filter"),
                "min": None,
                "max": None,
                "values": values,
            })
    return out


def parse_categories(data):
    """The categories a result page offers to narrow to (its Departments
    filter): the children of the category on a category page, the top
    departments on the deals page."""
    out = []
    for module in _modules(_initial(data)):
        for facet in as_list(g(module, "configs", "allSortAndFilterFacets")):
            if g(facet, "type") != "cat_id":
                continue
            for value in as_list(g(facet, "values")):
                category_id = clean(g(value, "id"))
                name = clean(g(value, "name")) or clean(g(value, "title"))
                if not category_id or not name or not refs.CATEGORY_RE.match(category_id):
                    continue
                out.append({
                    "id": category_id,
                    "name": name,
                    "link": _link(g(value, "baseSeoURL")) or refs.category_link(category_id),
                    "level": len(category_id.split("_")),
                })
    return out


# a link's text that names no category: the section's name is used instead
_GENERIC_LINK = re.compile(r"^(shop all|shop now|see all|view all|learn more|none)\b", re.I)


def is_landing_page(data):
    """True for a landing page (/cp/...): the site shows some departments so
    (Toys 4171, Cell Phones 1105910, Auto & Tires 91083, 2026-12-01), with
    carousels and links to its subcategories and no product list; its
    /browse/ address leads there, with any page or filter."""
    props = g(data, "props", "pageProps")
    return isinstance(g(props, "initialTempoData"), dict) and not g(props, "initialData")


def parse_landing_categories(data, category):
    """The subcategories of `category` a landing page links to (the link
    module of its side), in the page's order: [{id, name, link, level}]. A
    link that reads "Shop All" is named by its section."""
    out, seen = [], set()
    for module in _modules(g(data, "props", "pageProps", "initialTempoData")):
        for section in as_list(g(module, "configs", "categoriesData")):
            for entry in as_list(g(section, "subcategories")):
                link = g(entry, "subCategoryLink")
                category_id = refs.category_in_link(g(link, "clickThrough", "value"))
                if not category_id or not category_id.startswith(category + "_") or category_id in seen:
                    continue
                name = clean(g(link, "linkText")) or clean(g(link, "title"))
                if not name or _GENERIC_LINK.match(name):
                    name = clean(g(section, "name"))
                if name:
                    seen.add(category_id)
                    out.append({"id": category_id, "name": name, "link": refs.category_link(category_id),
                                "level": len(category_id.split("_"))})
    return out


def _breadcrumbs(result):
    out = []
    for crumb in as_list(result.get("breadCrumb")):
        category_id = clean(g(crumb, "id"))
        name = clean(g(crumb, "name"))
        if category_id and name:
            out.append({"id": category_id, "name": name, "link": refs.category_link(category_id)})
    return out


def _backend_store(result):
    """The store the search backend used, from the debug link the page
    carries (`stores=3081&zipcode=95829&city=Sacramento…`)."""
    link = g(result, "debug", "sisUrl")
    if not isinstance(link, str) or "?" not in link:
        return None
    query = parse_qs(urlparse(link).query)
    store = (query.get("stores") or [None])[0]
    if not store:
        return None
    return {
        "store_id": store.split(",")[0],
        "zip": (query.get("zipcode") or [None])[0],
        "city": (query.get("city") or [None])[0],
        "state": (query.get("stateOrProvinceCode") or [None])[0],
    }


def _stack_key(stack):
    meta = as_dict(stack.get("meta"))
    return (meta.get("stackName"), meta.get("subType"), meta.get("title") or stack.get("title"))


def _listing_location(initial, result):
    """The store a listing was made for: the page's own location, or the
    one its search backend names when the two differ."""
    shown = parse_location(g(initial, "pageMetadata", "location"))
    backend = _backend_store(result)
    if backend and (not shown or backend["store_id"] != shown["store_id"]):
        return backend
    return shown or backend


def parse_listing(data):
    """A search / category / deals / seller-products page -> its rows and
    everything around them. `products` are the rows of the page's own
    result (the first stack); the sections the site adds beside it ("Top
    deals", "Other options to consider") come in `more_sections`. A page
    past the end, and a search without a match, have no rows."""
    initial = _initial(data)
    result = listing_result(data)
    stacks = [s for s in as_list(result.get("itemStacks")) if isinstance(s, dict)]
    # The page's own result is its first stack. The site sometimes cuts it in
    # two with a carousel in between ("4 stars and above"): the parts carry
    # the same stack name and title, and are read as one list.
    own = [s for s in stacks if _stack_key(s) == _stack_key(stacks[0])] if stacks else []
    products = parse_rows([item for stack in own for item in as_list(stack.get("items"))])
    sections = []
    for stack in stacks:
        if any(stack is part for part in own):
            continue
        rows = parse_rows(stack.get("items"))
        if rows:
            sections.append({"title": clean(g(stack, "meta", "title")) or clean(stack.get("title")), "products": rows})
    meta = as_dict(stacks[0].get("meta")) if stacks else {}
    variables = as_dict(g(data, "props", "pageProps", "initialSearchQueryVariables"))
    total = to_int(result.get("aggregatedCount"))
    if not total and meta.get("totalItemCount"):
        total = to_int(meta.get("totalItemCount"))
    related = []
    for row in as_list(result.get("relatedSearch")):
        title = clean(g(row, "title"))
        if title:
            related.append({"query": title, "image": _image(g(row, "imageUrl"))})
    corrected = clean(g(result, "spelling", "correctedTerm"))
    category = None
    crumbs = _breadcrumbs(result)
    cat_id = clean(g(result, "catInfo", "catId"))
    cat_name = clean(g(result, "catInfo", "name"))
    if crumbs:
        category = {"id": crumbs[-1]["id"], "name": crumbs[-1]["name"], "path": crumbs}
    elif cat_id and cat_id != "0" and refs.CATEGORY_RE.match(cat_id):
        category = {"id": cat_id, "name": cat_name, "path": []}
    return {
        "title": clean(result.get("title")) or clean(meta.get("title")) or clean(g(initial, "seoMetaData", "h1")),
        "query": clean(variables.get("query")) or clean(meta.get("query")),
        "corrected_query": corrected,
        "category": category,
        "total_count": total or 0,
        "site_last_page": to_int(g(result, "paginationV2", "maxPage")),
        "products": products,
        "more_sections": sections,
        "filters": parse_filters(data),
        "related_searches": related,
        "location": _listing_location(initial, result),
    }


def has_listing(data):
    """True when the page is a listing at all (a search with no match still
    is; a page of another kind, or a category that does not exist, is not)."""
    result = listing_result(data)
    return bool(as_list(result.get("itemStacks"))) or bool(to_int(result.get("aggregatedCount")))


# ---- reviews --------------------------------------------------------------------------

def _review_media(review):
    out = []
    for media in as_list(g(review, "media")) + as_list(g(review, "photos")):
        link = _image(g(media, "normalUrl") or g(media, "url") or g(media, "sizes", "normal", "url"))
        if not link:
            continue
        out.append({
            "type": _code(g(media, "mediaType")) or "image",
            "link": link,
            "thumbnail": refs.absolute(g(media, "thumbnailUrl")),
            "caption": clean(g(media, "caption")),
        })
    return out


def _reviewed_item(review):
    """The variant a review was written for; None when the review names
    none (a product without variants: the review is of the product itself)."""
    item = {
        "id": clean(review.get("itemId")),
        "name": clean(review.get("itemName")),
        "link": refs.product_link(clean(review.get("itemId"))),
        "image": _image(review.get("itemImageUrl")),
        "options": _names(review.get("features")),
        "condition": clean(review.get("condition")),
    }
    return item if any(item.values()) else None


def parse_review(review):
    """One product review -> a row; None without an id or any content."""
    if not isinstance(review, dict):
        return None
    review_id = clean(str(review["reviewId"])) if review.get("reviewId") else None
    if not review_id:
        return None
    badges = [clean(g(b, "glassBadge", "text")) or clean(g(b, "id")) for b in as_list(review.get("badges"))]
    badge_ids = {g(b, "id") for b in as_list(review.get("badges")) if isinstance(b, dict)}
    author_badges = {}
    for badge in as_list(review.get("userBadges")):
        key, value = _code(g(badge, "badgeId")), g(badge, "badgeValue")
        if key:
            author_badges[key] = value
    replies = []
    for reply in as_list(review.get("clientResponses")):
        text = _text(g(reply, "response"))
        if text:
            replies.append({"from": clean(g(reply, "department")) or clean(g(reply, "name")),
                            "text": text, "date": iso_date(g(reply, "date"))})
    seller_id = clean(str(review["sellerId"])) if review.get("sellerId") not in (None, "") else None
    return {
        "id": review_id,
        "title": clean(review.get("reviewTitle")),
        "text": _text(review.get("reviewText")),
        "rating": to_int(review.get("rating")),
        "date": iso_date(review.get("reviewSubmissionTime")),
        "is_verified_purchase": "VerifiedPurchaser" in badge_ids,
        "is_recommended": bool_or_none(review.get("recommended")),
        "helpful_count": to_int(review.get("positiveFeedback")),
        "not_helpful_count": to_int(review.get("negativeFeedback")),
        "badges": [b for b in badges if b],
        "author": {
            "name": clean(review.get("userNickname")),
            "location": clean(review.get("userLocation")),
            "is_top_reviewer": "top_reviewer" in author_badges,
            "reviews_count": to_int(author_badges.get("review_count")),
        },
        "product": _reviewed_item(review),
        "seller": {"id": seller_id, "name": clean(review.get("sellerName"))} if (seller_id or review.get("sellerName")) else None,
        "fulfilled_by": clean(review.get("fulfilledBy")),
        "source": clean(review.get("externalSource")) or clean(review.get("syndicationSource")),
        "language": clean(review.get("originalLanguage")),
        "aspects": [{"id": str(a["id"]), "sentiment": _code(g(a, "polarity"))}
                    for a in as_list(review.get("reviewAspects")) if isinstance(a, dict) and a.get("id") is not None],
        "media": _review_media(review),
        "replies": replies,
    }


def _star_counts(block, with_text=True):
    """ratingValueFiveCount … ratingValueOneCount -> [{stars, count}], five
    stars first; [] when the block has none of them. A product's block
    also counts the reviews that carry a text, per star."""
    rows = []
    for stars, word in ((5, "Five"), (4, "Four"), (3, "Three"), (2, "Two"), (1, "One")):
        row = {"stars": stars, "count": to_int(block.get(f"ratingValue{word}Count"))}
        if with_text:
            row["with_text_count"] = to_int(block.get(f"reviewsWithTextRating{word}Count"))
        rows.append(row)
    return rows if any(row["count"] is not None for row in rows) else []


def _customer_media(rows):
    out = []
    for media in as_list(rows):
        link = _image(g(media, "normalUrl"))
        if link:
            out.append({"type": _code(g(media, "mediaType")) or "image", "link": link,
                        "thumbnail": refs.absolute(g(media, "thumbnailUrl")), "rating": to_int(g(media, "rating"))})
    return out


def parse_rating_summary(reviews):
    """The rating block a product / reviews page carries -> one summary."""
    block = as_dict(reviews)
    counts = _star_counts(block)
    aspects = []
    for aspect in as_list(block.get("aspects")):
        name = clean(g(aspect, "name"))
        if name and g(aspect, "id") is not None:
            aspects.append({"id": str(aspect["id"]), "name": name, "mentions_count": to_int(g(aspect, "snippetCount"))})
    points = []
    for point in as_list(g(block, "bulletReviewSummary", "bulletSummaryAspects")):
        text = clean(g(point, "aspectSummary"))
        if text:
            points.append({"aspect_id": clean(str(g(point, "aspectId", default="")) or None),
                           "title": clean(g(point, "aspectPillText")),
                           "sentiment": _code(g(point, "aspectPolarity")), "text": text})
    features = []
    for feature in as_list(block.get("reviewFeatures")):
        name = clean(g(feature, "name"))
        if name:
            features.append({"id": clean(str(g(feature, "id", default="")) or None), "name": name,
                             "score": number(g(feature, "actualValue")), "sentiment": _code(g(feature, "aspectPolarity"))})
    return {
        "rating": _rating(block.get("averageOverallRating")),
        "ratings_count": to_int(block.get("totalReviewCount")),
        "reviews_with_text_count": to_int(block.get("reviewsWithTextCount")),
        "media_count": to_int(block.get("totalMediaCount")),
        "recommended_percent": to_int(block.get("recommendedPercentage")) or None,
        "rating_counts": counts,
        "aspects": aspects,
        "feature_scores": features,
        "summary_points": points,
        "customer_media": _customer_media(block.get("topProductMedia")),
        "top_positive_review": parse_review(block.get("topPositiveReview")),
        "top_negative_review": parse_review(block.get("topNegativeReview")),
    }


def reviews_block(data):
    return as_dict(g(_initial(data), "data", "reviews"))


def parse_reviews(data):
    """A /reviews/product page -> {product, summary, reviews, matching_count}.
    None when the page names no product (an unknown item id)."""
    inner = as_dict(g(_initial(data), "data"))
    product = as_dict(inner.get("product"))
    block = as_dict(inner.get("reviews"))
    if not product:
        return None
    item_id = clean(g(product, "usItemId")) or None
    link = _link(g(product, "canonicalUrl"))
    if not item_id and link:
        item_id = link.rstrip("/").rsplit("/", 1)[-1]
    return {
        "product": {
            "id": item_id,
            "name": clean(product.get("name")),
            "link": link,
            "image": _image(g(product, "imageInfo", "thumbnailUrl")),
        },
        "summary": parse_rating_summary(block),
        "sort": clean(block.get("activeSort")),
        "matching_count": to_int(block.get("filteredReviewsCount")) or 0,
        "pageable_count": to_int(g(block, "pagination", "total")) or 0,
        "reviews": [r for r in (parse_review(x) for x in as_list(block.get("customerReviews"))) if r],
    }


# ---- a product ------------------------------------------------------------------------

def _price_block(info):
    info = as_dict(info)
    current = as_dict(info.get("currentPrice"))
    unit = as_dict(info.get("unitPrice"))
    low, high = _money(g(info, "priceRange", "minPrice")), _money(g(info, "priceRange", "maxPrice"))
    hidden = g(info, "priceDisplayCodes", "submapType") == "CART"
    return {
        "price": _money(current),
        "was_price": _money(info.get("wasPrice")),
        "list_price": _money(info.get("listPrice")),
        "savings": _money(g(info, "savingsAmount", "amount")),
        "price_range": {"min": low, "max": high} if (low or high) else None,
        "unit_price": {"amount": number(unit.get("price")), "text": clean(unit.get("priceString"))} if unit.get("priceString") else None,
        "shipping_price": _fee(info.get("shipPrice")) if info.get("shipPrice") else None,
        "subscription_price": _money(info.get("subscriptionPrice")),
        "member_early_access_price": _money(info.get("wPlusEarlyAccessPrice")),
        "currency": clean(current.get("currencyUnit")) or CURRENCY,
        "price_note": clean(current.get("priceDisplay")) if hidden else None,
        "is_price_shown_in_cart_only": hidden,
        "is_price_reduced": bool_or_none(info.get("isPriceReduced")),
        "is_rollback": bool_or_none(g(info, "priceDisplayCodes", "rollback")),
        "is_clearance": bool_or_none(g(info, "priceDisplayCodes", "clearance")),
    }


def _fulfillment_options(options):
    out = []
    for option in as_list(options):
        kind = _code(g(option, "type"))
        if not kind:
            continue
        speed = as_dict(option.get("speedDetails"))
        fee = speed.get("fulfillmentPrice")
        availability = _code(option.get("availabilityStatus"))
        out.append({
            "type": kind,
            "availability": availability,
            "is_available": availability == "in_stock" if availability else None,
            "is_free": bool_or_none(speed.get("freeFulfillment")),
            "price": _fee(fee) if fee else None,
            "speed": clean(speed.get("fulfillmentBadge")),
            "arrives_by": iso_utc(speed.get("deliveryDate") or speed.get("maxDeliveryDate") or speed.get("storeDeliveryDate")),
            "order_cutoff": iso_utc(speed.get("orderCutoffTime")),
            "location": clean(option.get("locationText")),
            "available_quantity": to_int(option.get("availableQuantity")),
            "max_order_quantity": to_int(option.get("maxOrderQuantity")),
            "is_low_in_stock": bool_or_none(option.get("isLowInStock")),
        })
    return out


def _return_policy(policy):
    policy = as_dict(policy)
    if not policy or all(policy.get(k) in (None, "") for k in ("returnable", "returnPolicyText", "freeReturns")):
        return None
    days = to_int(g(policy, "returnWindow", "value"))
    return {
        "is_returnable": bool_or_none(policy.get("returnable")),
        "is_free": bool_or_none(policy.get("freeReturns")),
        "window_days": days if g(policy, "returnWindow", "unitType") in ("Day", None) else None,
        "is_returnable_to_store": bool_or_none(policy.get("returnableToStore")),
        "text": clean(policy.get("returnPolicyText")),
    }


def _seller_of(product):
    seller_id = clean(str(product["catalogSellerId"])) if product.get("catalogSellerId") is not None else None
    name = clean(product.get("sellerDisplayName")) or clean(product.get("sellerName"))
    if not (name or product.get("sellerId")):
        return None
    kind = {"INTERNAL": "walmart", "EXTERNAL": "marketplace"}.get(product.get("sellerType"), _code(product.get("sellerType")))
    is_walmart = seller_id == refs.WALMART_SELLER_ID
    return {
        "id": seller_id,
        "code": clean(product.get("sellerId")),
        "name": name,
        "business_name": clean(product.get("sellerName")) if clean(product.get("sellerName")) != name else None,
        "type": kind,
        "link": refs.seller_link(seller_id) if seller_id and not is_walmart else None,
        "logo": _image(product.get("sellerLogoURL")),
        "rating": _rating(product.get("sellerAverageRating")),
        "reviews_count": to_int(product.get("sellerReviewCount")),
        "is_pro_seller": bool_or_none(product.get("hasSellerBadge")),
        "is_fulfilled_by_walmart": bool_or_none(product.get("wfsEnabled")),
    }


def _variant_kinds(product):
    """The option kinds of a product (Actual Color, Clothing Size), each
    with its values."""
    out = []
    for kind in as_list(product.get("variantCriteria")):
        values = []
        for value in as_list(g(kind, "variantList")):
            name = clean(g(value, "name"))
            if not name:
                continue
            values.append({
                "id": clean(g(value, "id")),
                "name": name,
                "is_available": g(value, "availabilityStatus") == "AVAILABLE" if g(value, "availabilityStatus") else None,
                "swatch_image": _image(g(value, "swatchImageUrl")),
                "product_ids": text_list(g(value, "products")),
            })
        name = clean(g(kind, "name"))
        if name and values:
            out.append({"id": clean(g(kind, "id")), "name": name, "values": values})
    return out


def _variants(product, kinds):
    """Every variant of a product: its item id, the option values that make
    it, price and stock."""
    names = {}
    for kind in kinds:
        for value in kind["values"]:
            if value["id"]:
                names[value["id"]] = (kind["name"], value["name"])
    out = []
    for product_id, variant in as_dict(product.get("variantsMap")).items():
        if not isinstance(variant, dict):
            continue
        item_id = clean(variant.get("usItemId"))
        options = [{"name": names[v][0], "value": names[v][1]} for v in as_list(variant.get("variants")) if v in names]
        availability = _code(variant.get("availabilityStatus"))
        prices = _price_block(variant.get("priceInfo"))
        out.append({
            "id": item_id,
            "product_id": clean(variant.get("id")) or product_id,
            "link": _link(variant.get("productUrl")) or refs.product_link(item_id),
            "options": options,
            "price": prices["price"],
            "was_price": prices["was_price"],
            "currency": prices["currency"],
            "availability": availability,
            "is_in_stock": availability == "in_stock" if availability else None,
            "image": _image(g(variant, "imageInfo", "allImages", 0, "url")),
            "is_selected": product_id == product.get("id"),
        })
    return out


def _nutrient(row):
    main = as_dict(g(row, "mainNutrient")) or as_dict(row)
    name = clean(main.get("name"))
    if not name:
        return None
    children = [n for n in (_nutrient(c) for c in as_list(g(row, "childNutrients")) + as_list(main.get("childNutrients"))) if n]
    return {"name": name, "amount": clean(main.get("amount")), "daily_value": clean(main.get("dvp")), "children": children}


def _nutrition(facts):
    facts = as_dict(facts)
    nutrients = []
    for key in ("keyNutrients", "vitaminMinerals"):
        for row in as_list(g(facts, key, "values")) or as_list(g(facts, key, "childNutrients")):
            parsed = _nutrient(row)
            if parsed:
                nutrients.append(parsed)
    calories = clean(g(facts, "calorieInfo", "mainNutrient", "amount"))
    serving = _names(g(facts, "servingInfo", "values"))
    if not (nutrients or calories or serving):
        return None
    return {
        "calories": number(calories) if calories and re.fullmatch(r"[\d.]+", calories) else calories,
        "serving": serving,
        "nutrients": nutrients,
        "disclaimer": _text(g(facts, "additionalDisclaimer", 0, "value") if isinstance(facts.get("additionalDisclaimer"), list)
                            else g(facts, "additionalDisclaimer", "value")),
        "daily_value_note": _text(g(facts, "staticContent", "value")),
    }


def _ingredients(block):
    block = as_dict(block)
    out = {}
    for key, name in (("ingredients", "ingredients"), ("activeIngredients", "active_ingredients"),
                      ("inactiveIngredients", "inactive_ingredients")):
        value = block.get(key)
        if isinstance(value, dict):
            out[name] = _text(value.get("value"))
        elif isinstance(value, list):
            out[name] = "; ".join(v for v in (_text(g(x, "value")) or clean(g(x, "name")) for x in value) if v) or None
        else:
            out[name] = None
    return out if any(out.values()) else None


def _specifications(idml):
    """The specification table, with the note the site prints under a value
    where it has one."""
    notes = {}
    for group in as_list(idml.get("specificationsV2")):
        for row in as_list(g(group, "specificationGroup")):
            name = clean(g(row, "displayName"))
            if name:
                notes[name] = (clean(g(row, "longDescAttrKey")), clean(g(row, "longDescAttrVal")))
    out = []
    for row in as_list(idml.get("specifications")):
        name, value = clean(g(row, "name")), _text(g(row, "value"))
        if name and value:
            about, note = notes.get(name, (None, None))
            out.append({"name": name, "value": value, "about": about, "note": note})
    return out


def _videos(idml):
    out = []
    for video in as_list(idml.get("videos")):
        link = refs.absolute(g(video, "versions", "large") or g(video, "versions", "LARGE") or g(video, "url"))
        if link:
            out.append({"title": clean(g(video, "title")), "link": link, "poster": _image(g(video, "poster"))})
    for video in as_list(idml.get("enrichedInteractiveVideo")):
        resources = as_dict(g(video, "resources"))
        link = refs.absolute(resources.get("high") or resources.get("medium") or resources.get("low"))
        if link:
            out.append({"title": None, "link": link, "poster": _image(resources.get("posterImage"))})
    return out


def _protection_plans(product):
    out = []
    for service in as_list(product.get("addOnServices")):
        for group in as_list(g(service, "groups")):
            for plan in as_list(g(group, "services")):
                name = clean(g(plan, "displayName")) or clean(g(plan, "name"))
                if not name:
                    continue
                out.append({
                    "type": _code(g(service, "serviceType")),
                    "group": clean(g(group, "groupTitle")),
                    "name": name,
                    "price": _money(g(plan, "currentPrice")),
                    "currency": CURRENCY,
                    "item_id": clean(g(plan, "usItemId")),
                })
    return out


def _category(product, seo):
    crumbs = as_list(g(product, "category", "path")) or as_list(g(seo, "breadCrumbs"))
    ids = [p for p in (g(product, "category", "categoryPathId") or "").split(":") if p and p != "0"]
    path = []
    for index, crumb in enumerate(crumbs):
        name = clean(g(crumb, "name"))
        if name:
            category_id = "_".join(ids[:index + 1]) if len(ids) > index else None
            path.append({"id": category_id, "name": name, "link": refs.category_link(category_id)})
    category_id = "_".join(ids) or None
    if not (path or category_id):
        return None
    return {"id": category_id, "name": path[-1]["name"] if path else None, "path": path}


def _brand_link(path):
    """The brand's page as the site links it, query kept: /brand/<slug>/<id>,
    a store brand's /cp/<slug>/<id>, or for a brand without a page every
    product of it (/browse/0?facet=brand:J.+K.+Rowling, where the query is
    the whole link). A bare /browse/0 -> None."""
    link = refs.absolute(path) if isinstance(path, str) else None
    if not link or refs.without_query(link).rstrip("/").endswith("/browse/0") and "facet=" not in link:
        return None
    return link


def _stock_note(product):
    """The stock line the page prints by the price ("Low stock", "Only 3 left")."""
    for group in as_list(g(product, "badges", "groupsV2")):
        for member in as_list(g(group, "members")):
            text = _badge_text(member)
            if text and re.search(r"\bleft\b|stock", text, re.I):
                return text
    return None


def product_of(data):
    """The product object of a product page, or None: an unknown id comes
    back without one, or with a shell that has no item id."""
    product = g(_initial(data), "data", "product")
    if not isinstance(product, dict) or not product.get("usItemId"):
        return None
    return product


def primary_item_id(data):
    """The item id the page of a product's LETTER id names (the page itself
    is a shell without a price); None when it names none."""
    product = g(_initial(data), "data", "product")
    if not isinstance(product, dict):
        return None
    item_id = clean(product.get("usItemId")) or clean(product.get("primaryUsItemId"))
    if not item_id:
        match = re.search(r"/([0-9]{1,14})/?$", (product.get("canonicalUrl") or "").split("?")[0])
        item_id = match.group(1) if match else None
    return item_id if item_id and refs.ITEM_RE.match(item_id) else None


def parse_product(data):
    """A product page -> the full record; None when the page has no product."""
    product = product_of(data)
    if product is None:
        return None
    inner = as_dict(g(_initial(data), "data"))
    idml = as_dict(inner.get("idml"))
    seo = as_dict(inner.get("seoItemMetaData"))
    item_id = clean(product.get("usItemId"))
    condition, condition_text = _condition(product.get("conditionV2"))
    availability = _code(product.get("availabilityStatus"))
    kinds = _variant_kinds(product)
    images = [link for link in (_image(g(i, "url")) for i in as_list(g(product, "imageInfo", "allImages"))) if link]
    release = g(product, "preOrder", "releaseDate")
    other_offer = _money(g(product, "secondaryOfferPrice", "currentPrice"))
    condition_offers = []
    for offer in as_list(product.get("conditionOffers")):
        name, text = _condition(g(offer, "condition"))
        state = _code(g(offer, "availabilityStatus", "value"))
        condition_offers.append({
            "condition": name, "condition_text": text, "price": _money(g(offer, "price")), "currency": CURRENCY,
            "availability": state, "is_in_stock": state == "in_stock" if state else None,
            "note": clean(g(offer, "conditionNotes")),
        })
    genai = as_dict(idml.get("genAiDetails"))
    review_block = as_dict(inner.get("reviews"))
    return {
        "id": item_id,
        "product_id": clean(product.get("id")),
        "group_id": clean(product.get("abstractProductId")),
        "name": _name(product.get("name")),
        "link": _link(product.get("canonicalUrl")) or refs.product_link(item_id),
        "reviews_link": refs.reviews_link(item_id),
        "brand": clean(product.get("brand")),
        "brand_link": _brand_link(seo.get("brandCanonical")),
        "model": clean(product.get("model")),
        "manufacturer_part_number": clean(product.get("manufacturerProductId")),
        "upc": clean(product.get("upc")),
        "product_type": clean(product.get("type")),
        "condition": condition,
        "condition_text": condition_text,
        "short_description": _text(idml.get("shortDescription")) or _text(product.get("shortDescription")),
        "description": _text(idml.get("longDescription")),
        "summary": _text(genai.get("genAiDescriptionBullet")),
        "key_features": [{"title": clean(g(item, "title")), "text": clean(g(item, "description"))}
                         for item in as_list(g(genai, "genAiConciseSummary", "items")) if clean(g(item, "title"))],
        "main_image": _image(g(product, "imageInfo", "thumbnailUrl")) or (images[0] if images else None),
        "images": images,
        "videos": _videos(idml),
        "infographics": [link for link in (_image(g(i, "imageUrl")) for i in as_list(idml.get("infographics"))) if link],
        **_price_block(product.get("priceInfo")),
        "availability": availability,
        "is_in_stock": availability == "in_stock" if availability else None,
        "min_order_quantity": to_int(product.get("orderMinLimit")),
        "max_order_quantity": to_int(product.get("orderLimit")) or None,
        "sales_unit": _code(product.get("salesUnit")),
        "rating": _rating(product.get("averageRating")),
        "reviews_count": to_int(product.get("numberOfReviews")),
        "is_pre_order": bool_or_none(g(product, "preOrder", "isPreOrder")),
        "release_date": _release_date(release),
        "is_snap_eligible": bool_or_none(product.get("snapEligible")),
        "is_subscription_eligible": bool_or_none(product.get("subscriptionEligible")),
        "is_gift_eligible": bool_or_none(product.get("giftingEligibility")),
        "has_protection_plans": bool_or_none(product.get("hasCarePlans")),
        "flags": text_list([g(f, "text") for f in as_list(g(product, "badges", "flags"))]),
        "perks": [p for p in (_code(g(b, "type")) for b in as_list(product.get("trustBadges"))) if p],
        "stock_note": _stock_note(product),
        "is_sold_in_stores": product.get("offerType") == "ONLINE_AND_STORE" if product.get("offerType") else None,
        "store_aisle": clean(g(product, "productLocation", 0, "displayValue")),
        "seller": _seller_of(product),
        "offers_count": to_int(product.get("transactableOfferCount")),
        "other_offers_from": other_offer,
        "condition_offers": condition_offers,
        "fulfillment": _fulfillment_options(product.get("fulfillmentOptions")),
        "fulfillment_notes": text_list([g(label, "message") for label in as_list(product.get("fulfillmentLabel"))]),
        "return_policy": _return_policy(product.get("returnPolicy")),
        "category": _category(product, seo),
        "variant_options": kinds,
        "variants": _variants(product, kinds),
        "highlights": _names(idml.get("productHighlights")),
        "specifications": _specifications(idml),
        "ingredients": _ingredients(idml.get("ingredients")),
        "nutrition": _nutrition(idml.get("nutritionFacts")),
        "directions": _names(idml.get("directions")),
        "indications": _names(idml.get("indications")),
        # the site prints "State Chemical Disclosure: None" for a product without a warning
        "warnings": [w for w in _names(idml.get("warnings")) if w["value"].lower() not in _NO_VALUE],
        "warranty": _text(g(idml, "warranty", "information")),
        "warranty_link": refs.absolute(g(idml, "warranty", "url")),
        "protection_plans": _protection_plans(product),
        "financing_offers": text_list([_text(g(p, "description")) for p in as_list(product.get("promoData"))]),
        "reviews_summary": parse_rating_summary(review_block) if review_block else None,
        "top_reviews": [r for r in (parse_review(x) for x in as_list(review_block.get("customerReviews"))) if r],
        "location": parse_location(product.get("location")),
    }


# ---- offers ---------------------------------------------------------------------------

def parse_offer(offer):
    if not isinstance(offer, dict):
        return None
    seller = _seller_of(offer)
    condition, condition_text = _condition(offer.get("conditionV2"))
    availability = _code(offer.get("availabilityStatus"))
    info = as_dict(offer.get("priceInfo"))
    shipping = as_dict(offer.get("shippingOption"))
    ship_fee = shipping.get("shipPrice")
    return {
        "offer_id": clean(offer.get("offerId")),
        "seller": seller,
        "price": _money(info.get("currentPrice")),
        "was_price": _money(info.get("wasPrice")),
        "unit_price": clean(g(info, "unitPrice", "priceString")),
        "shipping_price": _fee(ship_fee) if ship_fee else None,
        "currency": CURRENCY,
        "condition": condition,
        "condition_text": condition_text,
        "condition_note": clean(offer.get("conditionNotes")),
        "availability": availability,
        "is_in_stock": availability == "in_stock" if availability else None,
        "arrives_by": iso_utc(shipping.get("deliveryDate")),
        "arrives_by_latest": iso_utc(shipping.get("maxDeliveryDate")),
        "is_sold_in_stores": offer.get("offerType") == "ONLINE_AND_STORE" if offer.get("offerType") else None,
        "fulfillment": _fulfillment_options(offer.get("fulfillmentOptions")),
        "return_policy": _return_policy(offer.get("returnPolicy")),
    }


def offers_product(payload):
    """The `product` of an offers answer, or None for an unknown item id."""
    product = g(payload, "data", "product")
    return product if isinstance(product, dict) else None


def parse_offers(payload):
    """Every seller's offer of a product, in the site's order (the buy box first)."""
    product = offers_product(payload) or {}
    return [o for o in (parse_offer(x) for x in as_list(product.get("allOffers"))) if o]


# ---- suggestions ----------------------------------------------------------------------

def parse_suggestions(payload):
    """The search box's answer -> {suggestions, shortcuts}."""
    suggestions = []
    for row in as_list(g(payload, "queries")):
        text = clean(g(row, "displayName"))
        if text:
            suggestions.append({"query": text, "image": _image(g(row, "imageUrl")),
                                "link": f"{refs.SITE}/search?q={quote_plus(text)}"})
    shortcuts = []
    for module in as_list(g(payload, "fns", "navigationModules")):
        for value in as_list(g(module, "values")):
            name = clean(g(value, "displayName"))
            target = g(value, "url")
            if name and isinstance(target, str):
                link = target if target.startswith("http") else f"{refs.SITE}/{target.lstrip('/')}"
                match = re.search(r"/browse/(?:[^?]*/)?([0-9]+(?:_[0-9]+)*)(?:[/?]|$)", link)
                shortcuts.append({"name": name, "link": link, "image": _image(g(value, "image")),
                                  "category_id": match.group(1) if match and match.group(1) != "0" else None})
    return {"suggestions": suggestions, "shortcuts": shortcuts}


# ---- sellers --------------------------------------------------------------------------

def seller_of_page(data):
    """The seller object of a seller page, or None (an unknown id)."""
    seller = g(_initial(data), "seller")
    return seller if isinstance(seller, dict) and (seller.get("catalogSellerId") or seller.get("sellerId")) else None


def _seller_reviews_block(data):
    for module in _modules(_initial(data)):
        block = g(module, "configs", "sellerReviews")
        if isinstance(block, dict):
            return block
    return None


def parse_seller_review(review):
    if not isinstance(review, dict) or not review.get("reviewId"):
        return None
    badge_ids = {g(b, "id") for b in as_list(review.get("badges")) if isinstance(b, dict)}
    return {
        "id": clean(str(review["reviewId"])),
        "title": clean(review.get("reviewTitle")),
        "text": _text(review.get("reviewText")),
        "rating": to_int(review.get("rating")),
        "date": iso_date(review.get("reviewSubmissionTime")),
        "is_verified_purchase": "VerifiedPurchaser" in badge_ids,
        "helpful_count": to_int(review.get("positiveFeedback")),
        "not_helpful_count": to_int(review.get("negativeFeedback")),
        "author": {"name": clean(review.get("userNickname"))},
        "product": {
            "id": clean(review.get("itemId")),
            "name": clean(review.get("itemName")),
            "link": refs.product_link(clean(review.get("itemId"))),
            "image": _image(review.get("itemImageUrl")),
        },
        "fulfilled_by": clean(review.get("fulfilledBy")),
    }


def parse_seller(data):
    """A seller page -> the seller's record; None when the page has no seller."""
    seller = seller_of_page(data)
    if seller is None:
        return None
    seller_id = clean(str(seller.get("catalogSellerId"))) if seller.get("catalogSellerId") is not None else None
    block = _seller_reviews_block(data) or {}
    summary = as_dict(block.get("reviewSummary")) or as_dict(g(seller, "sellerReviews", "reviewSummary"))
    picks = []
    for module in _modules(_initial(data)):
        if module.get("type") == "ItemCarousel":
            rows = parse_rows(g(module, "configs", "productsConfig", "products"))
            if rows:
                picks = rows
                break
    name = clean(seller.get("sellerDisplayName")) or clean(seller.get("sellerName"))
    phone = clean(seller.get("sellerPhone"))
    dial = clean(seller.get("countryCode"))
    address = {
        "line1": clean(seller.get("address1")),
        "city": clean(seller.get("city")),
        "state": clean(seller.get("state")),
        "zip": clean(seller.get("postalCode")),
        "country": clean(seller.get("country")),
    }
    is_walmart = seller_id == refs.WALMART_SELLER_ID
    return {
        "id": seller_id,
        "code": clean(seller.get("sellerId")),
        "name": name,
        "business_name": clean(seller.get("sellerName")),
        "link": refs.seller_link(seller_id),
        "products_link": f"{refs.seller_link(seller_id)}/cp/shopall" if seller_id and not is_walmart else None,
        "type": {"INTERNAL": "walmart", "EXTERNAL": "marketplace"}.get(seller.get("sellerType"), _code(seller.get("sellerType"))),
        "is_active": seller.get("deactivationStatus") == "ACTIVE" if seller.get("deactivationStatus") else None,
        "is_pro_seller": bool_or_none(seller.get("hasSellerBadge")),
        "about": _text(seller.get("sellerAboutUs")),
        "logo": _image(seller.get("sellerLogoURL")),
        "banner": _image(seller.get("sellerBannerURL")),
        "phone": phone,
        "phone_country_code": dial if phone else None,
        "address": address if any(address.values()) else None,
        "rating": _rating(summary.get("averageOverallRating")),
        "ratings_count": to_int(summary.get("totalReviewCount")),
        "reviews_count": to_int(summary.get("reviewsWithTextCount")) if summary.get("reviewsWithTextCount") is not None
        else to_int(str(g(summary, "reviewAndRatingCountAsString", "reviewsWithTextCountAsString") or "").replace(",", "") or None),
        "rating_counts": _star_counts(summary, with_text=False),
        "top_products": picks,
    }


def parse_seller_reviews(data):
    """The reviews block of a seller page -> {matching_count, has_next,
    reviews}; None when the page carries no reviews block (Walmart.com
    itself, or a sort the site does not know)."""
    block = _seller_reviews_block(data)
    if block is None:
        return None
    return {
        "sort": clean(block.get("sort")),
        "matching_count": to_int(block.get("totalCount")) or 0,
        "has_next": bool(g(block, "pageInfo", "nextPageCursor")),
        "reviews": [r for r in (parse_seller_review(x) for x in as_list(block.get("reviews"))) if r],
    }


# ---- stores ---------------------------------------------------------------------------

def _hours(rows):
    out = []
    for row in as_list(rows):
        day = clean(g(row, "day"))
        if not day:
            continue
        closed = bool(g(row, "closed"))
        out.append({"day": day.lower(), "opens": None if closed else _clock(g(row, "start")),
                    "closes": None if closed else _clock(g(row, "end")), "is_closed": closed})
    return out


def _special_hours(rows):
    out = []
    for row in as_list(rows):
        date = iso_date(str(g(row, "date") or "")[:10]) if g(row, "date") else None
        if not date:
            continue
        closed = bool(g(row, "closed"))
        out.append({"name": clean(g(row, "name")), "date": date, "opens": None if closed else _clock(g(row, "start")),
                    "closes": None if closed else _clock(g(row, "end")), "is_closed": closed})
    return sorted(out, key=lambda r: r["date"])


def _services(rows):
    out = []
    for row in as_list(rows):
        name = clean(g(row, "displayName")) or clean(g(row, "name"))
        if not name:
            continue
        out.append({"code": _code(g(row, "name")), "name": name, "phone": clean(g(row, "phone")),
                    "is_open_24_hours": bool_or_none(g(row, "open24Hours")), "hours": _hours(g(row, "operationalHours"))})
    return out


def parse_store(node):
    """One store node (a store page's own, or a row of the store finder) -> a store."""
    if not isinstance(node, dict) or not node.get("id"):
        return None
    store_id = clean(str(node["id"]))
    address = as_dict(node.get("address"))
    distance = number(g(node, "nodeDistance", "value"))
    if distance is None:
        distance = number(node.get("distance"))
    return {
        "id": store_id,
        "name": clean(node.get("displayName")),
        "format": clean(node.get("name")),
        "brand": clean(node.get("storeBrandFormat")),
        "link": refs.store_link(store_id),
        "phone": clean(node.get("phoneNumber")),
        "address": {
            "line1": clean(address.get("addressLineOne")),
            "line2": clean(address.get("addressLineTwo")),
            "city": clean(address.get("city")),
            "state": clean(address.get("state")),
            "zip": clean(address.get("postalCode")),
            "country": clean(address.get("country")),
        },
        "coordinates": {"latitude": number(g(node, "geoPoint", "latitude")), "longitude": number(g(node, "geoPoint", "longitude"))}
        if g(node, "geoPoint", "latitude") is not None else None,
        "distance_miles": distance,
        "is_open_24_hours": bool_or_none(node.get("open24Hours")),
        "hours": _hours(node.get("operationalHours")),
        "special_hours": _special_hours(node.get("tempOperationalHours")),
        "services": _services(node.get("services")),
        "pickup_and_delivery": sorted({c for c in (_code(g(x, "accessPointType")) for x in as_list(node.get("capabilities"))) if c}),
    }


def store_node(data):
    """The store object of a store page, or None (an unknown number)."""
    node = g(_initial(data), "initialDataNodeDetail", "data", "nodeDetail")
    return node if isinstance(node, dict) and node.get("id") else None


def parse_store_page(data):
    """A store page -> the store, its fuel prices and the stores around it."""
    node = store_node(data)
    if node is None:
        return None
    initial = _initial(data)
    store = parse_store(node)
    store.pop("distance_miles", None)
    fuel = []
    for price in as_list(g(initial, "initialDataFuelSubgraph", "data", "storeFuelPrices", "prices")):
        name = clean(g(price, "displayName")) or clean(g(price, "name"))
        if name and number(g(price, "price")) is not None:
            fuel.append({"name": name, "price": number(g(price, "price")), "currency": CURRENCY})
    nearby = []
    for other in as_list(g(initial, "initialDataNearbyNodes", "data", "nearByNodes", "nodes")):
        if not isinstance(other, dict) or str(other.get("id")) == store["id"]:
            continue
        parsed = parse_store(other)
        if parsed:
            nearby.append({key: parsed[key] for key in ("id", "name", "format", "link", "phone", "address", "distance_miles",
                                                         "is_open_24_hours", "hours")})
    store["about"] = _text(g(initial, "initialDataLocalStoreContent", "data", "LocalStoreContent", "copyBlock"))
    store["fuel_prices"] = fuel
    store["fuel_prices_updated_at"] = iso_utc(g(initial, "initialDataFuelSubgraph", "data", "storeFuelPrices", "metadata", "dateCreated")) if fuel else None
    store["nearby_stores"] = nearby
    return store


def parse_stores(payload):
    """The store finder's answer -> the stores, nearest first."""
    return [s for s in (parse_store(x) for x in as_list(g(payload, "data", "nearByNodes", "nodes"))) if s]

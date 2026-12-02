"""Reference resolvers, link builders and the choice tables for /walmart/*.

ONE param per input: `product` accepts an item id OR any walmart.com product
link; `category` a category id OR a category link; `seller` a seller id OR a
seller link; `store` a store number OR a store link. Resolvers raise
ValueError with a user-facing message (RefField turns it into a 400).

Identifier shapes (www.walmart.com, 2026-12-01):
  * item id   the number every product page takes (12516374178, 10450114):
              digits only. Product links carry it last:
                /ip/<slug>/<item id>      /ip/<item id>
                /reviews/product/<item id>
              The letter id of the same product (2ZRAMD27J84J, the
              `product_id` and `group_id` of the answers) is taken too: the
              site answers /ip/<letter id> with a shell that has no price
              but names the item id (`primaryUsItemId`), which api.py then
              opens.
  * category  the ids of the path from the department down, joined by "_":
              3944 (Electronics), 3944_1089430, 3944_1089430_3951. A
              category link ends with it: /browse/<slugs>/<id>. A product
              gives the same path as 0:4044:90548 (leading 0, colons): that
              form is read too.
  * seller    the number of a marketplace seller's page (101077439;
              `seller.id` of a product): /seller/<id>, /global/seller/<id>.
              0 is Walmart.com itself. The 32-character seller code
              (`seller.code`) is what the search filter takes; the seller
              page answers it 404.
  * store     the store number (5260). A store page is
              /store/<number>-<city>-<state>; /store/<number> redirects to it.
"""
import re
from urllib.parse import quote, unquote, urlparse

SITE = "https://www.walmart.com"
HOSTS = ("walmart.com",)

ITEM_RE = re.compile(r"^[0-9]{1,14}$")
PRODUCT_CODE_RE = re.compile(r"^(?=.*[A-Z])[A-Z0-9]{12}$")
CATEGORY_RE = re.compile(r"^[0-9]{1,9}(?:_[0-9]{1,9}){0,7}$")
SELLER_RE = re.compile(r"^[0-9]{1,10}$")
SELLER_CODE_RE = re.compile(r"^[0-9A-F]{32}$")
STORE_RE = re.compile(r"^[0-9]{1,5}$")
ZIP_RE = re.compile(r"^[0-9]{5}$")

WALMART_SELLER_ID = "0"         # Walmart.com's own `seller.id`

# ---- the site's own limits (measured 2026-12-01, notes/config/walmart.md) -------------
LISTING_PAGE_SIZE = 40          # organic rows of a search / category / seller page
DEALS_PAGE_SIZE = 60            # the deals page asks its listing for 60 (`ps=60`)
MAX_LISTING_PAGE = 25           # the highest page number the site itself prints
REVIEWS_PAGE_SIZE = 10          # the reviews page's own size
MAX_REVIEWS_LIMIT = 50          # limit=50 answers 50, limit=51 falls back to 10
MAX_REVIEWS = 10000             # the reviews a filter set can be paged through
SELLER_REVIEWS_PAGE_SIZE = 10   # fixed: reviewsLimit is ignored
MAX_SUGGESTIONS = 40            # num=50 answered 46 rows, num=20 answered 20
MAX_STORES = 50                 # a radius of 100 miles answered 50 stores
MIN_RADIUS, MAX_RADIUS, DEFAULT_RADIUS = 1, 100, 50     # miles; 500 answers SEARCH_RADIUS_BETWEEN_5_AND_100

_PRODUCT_HELP = ("Must be a Walmart item id (12516374178), a product id (2ZRAMD27J84J) or a walmart.com product link "
                 "(https://www.walmart.com/ip/Keurig-K-Express/12516374178).")
_CATEGORY_HELP = ("Must be a category id (3944, 3944_1089430) or a walmart.com category link "
                  "(https://www.walmart.com/browse/electronics/laptops/3944_1089430_3951).")
_SELLER_HELP = ("Must be a seller id: the number in a product's seller.id (101077439) or a walmart.com seller link "
                "(https://www.walmart.com/seller/101077439).")
_STORE_HELP = "Must be a store number (5260) or a walmart.com store link (https://www.walmart.com/store/5260-rogers-ar)."

# public sort name -> the site's `sort` token (the "Sort by" values of a result page)
SORTS = {
    "best_match": "best_match",
    "price_low": "price_low",
    "price_high": "price_high",
    "best_seller": "best_seller",
    "rating_high": "rating_high",
    "new": "new",
}
# the sorts a seller's own products page applies: rating_high and new answer
# the page's default order there (rows not in rating order, the same rows as
# best_match or as each other; sellers 102867086 and 10541, 2026-12-01)
SELLER_PRODUCT_SORTS = {name: SORTS[name] for name in ("best_match", "price_low", "price_high", "best_seller")}
# the sorts the deals page applies in full: its first page by lowest price
# drops most deals (1 row of 1,919 twice, 8 of 410 between $50 and $100, 34
# of 441 in Electronics, against 53 to 67 for the other sorts; page 2 holds
# 49, 2026-12-01)
DEAL_SORTS = {name: token for name, token in SORTS.items() if name != "price_low"}
# public name -> the reviews page's `sort` token (the five its menu offers, and
# submission-asc, which the page takes as well)
REVIEW_SORTS = {
    "relevancy": "relevancy",
    "newest": "submission-desc",
    "oldest": "submission-asc",
    "helpful": "helpful",
    "rating_high": "rating-desc",
    "rating_low": "rating-asc",
}
# public name -> the seller page's `reviewsSort` token (any other value makes
# the page drop its reviews block)
SELLER_REVIEW_SORTS = {
    "newest": "SUBMISSIONTIME_DESC",
    "oldest": "SUBMISSIONTIME_ASC",
    "rating_high": "RATING_DESC",
    "rating_low": "RATING_ASC",
}

# ---- the listing filters: public value -> (facet, the value the site filters on) -----
# The condition filter takes the CODE: the name the site's own link writes
# (…filter_v0:Restored) filters nothing.
CONDITIONS = {"new": "1", "restored": "2", "pre_owned": "3"}
CONDITION_NAMES = {1: "new", 2: "restored", 3: "pre_owned"}
RATINGS = {"4-5": "4 - 5 Stars", "3-3.9": "3 - 3.9 Stars"}
DEAL_TYPES = {
    "rollback": ("special_offers", "Rollback"),
    "clearance": ("special_offers", "Clearance"),
    "reduced_price": ("special_offers", "Reduced Price"),
    "all": ("all_deals", "true"),
}
RETAILERS = {
    "walmart": "Walmart",
    "pro_sellers": "Pro Sellers",
    "fulfilled_by_walmart": "Marketplace Sellers fulfilled by Walmart",
}
# fulfillment_speed (measured 2026-12-01 on a search for "laptop", 52,273 results:
# Today 9, Tomorrow 324, 2 days 808; "Anytime" answered 52,302, the whole
# list, so it is not offered)
DELIVERY = {"today": "Today", "tomorrow": "Tomorrow", "two_days": "2 days"}

FACET_BRAND = "brand"
FACET_CONDITION = "offer_condition_group_codes_filter_v0"
FACET_RATING = "customer_rating_range_facet_new_filter_v0"
FACET_RETAILER = "retailer_type"
FACET_IN_STOCK = "exclude_oos"
FACET_IN_STORE = "fulfillment_method_in_store"
FACET_DELIVERY = "fulfillment_speed"
FACET_SELLER = "seller_id"
IN_STOCK_VALUE = "Show available items only"
IN_STORE_VALUE = "In-store"

# facets that have a param of their own: `filter` refuses them
NAMED_FACETS = {
    FACET_BRAND: "brand", FACET_CONDITION: "condition", FACET_RATING: "rating",
    "special_offers": "deal_type", "all_deals": "deal_type", FACET_RETAILER: "retailer",
    FACET_IN_STOCK: "in_stock", FACET_IN_STORE: "in_store", "fulfillment_method": "in_store",
    FACET_DELIVERY: "delivery", FACET_SELLER: "seller", "preferred_seller_id": "seller",
    "cat_id": "category", "sort": "sort", "price": "min_price / max_price",
}
# facets a result page lists that are not filters a caller picks by value
HIDDEN_FACETS = ("sort", "suggested", "shelf_id")

# What a value of a filter that has a param of its own is sent as:
# {facet: {the site's value: the param's value}}. Brand, category and seller
# take the site's own value; a facet that goes into `filter` does too.
PARAM_VALUES = {
    FACET_CONDITION: {code: name for name, code in CONDITIONS.items()},
    FACET_RATING: {label: name for name, label in RATINGS.items()},
    "special_offers": {value: name for name, (facet, value) in DEAL_TYPES.items() if facet == "special_offers"},
    "all_deals": {value: name for name, (facet, value) in DEAL_TYPES.items() if facet == "all_deals"},
    FACET_RETAILER: {label: name for name, label in RETAILERS.items()},
    FACET_IN_STOCK: {IN_STOCK_VALUE: "true"},
    FACET_IN_STORE: {IN_STORE_VALUE: "true"},
    "fulfillment_method": {IN_STORE_VALUE: "true"},
    FACET_DELIVERY: {label: name for name, label in DELIVERY.items()},
}


def param_value(facet, value):
    """What a caller sends for one value of a result page's filter: the
    site's own value for a filter that goes into `filter` (and for brand,
    category and seller); the param's own value for a filter that has one
    (condition '2' -> 'restored', delivery '2 days' -> 'two_days'); None
    when that param has no such value (delivery 'Anytime')."""
    table = PARAM_VALUES.get(facet)
    if table is None:
        return value
    return table.get(value)


# ---- links ---------------------------------------------------------------------------

def absolute(link):
    """A site-relative link ('/ip/…') as a full one; a full link as it is; '' / None -> None."""
    if not link or not isinstance(link, str):
        return None
    if link.startswith("//"):
        return "https:" + link
    if link.startswith("/"):
        return SITE + link
    return link if link.startswith("http") else None


def without_query(link):
    """The link without its query string and fragment (the tracking params
    a listing row's link carries)."""
    return link.split("?", 1)[0].split("#", 1)[0] if link else None


def product_link(item_id):
    return f"{SITE}/ip/{item_id}" if item_id else None


def reviews_link(item_id):
    return f"{SITE}/reviews/product/{item_id}" if item_id else None


def seller_link(seller_id):
    return f"{SITE}/seller/{seller_id}" if seller_id not in (None, "") else None


def store_link(store_id):
    return f"{SITE}/store/{store_id}" if store_id else None


def category_link(category_id):
    return f"{SITE}/browse/{category_id}" if category_id else None


def search_term(query):
    """The words a search sends the site: a UPC-A (12 digits) or an EAN-13 (13)
    with a valid check digit goes as its 14-digit GTIN, the only form the
    site's search finds a product by ("785123464488" finds nothing,
    "00785123464488" the Cate & Chloe necklace, 2026-12-01)."""
    text = (query or "").strip()
    if text.isdigit() and len(text) in (12, 13) and _gtin_check_digit(text[:-1]) == int(text[-1]):
        return text.zfill(14)
    return query


def _gtin_check_digit(body):
    """GS1's check digit of a code's other digits: weights 3, 1, 3, … from the right."""
    total = sum(int(digit) * (3 if i % 2 == 0 else 1) for i, digit in enumerate(reversed(body)))
    return (10 - total % 10) % 10


_BROWSE_LINK = re.compile(r"/browse/(?:[^?#]*/)?([0-9]+(?:_[0-9]+)*)/?(?:[?#]|$)")


def category_in_link(link):
    """The category id a /browse/ link of the site ends with (relative or
    absolute, any query); None for any other link (a brand page, /cp/, /shop/)."""
    match = _BROWSE_LINK.search(link) if isinstance(link, str) else None
    return match.group(1) if match and CATEGORY_RE.match(match.group(1)) else None


def category_id_of(path_id):
    """A product's category path '0:4044:90548' -> '4044_90548' (the id a
    category page takes); '0' and junk -> None."""
    if not path_id or not isinstance(path_id, str):
        return None
    parts = [p for p in re.split(r"[:_/]", path_id.strip()) if p and p != "0"]
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return "_".join(parts)


# ---- resolvers -----------------------------------------------------------------------

def _link_path(value, hosts=HOSTS):
    """The path of a link to one of `hosts` (with or without the scheme);
    None when the value is not a link; ValueError for another site's link."""
    text = value.strip()
    if not re.match(r"^(https?://|www\.|[a-z0-9.-]*walmart\.com)", text, re.I):
        return None
    parsed = urlparse(text if "://" in text else "https://" + text)
    host = (parsed.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in hosts):
        raise ValueError("Only walmart.com links are accepted.")
    return unquote(parsed.path or "/")


def is_item_id(product):
    """True for the number a product page takes, False for the letter id."""
    return bool(ITEM_RE.match(product or ""))


def resolve_product(value):
    """An item id, a product / reviews link or a product's letter id -> the
    item id (digits), or the letter id in upper case."""
    text = (value or "").strip()
    path = _link_path(text)
    if path is not None:
        match = re.search(r"/(?:ip|reviews/product)/(?:.*/)?([0-9]{1,14}|[A-Za-z0-9]{12})/?$", path)
        if not match or not (ITEM_RE.match(match.group(1)) or PRODUCT_CODE_RE.match(match.group(1).upper())):
            raise ValueError(_PRODUCT_HELP)
        return match.group(1).upper()
    if ITEM_RE.match(text):
        return text
    if PRODUCT_CODE_RE.match(text.upper()):
        return text.upper()
    raise ValueError(_PRODUCT_HELP)


def resolve_category(value):
    """A category id, a product's category path or a /browse/ link -> the category id."""
    text = (value or "").strip()
    path = _link_path(text)
    if path is not None:
        match = re.search(r"/(?:browse|cp)/(?:.*/)?([0-9]+(?:_[0-9]+)*)/?$", path)
        if not match:
            raise ValueError(_CATEGORY_HELP)
        text = match.group(1)
    elif ":" in text:
        text = category_id_of(text) or ""
    if not CATEGORY_RE.match(text) or text.strip("0_") == "":
        raise ValueError(_CATEGORY_HELP)
    return text


def resolve_seller(value):
    """A seller id or a seller link -> the seller id (the number)."""
    text = (value or "").strip()
    path = _link_path(text)
    if path is not None:
        match = re.search(r"/seller/([0-9]{1,10})(?:/|$)", path)
        if not match:
            raise ValueError(_SELLER_HELP)
        return match.group(1)
    if SELLER_RE.match(text):
        return text
    if SELLER_CODE_RE.match(text.upper()):
        raise ValueError("That is the seller's 32-character code; the seller page takes the number. " + _SELLER_HELP)
    raise ValueError(_SELLER_HELP)


def resolve_seller_filter(value):
    """The `seller` filter of a search: a seller id, a seller link or the
    32-character seller code -> the id, or the code in upper case (the
    search filter itself takes the code; api.py looks an id's code up)."""
    text = (value or "").strip()
    if SELLER_CODE_RE.match(text.upper()):
        return text.upper()
    return resolve_seller(text)


def resolve_store(value):
    """A store number or a store link -> the store number."""
    text = (value or "").strip()
    path = _link_path(text)
    if path is not None:
        match = re.search(r"/store/([0-9]{1,5})(?:-[^/]*)?(?:/|$)", path)
        if not match:
            raise ValueError(_STORE_HELP)
        return match.group(1)
    if not STORE_RE.match(text):
        raise ValueError(_STORE_HELP)
    return text.lstrip("0") or "0"


def resolve_zip(value):
    """A US ZIP code -> its five digits (ZIP+4 is cut to five)."""
    text = (value or "").strip()
    match = re.match(r"^([0-9]{5})(?:-[0-9]{4})?$", text)
    if not match:
        raise ValueError("Must be a US ZIP code of five digits (72712).")
    return match.group(1)


# ---- the `facet` query param of a listing page ----------------------------------------

def facet_pairs(brand=None, condition=None, rating=None, deal_type=None, retailer=None, in_stock=None,
                in_store=None, delivery=None, seller_code=None, filters=None):
    """The (facet, value) pairs a listing request filters on, in a fixed
    order. Every argument is the value the schema already mapped (a
    condition code, a rating label, a (facet, value) pair for deal_type)."""
    pairs = []
    for name in brand or ():
        pairs.append((FACET_BRAND, name))
    if condition:
        pairs.append((FACET_CONDITION, condition))
    if rating:
        pairs.append((FACET_RATING, rating))
    if deal_type:
        pairs.append(tuple(deal_type))
    if retailer:
        pairs.append((FACET_RETAILER, retailer))
    if in_stock:
        pairs.append((FACET_IN_STOCK, IN_STOCK_VALUE))
    if in_store:
        pairs.append((FACET_IN_STORE, IN_STORE_VALUE))
    if delivery:
        pairs.append((FACET_DELIVERY, delivery))
    if seller_code:
        pairs.append((FACET_SELLER, seller_code))
    for pair in filters or ():
        pairs.append(tuple(pair))
    return pairs


def facet_string(pairs):
    """[(facet, value)] -> the site's `facet` param: 'brand:Keurig||color:Red'; '' -> None."""
    return "||".join(f"{name}:{value}" for name, value in pairs) or None


def listing_query(page=1, sort=None, min_price=None, max_price=None, facet=None, **extra):
    """The query string of a listing page, in the order the site's own
    links write it; values that are None are left out."""
    params = dict(extra)
    if page and page > 1:
        params["page"] = page
    if sort and sort != "best_match":
        params["sort"] = sort
    if min_price is not None:
        params["min_price"] = _price_text(min_price)
    if max_price is not None:
        params["max_price"] = _price_text(max_price)
    if facet:
        params["facet"] = facet
    return "&".join(f"{key}={quote(str(value), safe='')}" for key, value in params.items() if value is not None)


def _price_text(value):
    number = float(value)
    return str(int(number)) if number == int(number) else f"{number:.2f}"

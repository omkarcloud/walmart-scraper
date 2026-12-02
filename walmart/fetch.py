"""Walmart transport: plain curl_cffi with chrome TLS on the pages and calls
www.walmart.com's own storefront makes. No browser, no login, no cookie and
no token: every request leaves as a first visit (the cookies an answer set
are dropped), so the site gives it the store it gives a visitor it cannot
place (Sacramento CA 95829, store 3081) and answers stay the same call to
call.

Exits (config, the "--- walmart ---" block; pod probe 2026-12-01):

  config.WALMART_EXIT        product, reviews, seller and store pages and the
                             three JSON calls: the server's own address,
                             one keep-alive session per request thread.
  config.WALMART_LIST_EXIT   search, category, deals and seller-product
                             pages: a NEW exit for every call. One address
                             is rate-limited on those pages (HTTP 429 "Hold
                             tight" on 5 of 20 calls at one per 5 s, and a
                             "Robot or human?" page from the 11th call on at
                             one per 2 s).
  config.WALMART_FALLBACK_EXITS   where a call goes after the site refused
                             it: each retry rides the next one, on a new
                             session. The server's own address is set aside
                             for config.WALMART_BLOCK_HOLD_S after a refusal.

Upstream surfaces, all on www.walmart.com:

  pages (HTML, Next.js)   the data is the page's __NEXT_DATA__ JSON:
      /search?q=…                         search results
      /browse/<category id>               a category's products
      /shop/deals                         the deals page (redirects to the
                                          season's page, /shop/deals/<name>)
      /seller/<id>/cp/shopall             a seller's products
      /ip/<item id>                       a product (redirects to its slug)
      /reviews/product/<item id>          a product's reviews
      /seller/<id>                        a seller, with one page of reviews
      /store/<number>                     a store (redirects to its slug)
    A listing takes page, sort, min_price, max_price, cat_id and `facet`
    ("brand:Keurig||color:Red").
  persisted GraphQL        GET /orchestra/home/graphql/<Name>/<sha256>?variables=<json>
      GetAllSellerOffers               every seller's offer of a product
      storeFinderNearbyNodesQuery      the stores around a ZIP code or a point
    The sha256 names the query text the site's scripts were built with; an
    id the site no longer knows answers PersistedQueryNotFound, and the
    current one is then read from the scripts of the page that makes the
    call (_harvest_query_id). The calls need x-o-platform, x-o-platform-version,
    x-o-segment and x-apollo-operation-name (HTTP 429 / 418 without them);
    the version is the one the pages print in their runtime config.
  search suggestions       GET /typeahead/v3/complete?term=…&num=…

How the site refuses, each raised as WalmartBlocked:
  HTTP 429 with a "Hold tight" page (its __NEXT_DATA__ names the page
  /waiting-hallway) or a small JSON: the address is rate-limited;
  HTTP 200 after a redirect to /blocked ("Robot or human?", 15 KB, no
  __NEXT_DATA__); HTTP 412 / 418 / 456 on a JSON call.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  WalmartUpstreamError  transport failure / 5xx / an answer without data   retryable
  WalmartBlocked        a refusal as above                                 retryable, on the next exit
  WalmartBadRequest     the site rejected the parameters                   never retried
  WalmartNotFound       unknown product / category / seller / store        never retried
"""
import json
import re
import secrets
import threading
import time
import uuid
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote, urlparse

import config
import egress
import identity_pool
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import retry, sessions
from walmart import refs
from walmart.parsers import next_data
from walmart.refs import SITE

SITE_HOST = urlparse(SITE).hostname    # www.walmart.com: a page that ends on another host is no page of this site

IMPERSONATE = config.WALMART_IMPERSONATE   # chrome150: chrome152 is challenged on store pages (config.WALMART_IMPERSONATE)
PAGE_TIMEOUT = 25       # a search page is 1.5 MB and took up to 17 s through an exit
JSON_TIMEOUT = 15
SCRIPT_TIMEOUT = 15

PAGE, LIST = "page", "list"       # which exit knob a call rides

# ---- headers: one dict per kind of call, as the site's own page sends them -----------
# (samples/pages/1-search….request.json, samples/calls/p10-07-…storeFinderNearbyNodesQuery
# and p1-03-…bootstrap of the research). user-agent, the sec-ch-ua hints,
# accept-language and accept-encoding are the session's own.
PAGE_HEADERS = {
    "accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,image/jxl,image/avif,image/webp,"
               "image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"),
    "priority": "u=0, i",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}
_CALL_HEADERS = {
    "accept": "application/json",
    "content-type": "application/json",
    "device-memory": "32",
    "downlink": "10",
    "dpr": "1",
    "priority": "u=1, i",
    "sec-ch-device-memory": "32",
    "sec-ch-dpr": "1",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "tenant-id": "elh9ie",
    "wm_mp": "true",
    "x-enable-server-timing": "1",
    "x-latency-trace": "1",
    "x-o-bu": "WALMART-US",
    "x-o-mart": "B2C",
    "x-o-platform": "rweb",
    "x-o-segment": "oaoh",
}
SCRIPT_HEADERS = {
    "accept": "*/*",
    "sec-fetch-dest": "script",
    "sec-fetch-mode": "no-cors",
    "sec-fetch-site": "cross-site",
    "referer": SITE + "/",
}

GRAPHQL_BASE = "/orchestra/home/graphql"
SUGGEST_PATH = "/typeahead/v3/complete"
OFFERS_QUERY = "GetAllSellerOffers"
STORES_QUERY = "storeFinderNearbyNodesQuery"
# what the store finder asks its nearby stores for (the page's own list)
STORE_ACCESS_TYPES = ["PICKUP_INSTORE", "PICKUP_CURBSIDE", "DELIVERY_ADDRESS", "DELIVERY_IN_HOME",
                      "DELIVERY_SPECIAL_EVENT", "PICKUP_SPOKE", "PICKUP_BAKERY", "ACC"]

_SCRIPT_SRC_RE = re.compile(r'<script[^>]+src="([^"]+/_next/static/[^"]+\.js)"')

Page = namedtuple("Page", "status data link")    # one fetched page: HTTP status, its __NEXT_DATA__ (or None), the address it ended on


class WalmartUpstreamError(UpstreamError):
    """Transport failure, 5xx or an answer without its data: retryable."""


class WalmartBlocked(WalmartUpstreamError, Blocked):
    """The site refused the address: retryable, on the next exit."""


class WalmartBadRequest(BadRequest):
    """The site rejected the parameters: never retried."""


class WalmartNotFound(NotFound):
    """Product / category / seller / store does not exist: never retried."""


# ---- sessions and the exits ----------------------------------------------------------

# One curl session per request thread (a curl handle must not be shared
# across threads). Nothing is carried from one call to the next.
_local = threading.local()

# The server's own address, once refused, is set aside for a while so the
# other request threads do not walk into the same refusal. Process-wide.
_held_until = 0.0
_held_lock = threading.Lock()


def _is_own_address(name):
    return name in (None, "direct")


def exits(kind):
    """The exits a call of `kind` tries, in order."""
    first = config.WALMART_LIST_EXIT if kind == LIST else config.WALMART_EXIT
    ladder = [first]
    for name in getattr(config, "WALMART_FALLBACK_EXITS", None) or ():
        if name != ladder[-1] or not _is_own_address(name):
            ladder.append(name)
    return ladder


def exit_step(kind, start=0, now=None):
    """The step of a call's exits its next attempt rides: the first one from
    `start` on that is not the server's own address while that is set
    aside; the last step when nothing is left."""
    now = time.monotonic() if now is None else now
    ladder = exits(kind)
    for index in range(min(start, len(ladder) - 1), len(ladder)):
        if not (_is_own_address(ladder[index]) and _held_until > now):
            return index
    return len(ladder) - 1


def current_exit(kind, start=0, now=None):
    """The exit of that step (see exit_step)."""
    return exits(kind)[exit_step(kind, start, now)]


def hold_own_address(now=None):
    """Set the server's own address aside after the site refused it."""
    global _held_until
    now = time.monotonic() if now is None else now
    with _held_lock:
        _held_until = now + config.WALMART_BLOCK_HOLD_S


def _session(exit_name):
    """The thread's session on `exit_name`; one on another exit is replaced."""
    if getattr(_local, "session", None) is not None and getattr(_local, "exit", object()) != exit_name:
        _drop_session()

    def build():
        _local.exit = exit_name
        return egress.exit_session(exit_name, impersonate=IMPERSONATE)
    return sessions.thread_session(_local, build)


def _drop_session():
    """Close the thread's session so the next request rides a new connection / exit."""
    sessions.drop(_local)


def _on_failure(error):
    """After a retryable failure: the call moves to the step after the one
    it just rode, the server's own address is set aside when it was the one
    refused, and the session is dropped."""
    _local.step = getattr(_local, "rode", 0) + 1
    if isinstance(error, WalmartBlocked) and _is_own_address(getattr(_local, "exit", None)):
        hold_own_address()
    _drop_session()


def _retrying(fn):
    """fn() under the shared retry policy: only WalmartUpstreamError (Blocked
    included) is retried, each time on a new session and the next exit;
    NotFound and BadRequest surface at once."""
    before = getattr(_local, "step", 0)     # a call inside a call (reading a query id) keeps the outer step
    _local.step = 0
    try:
        return retry.run(fn, config, WalmartUpstreamError, _on_failure)
    finally:
        _local.step = before


def _fresh(sess):
    """The session without the cookies earlier answers set: every request
    leaves as a first visit (a visitor's cookies carry the store the site
    gave them and the counters it rate-limits by)."""
    try:
        sess.cookies.clear()
    except Exception:
        pass
    return sess


# ---- one request ---------------------------------------------------------------------

def _send(kind, url, label, headers, timeout):
    """One GET on the exit this attempt rides -> the response. A session on
    a proxy exit serves one request and is closed: the next one leaves from
    a new address."""
    _local.rode = exit_step(kind, getattr(_local, "step", 0))
    exit_name = exits(kind)[_local.rode]
    sess = _session(exit_name)
    try:
        return _fresh(sess).get(url, headers=headers, timeout=timeout)
    except Exception as e:
        raise WalmartUpstreamError(f"request failed for {label}: {type(e).__name__}: {str(e)[:200]}")
    finally:
        if not _is_own_address(exit_name):
            _drop_session()


def _final_path(resp, url):
    try:
        return urlparse(str(resp.url or url)).path or "/"
    except Exception:
        return "/"


# ---- pages ---------------------------------------------------------------------------

_app_version = None     # the site release the last page printed (x-o-platform-version of the JSON calls)


def app_version():
    return _app_version or config.WALMART_APP_VERSION


def _remember_version(data):
    global _app_version
    try:
        version = data["runtimeConfig"]["queryContext"]["appVersion"]
    except (KeyError, TypeError):
        return
    if isinstance(version, str) and version:
        _app_version = version


def read_page(status, html, final_path, label):
    """One page answer -> (its __NEXT_DATA__ or None). Raises WalmartBlocked
    for a refusal and WalmartUpstreamError for a 5xx; a 404 / 410 comes
    back with whatever data the page carries (the caller says what is
    missing)."""
    if final_path.startswith("/blocked"):
        raise WalmartBlocked(f"the site asked {label} to prove it is human")
    data = next_data(html)
    page = (data or {}).get("page")
    if status == 429 or page == "/waiting-hallway":
        raise WalmartBlocked(f"the site rate-limited {label} (HTTP {status})")
    if status in (401, 403, 412, 418, 456):
        raise WalmartBlocked(f"HTTP {status} for {label}")
    if status >= 500:
        raise WalmartUpstreamError(f"HTTP {status} for {label}")
    if status in (404, 410):
        return data
    if status == 400:
        raise WalmartBadRequest(f"the site rejected {label}")
    if status != 200:
        raise WalmartUpstreamError(f"HTTP {status} for {label}")
    if data is None:
        raise WalmartBlocked(f"{label} came back without its data ({len(html or '')} bytes)")
    return data


def _get_page(kind, path, label):
    def once():
        url = SITE + path
        resp = _send(kind, url, label, PAGE_HEADERS, PAGE_TIMEOUT)
        link = str(resp.url or url)
        if urlparse(link).hostname != SITE_HOST:
            # the site sent the address elsewhere (category 5426, Photo
            # Center, goes to photos3.walmart.com): no page of this site
            return Page(resp.status_code, None, link)
        final = _final_path(resp, url)
        data = read_page(resp.status_code, resp.text or "", final, label)
        if data is not None:
            _remember_version(data)
        if resp.status_code == 200 and not _has_page_data(data):
            # Every page this scraper reads carries its data in
            # props.pageProps.initialData, its not-found pages too, and a
            # landing page (/cp/...) in initialTempoData; a page the site
            # failed to build comes without either (HTTP 200, seen on a
            # seller page, 2026-12-01).
            raise WalmartUpstreamError(f"the site sent {label} without its data")
        return Page(resp.status_code, data, link)
    return _retrying(once)


def _has_page_data(data):
    props = (data or {}).get("props")
    page_props = props.get("pageProps") if isinstance(props, dict) else None
    return isinstance(page_props, dict) and bool(page_props.get("initialData") or page_props.get("initialTempoData"))


def _path(base, query):
    return f"{base}?{query}" if query else base


def fetch_search(query, **listing):
    """GET /search?q=… -> Page. `listing`: page, sort, min_price, max_price,
    facet, cat_id (refs.listing_query)."""
    return _get_page(LIST, _path("/search", refs.listing_query(q=query, **listing)), f"search {query!r}")


def fetch_category(category, **listing):
    """GET /browse/<category id> -> Page."""
    return _get_page(LIST, _path(f"/browse/{category}", refs.listing_query(**listing)), f"category {category}")


def fetch_deals(**listing):
    """GET /shop/deals -> Page (the site redirects to the season's deals page)."""
    return _get_page(LIST, _path("/shop/deals", refs.listing_query(**listing)), "the deals page")


def fetch_seller_products(seller, **listing):
    """GET /seller/<id>/cp/shopall -> Page."""
    return _get_page(LIST, _path(f"/seller/{seller}/cp/shopall", refs.listing_query(**listing)),
                     f"the products of seller {seller}")


def fetch_product(item_id):
    """GET /ip/<item id> -> Page. An unknown id answers 404 or 410."""
    return _get_page(PAGE, f"/ip/{item_id}", f"product {item_id}")


def reviews_query(page=1, limit=None, sort=None, ratings=None, verified=None, aspect=None):
    """The reviews page's query string, in the order its own links write it."""
    parts = []
    if sort:
        parts.append(f"sort={quote(sort, safe='')}")
    for rating in ratings or ():
        parts.append(f"ratings={int(rating)}")
    if aspect:
        parts.append(f"aspect={quote(str(aspect), safe='')}")
    if verified:
        parts.append("vp=true")
    if limit and limit != refs.REVIEWS_PAGE_SIZE:
        parts.append(f"limit={int(limit)}")
    if page and page > 1:
        parts.append(f"page={int(page)}")
    return "&".join(parts)


def fetch_reviews(item_id, **params):
    """GET /reviews/product/<item id> -> Page."""
    return _get_page(PAGE, _path(f"/reviews/product/{item_id}", reviews_query(**params)),
                     f"the reviews of product {item_id}")


def fetch_seller(seller, reviews_page=1, reviews_sort=None):
    """GET /seller/<id> -> Page: the seller and one page of its reviews.
    An unknown seller answers 404."""
    parts = []
    if reviews_page and reviews_page > 1:
        parts.append(f"reviewsCursor={int(reviews_page)}")
    if reviews_sort:
        parts.append(f"reviewsSort={quote(reviews_sort, safe='')}")
    return _get_page(PAGE, _path(f"/seller/{seller}", "&".join(parts)), f"seller {seller}")


def fetch_store(store):
    """GET /store/<number> -> Page (an unknown number answers 200 with an error inside)."""
    return _get_page(PAGE, f"/store/{store}", f"store {store}")


# ---- the JSON calls ------------------------------------------------------------------

def _trace_ids():
    """The ids a page makes up for every call it sends: a 36-character
    correlation id, a 32-hex trace id and a W3C traceparent. The site takes
    any value (the same call answered with new ones)."""
    trace = secrets.token_hex(16)
    return {
        "correlation": secrets.token_urlsafe(27)[:36],
        "client_trace": secrets.token_hex(16),
        "traceparent": f"00-{trace}-{secrets.token_hex(8)}-00",
    }


def call_headers(referer, page_name, operation=None):
    """The headers of one JSON call as the page at `referer` sends it."""
    ids = _trace_ids()
    headers = dict(_CALL_HEADERS)
    headers.update({
        "baggage": ("trafficType=customer,deviceType=desktop,renderScope=SSR,webRequestSource=Browser,"
                    f"pageName={page_name},isomorphicSessionId={secrets.token_urlsafe(16)[:21]},"
                    f"renderViewId={uuid.uuid4()},requestTs={int(time.time() * 1000)},tpid={ids['traceparent']}"),
        "referer": referer,
        "traceparent": ids["traceparent"],
        "wm-client-traceid": ids["client_trace"],
        "wm_qos.correlation_id": ids["correlation"],
        "x-o-correlation-id": ids["correlation"],
        "x-o-platform-version": app_version(),
    })
    if operation:
        headers.update({
            "wm_page_url": referer,
            "x-apollo-operation-name": operation,
            "x-o-ccm": "server",
            "x-o-gql-query": f"query {operation}",
        })
    return headers


def read_json(status, text, label):
    """One JSON answer -> the decoded dict. Raises as read_page does."""
    if status in (401, 403, 412, 418, 429, 456):
        raise WalmartBlocked(f"HTTP {status} for {label}")
    if status >= 500:
        raise WalmartUpstreamError(f"HTTP {status} for {label}")
    try:
        payload = json.loads(text)
    except ValueError:
        raise WalmartBlocked(f"non-JSON answer for {label}: {(text or '')[:120]!r}")
    if status == 400:
        raise WalmartBadRequest(_first_error(payload) or f"the site rejected {label}")
    if status != 200:
        raise WalmartUpstreamError(f"HTTP {status} for {label}")
    if not isinstance(payload, dict):
        raise WalmartUpstreamError(f"unexpected payload for {label}: {(text or '')[:120]!r}")
    return payload


def _first_error(payload):
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return str(errors[0].get("message") or "")[:300] or None
    return None


def error_codes(payload):
    """The `extensions.code` (or the message) of every error of a GraphQL answer."""
    out = []
    for error in (payload.get("errors") or []) if isinstance(payload, dict) else []:
        if isinstance(error, dict):
            out.append(str((error.get("extensions") or {}).get("code") or error.get("message") or ""))
    return out


# The sha256 of each persisted query: a shared pool seeded from config. An
# id the site no longer knows is read again from the scripts of the page
# that makes the call: once for every request thread, and at most once per
# QUERY_ID_REFRESH_INTERVAL (a second refusal inside it fails the call).
QUERY_ID_REFRESH_INTERVAL = 300
_QUERY_PAGES = {OFFERS_QUERY: "/ip/{item}", STORES_QUERY: "/store-finder"}
_SCRIPT_WORKERS = 8


def _query_id_re(name):
    return re.compile(r'name:"%s",hash:"([0-9a-f]{64})"' % re.escape(name))


def find_query_id(name, script):
    """The sha256 a script names for the persisted query `name`, or None."""
    match = _query_id_re(name).search(script or "")
    return match.group(1) if match else None


def script_links(html):
    """The Next.js script files a page loads, in page order, repeats dropped."""
    seen = []
    for src in _SCRIPT_SRC_RE.findall(html or ""):
        link = "https:" + src if src.startswith("//") else src
        if link not in seen:
            seen.append(link)
    return seen


def _read_script(link):
    sess = egress.exit_session(None, impersonate=IMPERSONATE)
    try:
        resp = sess.get(link, headers=SCRIPT_HEADERS, timeout=SCRIPT_TIMEOUT)
        return resp.text if resp.status_code == 200 else ""
    except Exception:
        return ""
    finally:
        sessions.close_quietly(sess)


def _harvest_query_id(name, hint):
    """The pool's mint: the query's current sha256, from the scripts of the
    page that makes the call (for the offers: the product being asked about)."""
    path = _QUERY_PAGES[name].format(item=getattr(_local, "item", None) or config.WALMART_SAMPLE_ITEM)
    label = f"the page that names the {name} query"

    def once():
        url = SITE + path
        resp = _send(PAGE, url, label, PAGE_HEADERS, PAGE_TIMEOUT)
        html = resp.text or ""
        data = read_page(resp.status_code, html, _final_path(resp, url), label)
        if data is not None:
            _remember_version(data)
        return html
    links = script_links(_retrying(once))
    if not links:
        raise WalmartUpstreamError(f"{label} loads no scripts (layout change?)")
    with ThreadPoolExecutor(_SCRIPT_WORKERS, thread_name_prefix="walmart-scripts") as pool:
        pending = [pool.submit(_read_script, link) for link in links]
        try:
            for done in as_completed(pending):
                found = find_query_id(name, done.result())
                if found:
                    return found
        finally:
            for task in pending:
                task.cancel()
    raise WalmartUpstreamError(f"no script of {label} names it (the site changed the call)")


_query_ids = identity_pool.Pool("walmart-query-ids", _harvest_query_id, min_interval=QUERY_ID_REFRESH_INTERVAL,
                                seed=dict(config.WALMART_QUERY_IDS))


def _graphql(name, variables, label, referer, page_name):
    """One persisted query -> the decoded answer ({data, errors}). An id the
    site no longer knows is replaced once before the call fails."""
    encoded = quote(json.dumps(variables, separators=(",", ":")), safe="")

    def once():
        used = None
        for attempt in (1, 2):
            used = _query_ids.get(name, replace=used if attempt == 2 else None)
            url = f"{SITE}{GRAPHQL_BASE}/{name}/{used.value}?variables={encoded}"
            resp = _send(PAGE, url, label, call_headers(referer, page_name, name), JSON_TIMEOUT)
            payload = read_json(resp.status_code, resp.text or "", label)
            if "PERSISTED_QUERY_NOT_FOUND" in error_codes(payload):
                if attempt == 1:
                    continue        # the site was rebuilt: read the query's new id and try once more
                raise WalmartUpstreamError(f"the site no longer knows the {name} query")
            return payload
    return _retrying(once)


def fetch_offers(item_id):
    """Every seller's offer of a product -> the GraphQL answer. An unknown
    id answers `data.product: null` with a 404 error inside."""
    _local.item = str(item_id)
    try:
        return _graphql(OFFERS_QUERY, {"itemId": str(item_id), "isSubscriptionEligible": False},
                        f"the offers of product {item_id}", refs.product_link(item_id), "itemPage")
    finally:
        _local.item = None


def fetch_stores(zip_code=None, latitude=None, longitude=None, radius=refs.DEFAULT_RADIUS):
    """The stores around a ZIP code or a point, nearest first -> the GraphQL
    answer. The radius is in miles, 1 to 100."""
    where = {"postalCode": zip_code} if zip_code else {"latitude": latitude, "longitude": longitude}
    variables = {"input": {**where, "nodeTypes": ["STORE"], "accessTypes": STORE_ACCESS_TYPES, "radius": radius}}
    referer = f"{SITE}/store-finder" + (f"?location={zip_code}" if zip_code else "")
    payload = _graphql(STORES_QUERY, variables, f"the stores around {zip_code or (latitude, longitude)}",
                       referer, "storeFinder")
    if not isinstance((payload.get("data") or {}).get("nearByNodes"), dict):
        # the site's own refusal of the place or the radius (SEARCH_RADIUS_BETWEEN_5_AND_100, a point outside the US)
        raise WalmartBadRequest(_first_error(payload) or "the site found no place for that location")
    return payload


def fetch_suggestions(term, count):
    """GET /typeahead/v3/complete -> {queries: […], fns: {…}}."""
    url = f"{SITE}{SUGGEST_PATH}?term={quote(term, safe='')}&num={int(count)}"
    label = f"suggestions for {term!r}"

    def once():
        resp = _send(PAGE, url, label, call_headers(SITE + "/", "homepage"), JSON_TIMEOUT)
        return read_json(resp.status_code, resp.text or "", label)
    return _retrying(once)

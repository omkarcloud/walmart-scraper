"""Offline tests for walmart/fetch.py: how an answer is read into the
error taxonomy, the request links and headers, the exits a call rides and
the reading of a query id from the site's scripts. Nothing here touches
the network (the session is a stand-in).

    python -m pytest walmart/test_fetch.py -q
"""
import gzip
import json
import os
import sys
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from walmart import fetch  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def html(name):
    with gzip.open(os.path.join(FIXTURES, name + ".html.gz"), "rt", encoding="utf-8") as f:
        return f.read()


def raw(name):
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as f:
        return f.read()


class Response:
    def __init__(self, text="", status=200, url=None):
        self.status_code, self.text, self.url, self.headers = status, text, url, {}


class Cookies:
    def __init__(self):
        self.cleared = 0

    def clear(self):
        self.cleared += 1


class Session:
    """Answers the queued responses in order and records the requests."""

    def __init__(self, answers):
        self.answers, self.calls, self.cookies, self.closed = list(answers), [], Cookies(), False

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if answer.url is None:
            answer.url = url
        return answer

    def close(self):
        self.closed = True


@pytest.fixture
def wired(monkeypatch):
    """fetch.py on stand-in sessions: `wired(answers)` queues them; the
    exits asked for and the sessions built are kept on the result."""
    state = {"exits": [], "sessions": []}

    def install(answers):
        queue = list(answers)

        def exit_session(exit_name=None, impersonate="chrome", **kw):
            state["exits"].append(exit_name)
            state.setdefault("profiles", []).append(impersonate)
            sess = Session([])
            sess.answers = queue                 # every session of the test draws from one queue
            state["sessions"].append(sess)
            return sess
        monkeypatch.setattr(fetch.egress, "exit_session", exit_session)
        return state

    monkeypatch.setattr(fetch.retry.time, "sleep", lambda s: None)
    monkeypatch.setattr(fetch, "_held_until", 0.0)
    monkeypatch.setattr(config, "WALMART_EXIT", "direct")
    monkeypatch.setattr(config, "WALMART_LIST_EXIT", "datacenter:isp")
    monkeypatch.setattr(config, "WALMART_FALLBACK_EXITS", ("datacenter:isp", "datacenter:clean-fast"))
    fetch._drop_session()
    fetch._query_ids.reset()
    yield install
    fetch._drop_session()
    fetch._query_ids.reset()


# ---- reading a page ------------------------------------------------------------------

def test_read_page_real_page():
    data = fetch.read_page(200, html("search_coffee_maker"), "/search", "search")
    assert data["page"] == "/search"


def test_read_page_refusals():
    with pytest.raises(fetch.WalmartBlocked, match="rate-limited"):
        fetch.read_page(429, html("refused_hold_tight_429"), "/search", "search")
    # the same page with a 200 on it is still the waiting room
    with pytest.raises(fetch.WalmartBlocked):
        fetch.read_page(200, html("refused_hold_tight_429"), "/search", "search")
    with pytest.raises(fetch.WalmartBlocked, match="human"):
        fetch.read_page(200, html("refused_robot_or_human"), "/blocked", "search")
    # the same page without the redirect being seen: it has no data
    with pytest.raises(fetch.WalmartBlocked, match="without its data"):
        fetch.read_page(200, html("refused_robot_or_human"), "/search", "search")
    for status in (401, 403, 412, 418, 456):
        with pytest.raises(fetch.WalmartBlocked):
            fetch.read_page(status, "", "/ip/1", "product 1")


def test_read_page_other_statuses():
    with pytest.raises(fetch.WalmartUpstreamError) as error:
        fetch.read_page(503, "", "/ip/1", "product 1")
    assert not isinstance(error.value, fetch.WalmartBlocked)
    with pytest.raises(fetch.WalmartBadRequest):
        fetch.read_page(400, "", "/ip/1", "product 1")
    # a missing product is the caller's to name: the page comes back with what it carries
    assert fetch.read_page(404, html("product_not_found_404"), "/ip/seort/99999999999", "product")["page"] == "/ip/[...itemParams]"
    assert fetch.read_page(410, html("product_not_found_410"), "/ip/x/1", "product")["page"] == "/404"
    assert fetch.read_page(404, "", "/ip/1", "product") is None


def test_read_json():
    payload = fetch.read_json(200, raw("offers_12516374178"), "offers")
    assert len(payload["data"]["product"]["allOffers"]) == 9
    assert fetch.error_codes(fetch.read_json(200, raw("offers_not_found"), "offers")) == ["404.IRS.ONLINEROLLUP.100"] or \
        fetch.read_json(200, raw("offers_not_found"), "offers")["data"]["product"] is None
    for status in (418, 429, 412):
        with pytest.raises(fetch.WalmartBlocked):
            fetch.read_json(status, '{"data": {}}', "offers")
    with pytest.raises(fetch.WalmartBlocked, match="non-JSON"):
        fetch.read_json(200, "<html>Robot or human?</html>", "offers")
    with pytest.raises(fetch.WalmartBadRequest, match="invalid variable"):
        fetch.read_json(400, '{"errors":[{"message":"invalid variable `$suppressCondition`"}]}', "offers")
    with pytest.raises(fetch.WalmartUpstreamError):
        fetch.read_json(502, "", "offers")
    with pytest.raises(fetch.WalmartUpstreamError):
        fetch.read_json(200, "[1, 2]", "offers")
    assert fetch.error_codes({"errors": [{"message": "PersistedQueryNotFound", "extensions": {"code": "PERSISTED_QUERY_NOT_FOUND"}}]}) == [
        "PERSISTED_QUERY_NOT_FOUND"]
    assert fetch.error_codes({}) == [] and fetch.error_codes(None) == []


# ---- links and headers ---------------------------------------------------------------

def test_reviews_query():
    assert fetch.reviews_query() == ""
    assert fetch.reviews_query(page=1, limit=10, sort=None) == ""
    assert fetch.reviews_query(page=3, limit=50, sort="submission-desc", ratings=[1, 2], verified=True, aspect="48") == (
        "sort=submission-desc&ratings=1&ratings=2&aspect=48&vp=true&limit=50&page=3")


def test_page_links(wired):
    state = wired([Response(html("search_coffee_maker")), Response(html("category_computers")), Response(html("deals")),
                   Response(html("seller_products_10541")), Response(html("product_12516374178_variants")),
                   Response(html("reviews_12516374178_page_2")), Response(html("seller_101077439")), Response(html("store_5260"))])
    fetch.fetch_search("coffee maker", page=2, sort="price_low", min_price=20, max_price=40, facet="brand:Keurig||color:Red",
                       cat_id="4044")
    fetch.fetch_category("3944_1089430", page=1, sort="best_match", facet=None)
    fetch.fetch_deals(cat_id="3944", page=3)
    fetch.fetch_seller_products("10541", page=2, sort="new")
    fetch.fetch_product("12516374178")
    fetch.fetch_reviews("12516374178", page=2, limit=20, sort="helpful")
    fetch.fetch_seller("101077439", reviews_page=2, reviews_sort="RATING_ASC")
    fetch.fetch_store("5260")
    links = [call[0] for sess in state["sessions"] for call in sess.calls]
    assert links == [
        "https://www.walmart.com/search?q=coffee%20maker&cat_id=4044&page=2&sort=price_low&min_price=20&max_price=40"
        "&facet=brand%3AKeurig%7C%7Ccolor%3ARed",
        "https://www.walmart.com/browse/3944_1089430",
        "https://www.walmart.com/shop/deals?cat_id=3944&page=3",
        "https://www.walmart.com/seller/10541/cp/shopall?page=2&sort=new",
        "https://www.walmart.com/ip/12516374178",
        "https://www.walmart.com/reviews/product/12516374178?sort=helpful&limit=20&page=2",
        "https://www.walmart.com/seller/101077439?reviewsCursor=2&reviewsSort=RATING_ASC",
        "https://www.walmart.com/store/5260",
    ]
    headers = state["sessions"][0].calls[0][1]
    assert headers == fetch.PAGE_HEADERS and headers["sec-fetch-mode"] == "navigate"
    # the session's own headers are never set here: its TLS profile names the browser, its exit the language
    for name in ("user-agent", "accept-language", "accept-encoding", "cookie", "sec-ch-ua"):
        assert name not in headers


def test_call_headers():
    headers = fetch.call_headers("https://www.walmart.com/ip/1", "itemPage", "GetAllSellerOffers")
    assert headers["x-apollo-operation-name"] == "GetAllSellerOffers" and headers["x-o-gql-query"] == "query GetAllSellerOffers"
    assert headers["x-o-platform"] == "rweb" and headers["x-o-segment"] == "oaoh" and headers["x-o-platform-version"] == fetch.app_version()
    assert headers["referer"] == headers["wm_page_url"] == "https://www.walmart.com/ip/1"
    assert headers["wm_qos.correlation_id"] == headers["x-o-correlation-id"] and len(headers["x-o-correlation-id"]) == 36
    assert headers["traceparent"].startswith("00-") and headers["traceparent"] in headers["baggage"] and "pageName=itemPage" in headers["baggage"]
    again = fetch.call_headers("https://www.walmart.com/ip/1", "itemPage", "GetAllSellerOffers")
    assert again["traceparent"] != headers["traceparent"] and again["x-o-correlation-id"] != headers["x-o-correlation-id"]
    plain = fetch.call_headers("https://www.walmart.com/", "homepage")
    assert "x-apollo-operation-name" not in plain and "wm_page_url" not in plain and plain["accept"] == "application/json"
    for name in ("user-agent", "accept-language", "cookie"):
        assert name not in headers


def test_app_version_follows_the_pages(wired, monkeypatch):
    monkeypatch.setattr(fetch, "_app_version", None)
    assert fetch.app_version() == config.WALMART_APP_VERSION
    wired([Response(html("product_12516374178_variants"))])
    fetch.fetch_product("12516374178")
    assert fetch.app_version().startswith("usweb-") and fetch._app_version is not None


# ---- exits ---------------------------------------------------------------------------

def test_exit_ladders(wired):
    wired([])
    assert fetch.exits(fetch.PAGE) == ["direct", "datacenter:isp", "datacenter:clean-fast"]
    assert fetch.exits(fetch.LIST) == ["datacenter:isp", "datacenter:isp", "datacenter:clean-fast"]
    assert [fetch.current_exit(fetch.PAGE, n) for n in range(4)] == ["direct", "datacenter:isp", "datacenter:clean-fast", "datacenter:clean-fast"]
    assert fetch.current_exit(fetch.LIST, 0) == "datacenter:isp"
    fetch.hold_own_address(now=100.0)
    assert fetch.current_exit(fetch.PAGE, 0, now=101.0) == "datacenter:isp"            # the own address is set aside
    assert fetch.current_exit(fetch.PAGE, 0, now=100.0 + config.WALMART_BLOCK_HOLD_S + 1) == "direct"


def test_exit_ladder_without_fallbacks(wired, monkeypatch):
    wired([])
    monkeypatch.setattr(config, "WALMART_FALLBACK_EXITS", ())
    fetch.hold_own_address(now=100.0)
    assert fetch.exits(fetch.PAGE) == ["direct"] and fetch.current_exit(fetch.PAGE, 2, now=101.0) == "direct"


def test_product_page_keeps_one_session_on_the_own_address(wired):
    state = wired([Response(html("product_12516374178_variants")), Response(html("product_10450114_grocery"))])
    first = fetch.fetch_product("12516374178")
    second = fetch.fetch_product("10450114")
    assert first.status == 200 and first.data["page"] == "/ip/[...itemParams]" and second.status == 200
    assert state["exits"] == ["direct"] and len(state["sessions"]) == 1          # keep-alive: one session, two requests
    assert state["sessions"][0].cookies.cleared == 2                              # each one leaves as a first visit


def test_sessions_take_the_pinned_chrome_profile(wired):
    # curl_cffi 0.17's "chrome" (chrome152) is sent to "Robot or human?" on store pages; chrome150 passes (pod, 2026-12-01)
    state = wired([Response(html("store_5260")), Response(html("search_coffee_maker"))])
    fetch.fetch_store("5260")
    fetch.fetch_search("coffee maker")
    assert config.WALMART_IMPERSONATE == "chrome150" and fetch.IMPERSONATE == config.WALMART_IMPERSONATE
    assert state["profiles"] == ["chrome150", "chrome150"]


def test_list_page_takes_a_new_exit_per_call(wired):
    state = wired([Response(html("search_coffee_maker")), Response(html("search_no_result"))])
    fetch.fetch_search("coffee maker")
    fetch.fetch_search("zxqvjkwpflmn")
    assert state["exits"] == ["datacenter:isp", "datacenter:isp"] and len(state["sessions"]) == 2
    assert all(sess.closed for sess in state["sessions"])


def test_a_refusal_moves_the_call_down_the_exits(wired):
    state = wired([Response(html("refused_hold_tight_429"), status=429),
                   Response(html("refused_robot_or_human"), url="https://www.walmart.com/blocked?url=L2lwLzE="),
                   Response(html("product_12516374178_variants"))])
    page = fetch.fetch_product("12516374178")
    assert page.status == 200
    assert state["exits"] == ["direct", "datacenter:isp", "datacenter:clean-fast"]
    assert fetch._held_until > 0                                   # the own address is set aside for the other threads
    # the next call starts past the own address
    state["sessions"][-1].answers.append(Response(html("product_10450114_grocery")))
    fetch.fetch_product("10450114")
    assert state["exits"][-1] == "datacenter:isp"


def test_a_call_that_stays_refused_raises_blocked(wired):
    wired([Response(html("refused_hold_tight_429"), status=429)] * config.MAX_RETRIES)
    with pytest.raises(fetch.WalmartBlocked):
        fetch.fetch_search("laptop")


def test_transport_failure_is_retried(wired):
    state = wired([ConnectionError("reset"), Response(html("store_5260"))])
    assert fetch.fetch_store("5260").status == 200
    assert state["exits"] == ["direct", "datacenter:isp"] and fetch._held_until == 0.0      # not a refusal: no hold


def test_a_page_without_its_data_is_retried(wired):
    # HTTP 200 without props.pageProps.initialData: a page the site failed to build (every page read here,
    # its not-found pages included, carries it)
    state = wired([Response(html("seller_reviews_unknown_sort")), Response(html("seller_101077439"))])
    page = fetch.fetch_seller("101077439")
    assert page.status == 200 and page.data["props"]["pageProps"]["initialData"]["seller"]["catalogSellerId"] == "101077439"
    assert state["exits"] == ["direct", "datacenter:isp"] and fetch._held_until == 0.0      # a failure, not a refusal
    wired([Response(html("seller_reviews_unknown_sort"))] * config.MAX_RETRIES)
    with pytest.raises(fetch.WalmartUpstreamError, match="without its data") as error:
        fetch.fetch_seller("101077439")
    assert not isinstance(error.value, fetch.WalmartBlocked)
    # the site's own /404 page has no such data either, and is a not-found: it comes back as it is
    wired([Response(html("product_not_found_410"), status=410)])
    assert fetch.fetch_product("1").status == 410


def test_a_landing_page_and_a_page_off_the_site_come_back_unretried(wired):
    # /browse/4171 ends on the landing page /cp/toys/4171: its data is in initialTempoData, not initialData
    state = wired([Response(html("category_landing_toys_4171"), url="https://www.walmart.com/cp/toys/4171")])
    page = fetch.fetch_category("4171")
    assert page.status == 200 and page.link == "https://www.walmart.com/cp/toys/4171"
    assert page.data["props"]["pageProps"]["initialTempoData"] and len(state["sessions"]) == 1
    # /browse/5426 (Photo Center) ends on photos3.walmart.com: no page of this site, no refusal, no hold
    wired([Response("<html></html>", url="https://photos3.walmart.com/")])
    assert fetch.fetch_category("5426") == fetch.Page(200, None, "https://photos3.walmart.com/")
    assert len(state["sessions"]) == 2 and fetch._held_until == 0.0      # one more call: not asked again


def test_not_found_pages_come_back_unretried(wired):
    state = wired([Response(html("product_not_found_404"), status=404), Response(html("seller_not_found"), status=404)])
    assert fetch.fetch_product("99999999999").status == 404
    assert fetch.fetch_seller("999999999").status == 404
    assert len([c for s in state["sessions"] for c in s.calls]) == 2


# ---- the JSON calls ------------------------------------------------------------------

def test_offers_call(wired):
    state = wired([Response(raw("offers_12516374178"))])
    payload = fetch.fetch_offers("12516374178")
    assert len(payload["data"]["product"]["allOffers"]) == 9
    link, headers = state["sessions"][0].calls[0]
    parts = urlsplit(link)
    assert parts.path == "/orchestra/home/graphql/GetAllSellerOffers/" + config.WALMART_QUERY_IDS["GetAllSellerOffers"]
    assert json.loads(parse_qs(parts.query)["variables"][0]) == {"itemId": "12516374178", "isSubscriptionEligible": False}
    assert headers["x-apollo-operation-name"] == "GetAllSellerOffers" and headers["referer"] == "https://www.walmart.com/ip/12516374178"


def test_stores_call(wired):
    state = wired([Response(raw("stores_search_72712")), Response(raw("stores_search_72712"))])
    fetch.fetch_stores(zip_code="72712", radius=25)
    fetch.fetch_stores(latitude=30.2672, longitude=-97.7431, radius=100)
    first, second = [json.loads(parse_qs(urlsplit(c[0]).query)["variables"][0])["input"] for s in state["sessions"] for c in s.calls]
    assert first == {"postalCode": "72712", "nodeTypes": ["STORE"], "accessTypes": fetch.STORE_ACCESS_TYPES, "radius": 25}
    assert second["latitude"] == 30.2672 and second["longitude"] == -97.7431 and "postalCode" not in second and second["radius"] == 100
    assert state["sessions"][0].calls[0][1]["referer"] == "https://www.walmart.com/store-finder?location=72712"


def test_stores_call_refused_by_the_site(wired):
    wired([Response(raw("stores_search_radius_error"))])
    with pytest.raises(fetch.WalmartBadRequest, match="SEARCH_RADIUS"):
        fetch.fetch_stores(zip_code="10001", radius=100)


def test_suggestions_call(wired):
    state = wired([Response(raw("suggestions_coff"))])
    assert len(fetch.fetch_suggestions("coffee m", 20)["queries"]) == 10
    link, headers = state["sessions"][0].calls[0]
    assert link == "https://www.walmart.com/typeahead/v3/complete?term=coffee%20m&num=20"
    assert "x-apollo-operation-name" not in headers and headers["x-o-platform"] == "rweb"


# ---- the query ids -------------------------------------------------------------------

def test_find_query_id_and_script_links():
    script = ('let r={type:"query",name:"GetAllSellerOffers",hash:"' + "a" * 64 + '"},t=function(e){};'
              'let u={type:"query",name:"nearByNodes",hash:"' + "b" * 64 + '"}')
    assert fetch.find_query_id("GetAllSellerOffers", script) == "a" * 64
    assert fetch.find_query_id("nearByNodes", script) == "b" * 64
    assert fetch.find_query_id("storeFinderNearbyNodesQuery", script) is None and fetch.find_query_id("x", None) is None
    links = fetch.script_links(html("product_12516374178_variants"))
    assert len(links) > 100 and len(set(links)) == len(links)
    assert all(link.startswith("https://") and "/_next/static/" in link and link.endswith(".js") for link in links)
    assert fetch.script_links("") == []


def test_an_unknown_query_id_is_read_again_from_the_scripts(wired, monkeypatch):
    not_found = '{"errors":[{"message":"PersistedQueryNotFound","extensions":{"code":"PERSISTED_QUERY_NOT_FOUND"}}]}'
    page = '<script src="https://i5.walmartimages.com/dfw/x/v2/en-US/_next/static/chunks/35247-abc.js"></script>' + html("product_12516374178_variants")
    state = wired([Response(not_found), Response(page), Response(raw("offers_single_seller"))])
    new_id = "c" * 64
    seen = []

    def read_script(link):
        seen.append(link)
        return 'x={type:"query",name:"GetAllSellerOffers",hash:"%s"}' % new_id if "35247-abc" in link else "nothing here"
    monkeypatch.setattr(fetch, "_read_script", read_script)
    payload = fetch.fetch_offers("21454107471")
    assert len(payload["data"]["product"]["allOffers"]) == 1
    links = [c[0] for s in state["sessions"] for c in s.calls]
    assert config.WALMART_QUERY_IDS["GetAllSellerOffers"] in links[0]
    assert links[1] == "https://www.walmart.com/ip/21454107471"            # the page of the product being asked about
    assert f"/GetAllSellerOffers/{new_id}?" in links[2]
    assert fetch._query_ids.peek("GetAllSellerOffers").value == new_id and seen
    # the stores query was not touched
    assert fetch._query_ids.peek("storeFinderNearbyNodesQuery").value == config.WALMART_QUERY_IDS["storeFinderNearbyNodesQuery"]


def test_a_query_the_site_still_refuses_fails(wired, monkeypatch):
    not_found = '{"errors":[{"message":"PersistedQueryNotFound","extensions":{"code":"PERSISTED_QUERY_NOT_FOUND"}}]}'
    page = '<script src="https://i5.walmartimages.com/_next/static/chunks/1-a.js"></script>'
    wired([Response(not_found), Response(page + html("store_5260")), Response(not_found)] * config.MAX_RETRIES)
    monkeypatch.setattr(fetch, "_read_script", lambda link: 'name:"storeFinderNearbyNodesQuery",hash:"%s"' % ("d" * 64))
    with pytest.raises(fetch.WalmartUpstreamError, match="no longer knows"):
        fetch.fetch_stores(zip_code="72712")

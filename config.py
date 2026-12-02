"""Configuration for the Walmart Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT            port the API listens on (default 8000)
    WALMART_PROXY   proxy URL for every request, e.g. http://user:pass@host:port
                    (default: none, requests go out from your own connection).
                    Your own connection is enough for products, reviews,
                    offers, sellers and stores. Walmart rate-limits search,
                    category, deal and seller-product pages per address, so
                    for many of those set a datacenter proxy.
    CACHE           0 fetches anew on every call (default 1: an answer is kept in memory for
                    a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

WALMART_PROXY = os.environ.get("WALMART_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
MAX_RETRIES = 3
RETRY_BACKOFF = 2
WALMART_BLOCK_HOLD_S = 300
WALMART_EXIT = WALMART_PROXY      # the exit every session leaves through: your proxy, or direct
WALMART_FALLBACK_EXITS = ()
WALMART_IMPERSONATE = 'chrome150'
WALMART_LIST_EXIT = WALMART_PROXY      # the service's 'datacenter:isp' exit: in a direct run, your proxy, or direct
WALMART_SAMPLE_ITEM = '12516374178'
WALMART_APP_VERSION = "usweb-1.327.8-aee5b62b3a0b12eea2589717bd9378eef5b3ed98-D32147r"   # the site's release, sent as x-o-platform-version on its JSON calls until a page has printed the current one (every page does)
WALMART_QUERY_IDS = {   # the sha256 the site's scripts name for each persisted GraphQL query; an id the site no longer knows is read again from the page's scripts
    "GetAllSellerOffers": "a7ea759bd71585427be5fffd34326a399c017f162cae893fc3e8c9d00cdcb34c",
    "storeFinderNearbyNodesQuery": "d99972cb2bebae830d3024353653c48d935f157bb846c0980e7ab0ab4b744e98",
}

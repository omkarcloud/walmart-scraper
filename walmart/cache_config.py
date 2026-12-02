"""Cache TTL per /walmart/* surface (cache.py, keyed on the validated
params). Prices, deal labels and stock move during the day; reviews,
sellers, categories and stores move slowly.
"""
from datetime import timedelta

# products/search, categories/products, deals/list, sellers/products: rows
# carry prices, stock and deal labels, which the site changes through the day
LISTING_CACHE = timedelta(minutes=30)
# the product record behind products/details: price, stock, delivery dates
PRODUCT_CACHE = timedelta(minutes=30)
# products/offers: marketplace offers come and go with single units
OFFERS_CACHE = timedelta(minutes=15)
# products/reviews pages: a busy product gains a few dozen reviews a day
REVIEWS_CACHE = timedelta(hours=3)
# products/suggestions: the suggestion index follows searches over days
SUGGESTIONS_CACHE = timedelta(hours=12)
# categories/list: the tree moves with merchandising changes
CATEGORIES_CACHE = timedelta(hours=24)
# sellers/details and sellers/reviews: a rating and a few new reviews a day
SELLER_CACHE = timedelta(hours=6)
# a seller's 32-character code (the search filter takes it): it never changes
SELLER_CODE_CACHE = timedelta(days=30)
# stores/search and stores/details: hours, services, phone; fuel prices move daily
STORES_CACHE = timedelta(hours=12)
# the item id behind a product's letter id: it never changes
ITEM_ID_CACHE = timedelta(days=30)

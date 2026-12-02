"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from walmart import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # a product's full record: price, was-price, rating, specs, variants, seller, stock and top reviews
    save("products_details.json", run(schemas.ProductsDetailsSchema, api.products_details, product='265952442'))

    # what the search box suggests for "airp"
    save("products_suggestions.json", run(schemas.ProductsSuggestionsSchema, api.products_suggestions, query='airp'))

    # the first 40 products for "airpods", with the filters the page offers
    save("products_search.json", run(schemas.ProductsSearchSchema, api.products_search, query='airpods'))

    # every seller's offer on Apple AirPods 4, with the lowest price
    save("products_offers.json", run(schemas.ProductsOffersSchema, api.products_offers, product='11381374703'))

    # the stores nearest Mountain View, CA (94043), nearest first
    save("stores_search.json", run(schemas.StoresSearchSchema, api.stores_search, zip='94043'))

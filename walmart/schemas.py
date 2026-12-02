"""Marshmallow request schemas for every /walmart/* route.

ONE param per input (never a sibling `url` / `id` pair):

    product    an item id (12516374178), a product id (2ZRAMD27J84J) OR a
               walmart.com product link
    category   a category id (3944_1089430) OR a walmart.com category link
    seller     a seller id (101077439) OR a walmart.com seller link; the
               search filter also takes the 32-character seller code
    store      a store number (5260) OR a walmart.com store link
    zip        a US ZIP code, five digits

The listing routes (products/search, categories/products, deals/list)
share page, sort, min_price / max_price, brand, condition, rating,
deal_type, retailer, in_stock, in_store, delivery and `filter`, which
takes any other filter a result page returns as comma-separated
facet:value pairs (deals/list has no in_store: on the deals page it leads
to another page). A page holds 40 products (60 on the deals page).
"""
from marshmallow import ValidationError, fields, validates_schema

from schema_fields import (BaseSchema, ChoiceField, CommaListField, Flag, LimitField, PageField,
                           PositiveInt, Price, QueryField, RefField, StrippedString)
from scraper_utils.schema import max_length as _max_length
from walmart import refs

MAX_PAGE = refs.MAX_LISTING_PAGE            # the highest page number the site prints; past the end is an empty page
MAX_REVIEWS_PAGE = refs.MAX_REVIEWS // refs.REVIEWS_PAGE_SIZE     # 1000: the site's own last page link
MAX_SELLER_REVIEWS_PAGE = 1000
MAX_BRANDS = 10
MAX_FILTERS = 10


class ProductRefField(RefField):
    resolver = staticmethod(refs.resolve_product)


class CategoryRefField(RefField):
    resolver = staticmethod(refs.resolve_category)


class SellerRefField(RefField):
    resolver = staticmethod(refs.resolve_seller)


class SellerFilterField(RefField):
    resolver = staticmethod(refs.resolve_seller_filter)


class StoreRefField(RefField):
    resolver = staticmethod(refs.resolve_store)


class ZipField(RefField):
    """A US ZIP code, five digits (ZIP+4 is cut to five)."""
    resolver = staticmethod(refs.resolve_zip)


class DefaultedChoice(ChoiceField):
    """A choice whose empty value means its default, as a missing one does
    (StrippedString hands back None for `?sort=`)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None and isinstance(self.load_default, str):
            return self.load_default
        return value


class FacetFilterField(fields.Field):
    """'facet:value, facet:value' -> [(facet, value)] over the filters a
    result page returns (a filter's `facet` and a value's `value`). A
    filter that has a param of its own is refused here, so one filter is
    never given twice."""

    def __init__(self, max_items=MAX_FILTERS, **kwargs):
        kwargs.setdefault("load_default", None)
        super().__init__(**kwargs)
        self.max_items = max_items

    def _deserialize(self, value, attr, data, **kwargs):
        pairs = []
        for raw in str(value).split(","):
            item = raw.strip()
            if not item:
                continue
            name, sep, val = item.partition(":")
            name, val = name.strip(), val.strip()
            if not sep or not name or not val:
                raise ValidationError(f"'{item}' must be facet:value (e.g. color:Red).")
            if "||" in item:
                raise ValidationError("Separate filters with a comma.")
            if name in refs.NAMED_FACETS:
                raise ValidationError(f"'{name}' has a param of its own: use {refs.NAMED_FACETS[name]}.")
            if (name, val) not in pairs:
                pairs.append((name, val))
        if not pairs:
            return None
        if len(pairs) > self.max_items:
            raise ValidationError(f"At most {self.max_items} filters.")
        return pairs


class RatingsField(CommaListField):
    """'1,2' -> [1, 2]: the star ratings to keep."""

    def __init__(self, **kwargs):
        super().__init__(allowed=["1", "2", "3", "4", "5"], max_items=5, **kwargs)

    def _deserialize(self, value, attr, data, **kwargs):
        items = super()._deserialize(value, attr, data, **kwargs)
        return sorted(int(i) for i in items) if items else None


def _product_field():
    return ProductRefField(metadata={"description": "item id (12516374178), product id (2ZRAMD27J84J) or a walmart.com product link"})


def _seller_field():
    return SellerRefField(metadata={
        "description": "seller id: the seller.id of a product (101077439), or a walmart.com seller link"})


def _sort_field():
    return DefaultedChoice(dict(refs.SORTS), load_default=refs.SORTS["best_match"], metadata={
        "description": "best_match (default), price_low, price_high, best_seller, rating_high or new"})


# ---- listings ------------------------------------------------------------------------

class _ListingSchema(BaseSchema):
    page = PageField(max_page=MAX_PAGE, metadata={
        "description": "page number, from 1; the site serves about the first 400 results of a search or a category"})
    sort = _sort_field()
    min_price = Price(metadata={"description": "lowest price in US dollars"})
    max_price = Price(metadata={"description": "highest price in US dollars"})
    brand = CommaListField(upper=False, max_items=MAX_BRANDS, metadata={
        "description": "one or more brands as the site writes them, comma-separated (Keurig, Ninja)"})
    condition = ChoiceField(dict(refs.CONDITIONS), metadata={"description": "new, restored or pre_owned"})
    rating = ChoiceField(dict(refs.RATINGS), metadata={
        "description": "customer rating band: 4-5 (4 stars and up) or 3-3.9"})
    deal_type = ChoiceField(dict(refs.DEAL_TYPES), metadata={
        "description": "rollback, clearance, reduced_price, or all (every deal)"})
    retailer = ChoiceField(dict(refs.RETAILERS), metadata={
        "description": "walmart (sold by Walmart), pro_sellers or fulfilled_by_walmart (marketplace sellers "
                       "whose orders Walmart ships)"})
    in_stock = Flag(metadata={"description": "true: leave out products that are out of stock"})
    in_store = Flag(metadata={"description": "true: only products sold in the store"})
    delivery = ChoiceField(dict(refs.DELIVERY), metadata={
        "description": "today, tomorrow or two_days: only products that arrive by then"})
    filter = FacetFilterField(metadata={
        "description": "any other filter a result page returns, as comma-separated facet:value pairs "
                       "(color:Red, features:Programmable)"})

    @validates_schema
    def _price_range(self, data, **kwargs):
        low, high = data.get("min_price"), data.get("max_price")
        if low is not None and high is not None and low > high:
            raise ValidationError("min_price is higher than max_price.", "min_price")


class ProductsSearchSchema(_ListingSchema):
    query = QueryField(metadata={"description": "search keywords, a brand, a model number or a UPC"})
    category = CategoryRefField(required=False, load_default=None, metadata={
        "description": "search inside this category: a category id or a walmart.com category link"})
    seller = SellerFilterField(required=False, load_default=None, metadata={
        "description": "only products of this seller: a seller id (101077439), a seller link or the "
                       "32-character seller.code of a product"})


class CategoriesProductsSchema(_ListingSchema):
    category = CategoryRefField(metadata={
        "description": "category id (3944_1089430) or a walmart.com category link; its subcategories are included"})


class DealsListSchema(_ListingSchema):
    category = CategoryRefField(required=False, load_default=None, metadata={
        "description": "only deals in this department: a category id or link; without it, every department"})
    page = PageField(max_page=MAX_PAGE, metadata={"description": "page number, from 1 (60 deals a page)"})
    deal_type = ChoiceField({k: v for k, v in refs.DEAL_TYPES.items() if k != "all"}, metadata={
        "description": "only deals of this kind: rollback, clearance or reduced_price"})
    filter = FacetFilterField(metadata={
        "description": "any other filter the deals page returns, as comma-separated facet:value pairs"})
    sort = DefaultedChoice(dict(refs.DEAL_SORTS), load_default=refs.SORTS["best_match"], metadata={
        "description": "best_match (default), price_high, best_seller, rating_high or new"})

    class Meta(BaseSchema.Meta):
        # The deals page's in-store toggle leads to another page (Seasonal >
        # In-Store, where 11 of 34 rows were deals, 2026-12-01): not a filter
        # of this list.
        exclude = ("in_store",)


# ---- products ------------------------------------------------------------------------

class ProductsDetailsSchema(BaseSchema):
    product = _product_field()


class ProductsOffersSchema(BaseSchema):
    product = _product_field()


class ProductsReviewsSchema(BaseSchema):
    product = _product_field()
    page = PageField(max_page=MAX_REVIEWS_PAGE, metadata={
        "description": "page number, from 1; the site pages through the first 10,000 reviews of a filter set"})
    limit = LimitField(default=20, max_size=refs.MAX_REVIEWS_LIMIT, metadata={"description": "reviews per page, up to 50"})
    sort = DefaultedChoice(dict(refs.REVIEW_SORTS), load_default=refs.REVIEW_SORTS["relevancy"], metadata={
        "description": "relevancy (default), newest, oldest, helpful, rating_high or rating_low"})
    rating = RatingsField(metadata={"description": "only reviews with these star ratings, comma-separated (1,2)"})
    verified = Flag(metadata={"description": "true: only reviews by verified purchasers"})
    aspect = StrippedString(load_default=None, validate=_max_length(12), metadata={
        "description": "only reviews about one aspect: an id from the answer's summary.aspects (48)"})

    @validates_schema
    def _aspect_is_an_id(self, data, **kwargs):
        aspect = data.get("aspect")
        if aspect is not None and not aspect.isdigit():
            raise ValidationError("Must be an aspect id from summary.aspects (48).", "aspect")


class ProductsSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=100, metadata={"description": "the start of a search term"})
    limit = LimitField(default=10, max_size=refs.MAX_SUGGESTIONS, metadata={
        "description": f"suggestions to return, up to {refs.MAX_SUGGESTIONS} (the site may have fewer)"})


# ---- categories ----------------------------------------------------------------------

class CategoriesListSchema(BaseSchema):
    category = CategoryRefField(required=False, load_default=None, metadata={
        "description": "a category id or link: answers that category with the categories under it; "
                       "without it, the departments"})


# ---- sellers -------------------------------------------------------------------------

class SellersDetailsSchema(BaseSchema):
    seller = _seller_field()


class SellersReviewsSchema(BaseSchema):
    seller = _seller_field()
    page = PageField(max_page=MAX_SELLER_REVIEWS_PAGE, metadata={"description": "page number, from 1 (10 reviews a page)"})
    sort = DefaultedChoice(dict(refs.SELLER_REVIEW_SORTS), load_default=refs.SELLER_REVIEW_SORTS["newest"], metadata={
        "description": "newest (default), oldest, rating_high or rating_low"})


class SellersProductsSchema(BaseSchema):
    seller = _seller_field()
    page = PageField(max_page=MAX_PAGE * 2, metadata={"description": "page number, from 1 (40 products a page)"})
    sort = DefaultedChoice(dict(refs.SELLER_PRODUCT_SORTS), load_default=refs.SORTS["best_match"], metadata={
        "description": "best_match (default), price_low, price_high or best_seller"})


# ---- stores --------------------------------------------------------------------------

class StoresSearchSchema(BaseSchema):
    zip = ZipField(required=False, load_default=None, metadata={
        "description": f"US ZIP code: the stores come nearest first, up to {refs.MAX_STORES}"})
    latitude = fields.Float(load_default=None, metadata={"description": "latitude of a point, with longitude, instead of zip"})
    longitude = fields.Float(load_default=None, metadata={"description": "longitude of a point, with latitude, instead of zip"})
    radius = PositiveInt(max_value=refs.MAX_RADIUS, load_default=refs.DEFAULT_RADIUS, metadata={
        "description": f"search radius in miles (default {refs.DEFAULT_RADIUS}, up to {refs.MAX_RADIUS})"})

    @validates_schema
    def _one_place(self, data, **kwargs):
        has_point = data.get("latitude") is not None or data.get("longitude") is not None
        if data.get("zip") and has_point:
            raise ValidationError("Give a zip, or a latitude and a longitude, not both.", "zip")
        if not data.get("zip") and not has_point:
            raise ValidationError("Give a zip (72712), or a latitude and a longitude.", "zip")
        if has_point:
            lat, lng = data.get("latitude"), data.get("longitude")
            if lat is None or lng is None:
                raise ValidationError("latitude and longitude go together.", "latitude")
            if not -90 <= lat <= 90:
                raise ValidationError("Must be between -90 and 90.", "latitude")
            if not -180 <= lng <= 180:
                raise ValidationError("Must be between -180 and 180.", "longitude")


class StoresDetailsSchema(BaseSchema):
    store = StoreRefField(metadata={"description": "store number (5260) or a walmart.com store link"})

"""Validated, shareable catalog filters; money stays Decimal and SQL is code-owned."""
from dataclasses import dataclass, field
from decimal import Decimal
import re

from backend.search import MAX_QUERY_LENGTH

SORT_OPTIONS = (('price_asc', 'Price: low to high'), ('price_desc', 'Price: high to low'),
                ('newest', 'Newest first'))
ORDER_BY = {'price_asc': 'p.price ASC, p.product_id ASC',
            'price_desc': 'p.price DESC, p.product_id DESC',
            'newest': 'p.listed_at DESC, p.product_id DESC'}
CONDITIONS = ('New', 'Like New', 'Good', 'Fair')


@dataclass
class CatalogFilters:
    min_price: str = ''
    max_price: str = ''
    condition: str = ''
    sort: str = 'price_asc'
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    errors: dict = field(default_factory=dict)

    def query(self):
        return {key: getattr(self, key) for key in ('min_price','max_price','condition','sort')
                if getattr(self,key) and (key != 'sort' or self.sort != 'price_asc')}

    def sql(self):
        clauses, values = [], []
        if self.minimum is not None:
            clauses.append('p.price >= ?'); values.append(self.minimum)
        if self.maximum is not None:
            clauses.append('p.price <= ?'); values.append(self.maximum)
        if self.condition in CONDITIONS:
            clauses.append('p.item_condition = ?'); values.append(self.condition)
        if self.errors:
            clauses.append('FALSE')
        return clauses, values

    @property
    def order_by(self):
        return ORDER_BY.get(self.sort, ORDER_BY['price_asc'])


def parse(args):
    result = CatalogFilters(**{key: args.get(key, '').strip() for key in ('min_price','max_price','condition')},
                            sort=args.get('sort','price_asc'))
    for key, target in (('min_price','minimum'), ('max_price','maximum')):
        raw = getattr(result,key)
        if raw:
            if not re.fullmatch(r'[0-9]{1,8}(?:[.,][0-9]{1,2})?', raw):
                result.errors[key] = 'Enter a price from 0 to 99,999,999.99 with up to two decimal places.'
            else:
                setattr(result,target,Decimal(raw.replace(',','.')))
    if result.minimum is not None and result.maximum is not None and result.minimum > result.maximum:
        result.errors['max_price'] = 'The maximum price must be greater than or equal to the minimum price.'
    if result.condition and result.condition not in CONDITIONS:
        result.errors['condition'] = 'Choose a valid item condition.'
    if result.sort not in ORDER_BY:
        result.errors['sort'] = 'Choose a valid sorting option.'
    if len(args.get('q', '').strip()) > MAX_QUERY_LENGTH:
        result.errors['q'] = f'Keep your search within {MAX_QUERY_LENGTH} characters.'
    return result


def literal_search(text):
    """ILIKE parameter with literal %, _ and !; no user SQL is interpolated."""
    return '%' + text.replace('!','!!').replace('%','!%').replace('_','!_') + '%'


def return_values(form):
    args = {key: form.get('return_'+key,'') for key in ('min_price','max_price','condition')}
    args['sort'] = form.get('return_sort','price_asc')
    return parse(args).query()

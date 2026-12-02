# Smart Search Improvements

Author: Daulet Tanirberdi

## Previous search

Before this update, catalog search in `backend/app.py` had these problems:

- It used case-sensitive `LIKE` instead of `ILIKE`.
- It searched the whole query as one phrase, so changing word order found nothing.
- Extra spaces inside the query were not cleaned.
- Special characters like `%`, `_`, and `\` were not escaped.
- All matching items had the same rank, so a match in the description could appear before a match in the title.
- Very long queries or queries with many words had no word-count limit.

## Smart Search improvements

The search logic is now in `backend/search.py` and used in `catalog()` in `backend/app.py`:

- **Case-insensitive search (`ILIKE`)**: works for English, Russian, and Kazakh text.
- **Multi-word search in any order**: the query is split into words, and every word must match at least one field (`product_name`, `description`, `category_name`, or `seller` name).
- **Partial matches**: searching `calc` still finds `Scientific Calculator`.
- **Extra spaces**: leading, trailing, and repeated spaces are removed.
- **Relevance ranking**:
  1. Available items always come first.
  2. Exact match in the product name.
  3. Prefix match in the product name.
  4. Phrase match in the product name.
  5. All search words present in the product name.
  6. More search words in the product name.
  7. Search words in category or seller name before description-only matches.
  8. Price and product ID as the final tie-breaker.
- **Safe limits**: queries longer than 200 characters (aligned with `backend/catalog_filters.py`), queries with more than 8 words, or queries with NUL bytes return no results instead of showing the whole catalog.

## Compatibility with new catalog filters

Smart Search works together with all filters in `backend/catalog_filters.py` and `catalog()`:

- `category`, `status`, `scope` (`mine`, `liked`, `booked`)
- `min_price`, `max_price`, `condition`
- `sort` (`price_asc`, `price_desc`, `newest`)
- Filter chips, validation errors, `Hot Offers`, cart, likes, bookings, ratings, and RU/KZ/EN translations.

When the user selects `price_desc` or `newest`, that sort order is used. When the search query is empty, the standard catalog sort order is preserved.

## Database and security

- All SQL conditions and `ORDER BY` expressions use parameterized queries (`?` placeholders converted to `%s` in `backend/database.py`).
- Special pattern characters (`\`, `%`, `_`) are escaped with `ESCAPE '\'`.
- Existing `GROUP BY`, `LEFT JOIN`, and `LATERAL JOIN` optimizations in `catalog()` are preserved.
- In-process caching (`_CACHE`) only caches the default guest catalog when there is no search query and no active filters, so different search queries do not receive wrong cached results.

## Test results

All tests were run against isolated local PostgreSQL instances:

- **Clean `origin/main` (`cb9e54e`)**: 175 tests ran, 175 passed, 0 failed, 0 errors, 0 skipped.
- **Adapted `feature/smart-search`**: 190 tests ran, 190 passed, 0 failed, 0 errors, 0 skipped (175 existing tests + 15 tests in `tests/test_search.py`).

## Known limitations

- **Default `sort=price_asc` from the HTML form**: `frontend/templates/catalog.html` always sends `sort=price_asc` as the first selected option when the search form is submitted. Because `frontend/` was not changed, the backend cannot tell apart "default form submit" and "user explicitly chose `price_asc`". For `price_asc` during a search, relevance ranking is used (with `p.price ASC, p.product_id ASC` as tie-breaker). Explicit `price_desc` and `newest` override relevance.
- **Out of scope**: fuzzy search (typo tolerance), `pg_trgm`, autocomplete, and pagination are not included in this stage.

## How to run and test locally

1. Activate the virtual environment and set your local PostgreSQL URLs:
   ```bash
   export DATABASE_URL="postgresql://<user>@127.0.0.1:5432/<local_db>"
   export TEST_DATABASE_URL="postgresql://<user>@127.0.0.1:5432/<local_db>"
   ```
2. Run search tests:
   ```bash
   .venv/bin/python -m unittest tests/test_search.py -v
   ```
3. Run the full test suite:
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```
4. Start the local Flask server:
   ```bash
   .venv/bin/python app.py
   ```

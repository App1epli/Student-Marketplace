# Catalog search and filters

Implemented 2 December 2026 on `feature/catalog-search-filters`, based on
`2560060ec51e3b95bcb0ea97c92ef822ca6869d9` (fetched origin/main).

The original workspace contains unfinished price-negotiation work. It was left
unchanged. This feature uses the separate Git worktree
`/Users/aruzhanmedetkhan/Desktop/Student-Marketplace-Catalog-Search`, preserving the
team's merged database optimizations, profiles and loyalty features. No commit,
push, merge, production environment change or shared Neon access was performed.

## User-facing behavior

- Minimum/maximum KZT price, condition, existing category/status/search and sorting
  combine on the server. Bounds are inclusive. Empty bounds are unrestricted;
  zero is valid. Decimal values accept a dot or comma, at most two fractional digits.
- Sort by low/high price or newest publication; ties have deterministic product-ID
  order. The existing available-before-other-statuses grouping remains when viewing
  all statuses. Low price remains the default for compatibility.
- Search is case-insensitive across existing item, description, category and seller
  fields. `%`, `_` and `!` are treated literally, not as user wildcard instructions.
- Selected filter chips remove one criterion at a time. Reset restores normal
  defaults while retaining the user's mine/liked/booked section.
- Category changes, likes and catalog product ratings preserve selected criteria.
  Query parameters are shareable, bookmarkable and survive language changes.
- Result counts reflect actual filtered records. Empty results explain how to widen
  the search and offer reset. Invalid prices, reversed ranges, unknown conditions/
  sort values and oversized search text receive HTTP 400 with field-linked errors.
- The home hero and unrelated promoted-item strip are hidden while filters are active
  so the results match the selected criteria. Their ordinary unfiltered behavior
  remains unchanged.
- English/Russian/Kazakh strings, responsive fields, associated labels, error links,
  aria-invalid, native keyboard controls and 44px filter actions reuse the design system.
  User search text is not translated as an interface label.

## Implementation and scope

New `backend/catalog_filters.py` centralizes parsing, Decimal validation, whitelisted
SQL ordering, escaped literal search and form-return parameters. `backend/app.py`
adds bound WHERE parameters to the existing optimized catalog query. The merged
seller-rating join and existing indexes are retained. No new route, external service,
frontend dependency or schema migration is necessary. Filtering performs no database
writes; existing like/rating actions retain their authentication/CSRF protections.
Owner scoping for mine/liked/booked is preserved.

Files:

- New: `backend/catalog_filters.py`, `tests/test_catalog_filters.py`, this document.
- Modified: `backend/app.py`, `backend/locales/ru.json`, `backend/locales/kk.json`,
  `frontend/static/marketplace.css`, `frontend/templates/catalog.html`,
  `frontend/templates/marketplace_card.html`, `frontend/templates/stars.html`.

This change does not add drafts, change payment semantics, or integrate the unfinished
negotiation branch. Existing result loading remains unpaginated; the scope is catalog
filtering. Full-text/fuzzy search and saved-search alerts are future work.

## Verification

Baseline: 150 tests passed on isolated local PostgreSQL. Final result: 167 passed
(17 new), no failures/skips. Original test modules are unchanged.
New cases cover combined criteria, inclusive Decimal/comma bounds, independent/zero
bounds, real sorting/ties, case-insensitive/literal search, invalid input, category
links, chip/reset behavior, ownership scoping, preserving like/rating filters, escaping,
three languages and promoted-item visibility.

Logs: `/tmp/student-catalog-baseline.log`, `/tmp/student-catalog-final-tests.log`.
Browser verification includes combined Electronics/Good/2,000–6,000 filters with
high-to-low sorting (5,500 then 2,500), individual chip removal, reversed-range errors,
reset, empty results, language switching and responsive layouts. Local development
uses only `127.0.0.1:55446` databases `loyalty_catalog_test` and `loyalty_catalog_demo`.
Final run: 167 tests in 20.111 seconds, all passed. `git diff --check`, Python
compilation, locale JSON validation, feature-file secret scanning and the existing
static Vercel build passed. The build used an unreachable local database URL and
performed no database initialization. `/api/health` returned database OK.
Browser widths: EN desktop 1440, RU mobile 390, KK tablet 768; mobile/tablet document
width equaled viewport width. Screenshots are in `/tmp/student-catalog-screenshots/`.
No new frontend dependencies/JavaScript or production credentials were introduced.

## Local launch

The running local preview is `http://127.0.0.1:8006/#catalog`. The isolated demo DB
contains the project's existing sample data; loyalty demo mode is disabled.

From this worktree, with project dependencies available:

```sh
DATABASE_URL=postgresql://127.0.0.1:55446/loyalty_catalog_demo \
DATABASE_URL_UNPOOLED=postgresql://127.0.0.1:55446/loyalty_catalog_demo \
LOYALTY_DEMO_MODE=0 SECRET_KEY=local-catalog-demo HOST=127.0.0.1 PORT=8006 \
  python -m backend.app
```

Tests:

```sh
DATABASE_URL=postgresql://127.0.0.1:55446/loyalty_catalog_test \
DATABASE_URL_UNPOOLED=postgresql://127.0.0.1:55446/loyalty_catalog_test \
TEST_DATABASE_URL=postgresql://127.0.0.1:55446/loyalty_catalog_test \
LOYALTY_DEMO_MODE=0 SECRET_KEY=local-catalog-tests \
  python scripts/check_integration.py
```

The temporary PostgreSQL data path is recorded in `/tmp/student-catalog-pg-path`;
its server listens on localhost port 55446. Use your own isolated local database if
these temporary resources have been cleaned up. Never use the shared `.env` URL
for these initialization/tests.

## Release

No new migration or production variable is required. Deploy only after review and
explicit approval, with the base project's existing migrations already satisfied.
Rollback is application-only; this feature creates no persistent schema/data.
Suggested commit: `feat: add catalog price and condition filters with sorting`.
Suggested PR title: `Improve catalog discovery with filters, sorting and clear results`.

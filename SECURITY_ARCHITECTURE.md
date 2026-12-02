# Security and Database Architecture

This document records the security controls and database decisions used by the Student Marketplace. Zharas Sembayev (`ZharasSembayev`) wrote the original architecture documentation in [`0151c9f`](https://github.com/App1epli/Student-Marketplace/commit/0151c9f). The implementation credits below identify the contributors and commits that introduced or extended each control in this repository.

## 1. Application architecture

The project uses a server-rendered Flask application with PostgreSQL:

- `backend/app.py` contains HTTP routes, request validation, and application setup.
- `backend/auth.py` handles registration, login, logout, and the `login_required` access-control decorator.
- `backend/database.py` owns PostgreSQL connections, schema initialization, migrations, and the small SQL compatibility wrapper.
- `backend/payments.py` contains the purchase transaction and demo-payment checks.
- `backend/messaging.py` contains authenticated student-to-student conversations.
- `frontend/templates/` contains Jinja templates; `frontend/static/` contains browser assets.

The frontend does not connect directly to PostgreSQL. Requests go through Flask, which validates input and executes database operations.

| Implementation | Contributor and commit |
| --- | --- |
| Initial Python web application and SQLite database | Alis Tynyshtyk (`App1epli`), [`ae8a829`](https://github.com/App1epli/Student-Marketplace/commit/ae8a829) |
| Flask backend and frontend layout, PostgreSQL migration, and psycopg2 connection layer | Alis Tynyshtyk, [`54f923c`](https://github.com/App1epli/Student-Marketplace/commit/54f923c) |
| Authentication and authenticated messaging modules | Aruzhan (`medetkhanaruzhan`), [`e62db3d`](https://github.com/App1epli/Student-Marketplace/commit/e62db3d) |
| Initial simulated checkout and demo-card integration | Alis Tynyshtyk, [`654eff2`](https://github.com/App1epli/Student-Marketplace/commit/654eff2) and [`1b3817e`](https://github.com/App1epli/Student-Marketplace/commit/1b3817e) |

## 2. SQL injection prevention

Values from requests are passed separately from SQL statements using parameterized queries. `DatabaseConnection.execute()` converts the project's `?` placeholders to psycopg2 `%s` placeholders and passes the values as a separate `params` argument.

Safe pattern used by the application:

```python
row = conn.execute(
    "SELECT * FROM products WHERE product_id = ?",
    (product_id,),
).fetchone()
```

Do not build SQL by concatenating user input, for example:

```python
# Unsafe: do not use
query = "SELECT * FROM products WHERE product_name = '" + name + "'"
```

Parameterized queries keep user input as data rather than executable SQL. When a query needs a variable number of placeholders, the application builds only the placeholder marks and still passes all values separately (see `backend/cart.py`).

Alis Tynyshtyk implemented parameter binding in the PostgreSQL wrapper ([`54f923c`](https://github.com/App1epli/Student-Marketplace/commit/54f923c)). Erdaulet (`lonssses`) implemented the cart query with a variable number of placeholders ([`7f35cb0`](https://github.com/App1epli/Student-Marketplace/commit/7f35cb0)).

## 3. Database integrity decisions

The PostgreSQL schema enforces important rules even if an application route contains a bug:

- `PRIMARY KEY` identifies each student, product, category, and purchase.
- `FOREIGN KEY` keeps product sellers and buyers connected to existing students and products connected to existing categories.
- `UNIQUE` prevents duplicate student numbers/emails, duplicate purchases for one product, duplicate cart entries, and duplicate ratings by one student for one product.
- `CHECK` validates positive prices, allowed product conditions/statuses, rating values from 1 to 5, and valid payment values.
- Indexes support common catalog, seller, purchase-history, messaging, and cart lookups.

The schema and additive migrations are defined in `backend/database.py` and `backend/migrations/`. Migrations are tracked in `schema_migrations`, so an already-applied migration is not run again.

| Implementation | Contributor and commit |
| --- | --- |
| Initial PostgreSQL schema, base primary and foreign keys, student and purchase uniqueness, product and purchase checks, and base catalog, seller, and purchase indexes | Alis Tynyshtyk, [`54f923c`](https://github.com/App1epli/Student-Marketplace/commit/54f923c) |
| Migration runner, `schema_migrations` tracking, and demo-payment constraints | Alis Tynyshtyk, [`654eff2`](https://github.com/App1epli/Student-Marketplace/commit/654eff2) and [`1b3817e`](https://github.com/App1epli/Student-Marketplace/commit/1b3817e) |
| Messaging schema and indexes | Aruzhan, [`e62db3d`](https://github.com/App1epli/Student-Marketplace/commit/e62db3d) |
| Cart foreign keys, uniqueness, and indexes | Erdaulet, [`7f35cb0`](https://github.com/App1epli/Student-Marketplace/commit/7f35cb0) |
| Rating range and one rating per student per product | Alis Tynyshtyk, [`b3fb7a2`](https://github.com/App1epli/Student-Marketplace/commit/b3fb7a2) |
| Additional indexes and catalog SQL optimization in migration 013, with a later migration compatibility fix | Daulet Tanirberdi (`daulet-tn`), [`bfaf436`](https://github.com/App1epli/Student-Marketplace/commit/bfaf436) and [`51ed780`](https://github.com/App1epli/Student-Marketplace/commit/51ed780) |
| PostgreSQL connection pooling | Erdaulet, [`9a0ce35`](https://github.com/App1epli/Student-Marketplace/commit/9a0ce35) |

## 4. Purchase transaction and concurrency control

`backend/app.py` opens a database connection context for checkout. `DatabaseConnection.__exit__()` commits when the operation succeeds and rolls back when an exception occurs. Therefore, the purchase row and product status change belong to the same database transaction.

`backend/payments.py` performs the following checks and operations:

1. Validate product, buyer, payment method, and payment reference.
2. Lock the saved demo-card row with `SELECT ... FOR UPDATE` and verify that it belongs to the selected buyer and browser wallet.
3. Serialize reuse of a payment reference with a PostgreSQL transaction-level advisory lock.
4. Lock the product row with `SELECT ... FOR UPDATE`.
5. Verify that the product is still `Available`, the buyer exists, and the buyer is not the seller.
6. Insert the purchase and its payment/commission details.
7. Change the product status from `Available` to `Sold` and verify that exactly one row changed.

If an error occurs before commit, the connection context rolls back the transaction. The unique constraint on `purchases.product_id` is an additional database-level safeguard against duplicate purchases.

The listing withdrawal/restore route in `backend/app.py` also locks the product row with `FOR UPDATE`. This makes a status change coordinate with the purchase operation, which locks the same row.

| Implementation | Contributor and commit |
| --- | --- |
| Database context manager with commit and rollback, plus the unique purchase constraint | Alis Tynyshtyk, [`54f923c`](https://github.com/App1epli/Student-Marketplace/commit/54f923c) |
| Checkout validation, advisory locking and replay handling, product row locking, purchase insertion, and the guarded transition to `Sold` | Alis Tynyshtyk, [`654eff2`](https://github.com/App1epli/Student-Marketplace/commit/654eff2) |
| Demo-card row lock, buyer and browser-wallet ownership checks, and expiry validation | Alis Tynyshtyk, [`1b3817e`](https://github.com/App1epli/Student-Marketplace/commit/1b3817e) |
| Product row lock in the withdrawal and restore route | Alis Tynyshtyk, [`b3fb7a2`](https://github.com/App1epli/Student-Marketplace/commit/b3fb7a2) |
| Seller commission and payout calculation | Daulet Tanirberdi, [`38b2a66`](https://github.com/App1epli/Student-Marketplace/commit/38b2a66) |
| Booking ownership check during single-item checkout | Alis Tynyshtyk, [`27d2961`](https://github.com/App1epli/Student-Marketplace/commit/27d2961) |
| Reward redemption checks during checkout and payment replay | Aruzhan, [`481e49a`](https://github.com/App1epli/Student-Marketplace/commit/481e49a) |
| Offer-aware pricing and multi-item checkout | Erdaulet, [`9a0ce35`](https://github.com/App1epli/Student-Marketplace/commit/9a0ce35) and [`9cef70f`](https://github.com/App1epli/Student-Marketplace/commit/9cef70f) |

## 5. Authentication and access control

- Passwords are stored as Werkzeug password hashes, not as plaintext (`backend/auth.py`).
- Protected routes use `@login_required`.
- Seller-only listing changes compare the listing's `seller_id` with the logged-in student's ID.
- Seller reviews verify that the logged-in student is the buyer recorded in the purchase.
- Product ratings are unique per `(product_id, student_id)` and an update replaces that student's previous rating.
- Messaging routes require login and verify that the current student is the buyer or seller in the conversation.

Registration does not let a visitor claim an existing student record merely by entering its email. That case is rejected because the application does not yet have an independent student-ownership verification process.

| Implementation | Contributor and commit |
| --- | --- |
| Password hashing, registration and the existing-student email check, login, `@login_required`, and conversation participant checks | Aruzhan, [`e62db3d`](https://github.com/App1epli/Student-Marketplace/commit/e62db3d) |
| Seller ownership check for listing withdrawal and restore | Alis Tynyshtyk, [`b3fb7a2`](https://github.com/App1epli/Student-Marketplace/commit/b3fb7a2) |
| Ownership checks for additional listing management and promotion actions | Daulet Tanirberdi, [`fb025a6`](https://github.com/App1epli/Student-Marketplace/commit/fb025a6) and [`38b2a66`](https://github.com/App1epli/Student-Marketplace/commit/38b2a66) |
| Buyer ownership check for seller reviews | Alis Tynyshtyk, [`4746a16`](https://github.com/App1epli/Student-Marketplace/commit/4746a16) |
| Per-student product ratings and updates | Alis Tynyshtyk, [`b3fb7a2`](https://github.com/App1epli/Student-Marketplace/commit/b3fb7a2) |

## 6. Request, session, and upload protections

- Flask-WTF CSRF protection is enabled for state-changing form and JSON requests.
- Session cookies use `HttpOnly` and `SameSite=Lax`; the secure flag is enabled on Vercel.
- Flask uses an explicit environment `SECRET_KEY` when configured. Otherwise, the custom session interface creates and reuses a random key stored in PostgreSQL.
- Uploads are limited by request size, file count, individual file size, accepted image formats, and pixel count. Images are decoded and re-encoded as JPEG; original EXIF metadata is not retained (`backend/media.py`).
- Response headers include `X-Content-Type-Options: nosniff`.

| Implementation | Contributor and commit |
| --- | --- |
| Flask-WTF CSRF protection and reading `SECRET_KEY` from the environment | Aruzhan, [`e62db3d`](https://github.com/App1epli/Student-Marketplace/commit/e62db3d) |
| Explicit session cookie settings and PostgreSQL-backed fallback signing key | Alis Tynyshtyk, [`4746a16`](https://github.com/App1epli/Student-Marketplace/commit/4746a16) |
| Request and image limits, accepted image formats, JPEG re-encoding and EXIF removal | Alis Tynyshtyk, [`4746a16`](https://github.com/App1epli/Student-Marketplace/commit/4746a16) |
| `X-Content-Type-Options: nosniff` response header | Alis Tynyshtyk, [`54f923c`](https://github.com/App1epli/Student-Marketplace/commit/54f923c) |
| Failed-login rate limiting by IP address | Zharas Sembayev, [`e89c318`](https://github.com/App1epli/Student-Marketplace/commit/e89c318) |
| Login event tracking and admin-only Security Dashboard | Zharas Sembayev, [`da1829c`](https://github.com/App1epli/Student-Marketplace/commit/da1829c) |

## 7. Important demo limitation and future decision

The current checkout is explicitly a classroom demo: the buyer is selected in the checkout form and no real payment is processed. It must not be presented as production-grade identity or payment authorization. Before real deployment, checkout must derive the buyer ID from the authenticated session, payment must use a trusted payment provider, and authorization/rate-limiting/monitoring policies must be reviewed for the production threat model.

## 8. Verification

Run the existing automated checks from the repository root:

```powershell
python -m unittest discover -s tests -v
python scripts/build_static.py
```

The test suite includes CSRF checks, registration/login checks, ownership checks, purchase validation, payment replay handling, and a concurrent-purchase test that verifies only one competing purchase succeeds. Database integration tests require a separate `TEST_DATABASE_URL` test database.

| Test coverage | Contributor and commit |
| --- | --- |
| CSRF and registration, login, and logout | Aruzhan, [`e62db3d`](https://github.com/App1epli/Student-Marketplace/commit/e62db3d) |
| Listing withdrawal and restore ownership | Alis Tynyshtyk, [`b3fb7a2`](https://github.com/App1epli/Student-Marketplace/commit/b3fb7a2) |
| Additional listing management and promotion ownership coverage | Aruzhan, [`c10893f`](https://github.com/App1epli/Student-Marketplace/commit/c10893f) |
| Purchase validation, concurrent purchase, and payment replay | Alis Tynyshtyk, [`54f923c`](https://github.com/App1epli/Student-Marketplace/commit/54f923c) and [`654eff2`](https://github.com/App1epli/Student-Marketplace/commit/654eff2) |

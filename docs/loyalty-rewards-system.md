# Loyalty & Rewards System

## Feature and verified base

Implemented on `feature/loyalty-rewards-system`, based on approved commit
`c10893f9a5baab909558df5e9491f73f7a1d8c21`. The fetched remote main was
`27d29619ee24f2ab47c9e1ee25daa0c77189a163`. The approved integration base contains
the Plum & Apricot redesign, English/Russian/Kazakh catalogs, authentication,
messaging, RBAC/moderation, cart, bookings, and demo purchases. The historical
RBAC branch is not an ancestor, but its functionality is included in the base;
no branch merge was performed. Baseline verification established 72 passing tests.

The implementation adds a signed-in Rewards Dashboard, a sidebar account balance,
product cashback estimates, server-calculated checkout redemption, purchase reward
summaries, and controlled local demo refunds. Existing students, products,
purchases, credentials, and payment methods are reused. There is no second
identity, order, or payment system.

Existing unrelated changes to `.DS_Store` and the untracked
`STUDENT_MARKETPLACE_FEATURE_AUDIT.md` were preserved and are excluded from this
feature's proposed file list. No commit, push, merge, remote migration, or deployment
was performed. All database writes during development used local PostgreSQL.

## Operating modes

### Production (default)

Leave `LOYALTY_DEMO_MODE` unset or set it to `0`. Existing demo checkout remains
available with its original classroom behavior, but simulated payments cannot
spend or earn account rewards. A selected demo buyer is never an authenticated
reward identity. Guests can still use checkout without rewards.

The backend supports reward reservation for persisted `verified` purchases and
awarding after stored verified completion evidence. No browser route can set
verified completion, provide verification evidence, or increase balances.

**Real payment integration is not present in the existing project.** Before real
rewards can be used, a trusted payment adapter must:

1. Authenticate the provider event, independently verify its reference, currency
   (KZT), amount, buyer/order mapping, and successful completion.
2. Create/use the existing purchase, mark its reward mode `verified`, and reserve
   points through `reserve_redemption` while the order is pending. A simulated
   `Demo Card` method is not eligible for this mode.
3. Charge `reward_money_paid`, fund `reward_platform_subsidy` from the platform,
   and retain the existing full-price seller proceeds and commission.
4. In one database transaction, lock the purchase, persist
   `reward_verified_at` and a unique `reward_verification_reference`, transition
   `loyalty_state` to `completed`, and call `award_cashback`.
5. Invoke `reverse_rewards(..., demo_only=False, state=...)` only after a trusted
   provider cancellation/failure/refund has been verified. The public refund
   route never permits verified-mode refunds.

These are internal integration contracts, not proof that a payment provider has
been implemented or tested. The verified service path is tested using isolated,
synthetic database evidence; no real charge or refund was performed.

### Explicit isolated demo

`LOYALTY_DEMO_MODE=1` enables reward earning and spending for successful simulated
purchases made by the signed-in buyer. This setting alone does not grant balances.
Rewards begin at zero and are earned by checkout.

Both connection configuration and actual database server identity are checked:

- Configured host must be loopback or a local Unix socket.
- Database name must start with `loyalty_`.
- The connected PostgreSQL server address must be loopback (or a local socket).
- `VERCEL` must be unset/empty.

`backend.database.connect` enforces this before any application write, including
registration, session bootstrap, migrations and seeding. Remote hosts are rejected
before opening a connection; remote servers reached through a local tunnel are
rejected after a read-only identity check. The loyalty service checks the same
boundary. Never copy the demo database or its balances into production.

Demo purchases and ledger entries have persisted mode labels. The dashboard,
checkout, history and receipt clearly identify simulated activity. Disabling demo
mode cannot convert simulated purchases into verified purchases.

## Business rules and accounting

`backend/loyalty_rules.py` is the central policy definition. `RewardPolicy` defaults
to exact Decimal rates of `0.05` cashback and `0.30` maximum redemption. Configure
rates there, or inject another validated `RewardPolicy` into the service. There
are no required new production environment variables and no extra runtime
packages or external services.

- 1 integer point equals 1 KZT.
- Money is `Decimal` / PostgreSQL `NUMERIC(10,2)`; binary floats are rejected by
  reward calculation helpers. Existing cart aggregation now also uses Decimal.
- Maximum points = `floor(item price × redemption rate)`, limited by available
  account balance. Requested points must be a non-negative integer.
- Money payable = full item price minus redeemed points.
- Cashback = `floor(money payable × cashback rate)`. Both limits and awards round
  down independently to whole tenge; fractions are discarded, not carried over.
- Cashback is awarded only after successful server-confirmed completion in the
  applicable mode. Pending, failed, cancelled, historical/unrecorded and
  production simulated orders do not earn points.
- Self-purchases cannot earn rewards; regular checkout already rejects them.
- Points never expire in this version; there are no transfer or cash-withdrawal
  endpoints.
- Unique purchase/type and idempotency keys allow only one transaction of each
  type for a purchase, including refund/reversal retries.

| Full price | Redeemed | Buyer money paid | Cashback | Platform subsidy |
| --- | ---: | ---: | ---: | ---: |
| 10,000.00 KZT | 0 | 10,000.00 KZT | 500 | 0.00 KZT |
| 10,000.00 KZT | 3,000 | 7,000.00 KZT | 350 | 3,000.00 KZT |
| 99.99 KZT | 29 | 70.99 KZT | 3 | 29.00 KZT |

A reward discount is platform-funded. `purchases.agreed_price`, `platform_fee`,
`seller_payout` and `commission_rate` preserve their existing meanings. For the
10,000 KZT example with the existing 3% commission, seller payout remains 9,700
KZT and commission remains 300 KZT regardless of a 3,000-point discount.
`reward_money_paid=7000` plus `reward_platform_subsidy=3000` funds the original
10,000 KZT purchase. No real subsidy, settlement or money transfer occurs in demo.

Demo full refunds only adjust the reward ledger and `loyalty_state`; original
money, subsidy, commission and payout amounts remain historical audit values.
They are not a net settlement report. The product stays Sold and its original
purchase remains: the existing UNIQUE purchase/product relationship is preserved.
The receipt displays the refund status and purchase history adds a simulated
refund badge without changing the original payment-status filter semantics.

### Cashback already spent

A reversal always appends the full negative cashback entry, even if points have
already been spent. The stored balance may become negative, representing reward
debt, not withdrawable money. Available points are `max(balance, 0)`. No additional
redemption is permitted while debt exists. New earnings and restored points repay
the debt first. The UI explains the outstanding adjustment. Lifetime earned and
redeemed counters remain gross totals; refunded and reversed counters explain
the difference.

Example: earn 500, then redeem 500 against a 2,000 KZT item (earn 75). Reversing
the original 500 leaves balance −425 and available points 0. Earning another 500
brings available points to 75. History is never edited or deleted to hide debt.

## Database schema and consistency

Migration: `backend/migrations/011_loyalty_rewards.sql`, tracked by the existing
`schema_migrations` runner and its advisory migration lock.

`loyalty_accounts`: identity primary key; unique student foreign key; signed
balance; non-negative lifetime earned/redeemed/refunded/reversed counters; creation
and update timestamps. The database enforces:

```text
balance = total_earned - total_redeemed + total_refunded - total_reversed
```

Existing students are backfilled at zero. An AFTER INSERT student trigger creates
zero accounts for future registrations, including existing registration code.
No student record or credential is replaced.

`loyalty_transactions`: identity primary key; account/purchase foreign keys;
`EARN`, `REDEEM`, `REDEEM_REFUND`, or `CASHBACK_REVERSAL`; signed integer points;
controlled reason code; unique idempotency key; persisted demo/verified mode; UTC
instant. A unique `(purchase_id, transaction_type)` constraint prevents duplicate
rewards and adjustments. History is indexed by account and descending transaction
ID and paginated in pages of 20.

The existing purchase table receives reward mode/state, integer redemption,
integer expected cashback, snapshotted redemption limit, buyer money paid,
platform subsidy, verification timestamp and unique provider reference. Legacy
rows default to no reward enrollment and retain their payment status. A trigger
supplies `reward_money_paid=agreed_price` for legacy INSERT statements, preserving
checkout compatibility. Constraints enforce the subsidy, price and point limits.

Ledger insertion validates ownership, self-purchase exclusion, lifecycle, proof,
amounts and prior redemption/reversal links. An AFTER INSERT trigger locks the
account and atomically updates all counters. AFTER timing ensures a skipped
`ON CONFLICT DO NOTHING` insert cannot change a balance. UPDATE/DELETE on ledger
rows is rejected. Direct account updates and funded account creation are rejected.
Recorded purchase reward amounts are immutable once ledger activity exists;
terminal reward states cannot be reopened.

Every mutation locks the purchase first and its account second. This serializes
replays for one purchase and competing redemptions across purchases. Checkout,
stock change, reward reservation and award share one database transaction. A
failure rolls all of them back. Pending reservations can be restored by the
internal cancellation/failure service. The demo checkout completes synchronously,
so declining it leaves no reservation or purchase behind.

## Backend and UI flow

- `backend/loyalty_rules.py`: policy, strict validation, floor rounding, quotes.
- `backend/loyalty.py`: balance/history, purchase locks, redemption, completion,
  reversal, demo guards and authenticated blueprint.
- `backend/payments.py`: existing `complete_purchase` accepts validated optional
  points, creates the existing purchase, and enrolls eligible signed-in demo
  purchases. Retries with a different redemption are rejected.
- `backend/app.py`: registers the blueprint, supplies checkout context and reward
  receipt data, and protects account-linked receipts from other users/guests.
- `GET /rewards`: own balance, gross lifetime totals, adjustments, program rules,
  debt/empty states, paginated activity and eligible demo refund controls.
- `POST /rewards/quote/<product_id>`: CSRF-protected quote for the authenticated
  account using stored item prices. It never reserves or spends points.
- `POST /rewards/purchases/<purchase_id>/refund`: CSRF-protected, buyer-only,
  isolated-demo-only full reward refund. No real refund or manual-credit route.

The sidebar reuses the account summary instead of adding a profile page. Product
pages show potential cashback and eligibility wording. The cart links to account
rewards and explains per-item checkout. The existing cart remains a list of
individual purchases, not a new multi-item order.

Checkout shows available/max points, apply/remove controls, original price,
reward discount, final payable amount and estimated cashback. Browser scripts
only display server-returned amounts; they never calculate discounts or awards.
Quote requests disable submission while in flight; stale responses and restored
browser form values are handled. Changing the demo buyer clears points, and
another buyer cannot use the signed-in account's rewards. Final checkout always
validates again under the account lock.

Receipts show final money paid, points spent, actual recorded cashback/adjustments
and the updated balance. A pending purchase displays pending verification rather
than claiming cashback was earned. Account-linked receipts require the buyer's
session; legacy public demo receipts retain their existing behavior.

UI extends the existing Plum & Apricot tokens, cards, buttons and focus styles.
New forms have labels, numeric constraints, keyboard controls, live quote/error
feedback, and 44px apply/refund action targets. History uses flexible
rows and wraps on mobile. EN source strings and RU/KK catalogs include dashboard,
transaction labels, states, errors, checkout feedback, refund notices and empty
states. User-entered listing names remain escaped and untranslated. Reward dates
are explicitly converted to UTC before display.

## Security boundaries

Authentication supplies the reward identity; submitted balance, price, owner,
status and cashback values are ignored. Queries are parameterized and all writes
use existing CSRF/session mechanisms. Dashboard/history never accept another
student's ID as an authority. Refund and receipt ownership failures return 404.
No role, including administrators, receives a public balance-grant endpoint.

Database row locks, unique constraints, immutable history, snapshot checks and
atomic ledger/account updates protect against retries, double spending and
concurrent completion/refund. Discount requests exceeding the balance or rate
are rejected, not silently clamped. The optional demo setting rejects shared
Neon/remote connections for all application operations.

The existing public purchase history, guest demo buyer selector and legacy demo
receipt behavior are retained; they should be reassessed separately before a
real-money launch. Reward amounts/history are not added to public sales rows.

## Local launch and demonstration

Requirements: existing Python 3.13 environment/dependencies and local PostgreSQL
16 or later. Commands below assume PostgreSQL is listening on loopback port
55439. Do not use the project's shared Neon connection.

If a separate local PostgreSQL instance is not running, create one using a fresh
external directory (no existing database is reset):

```sh
DEMO_PG_DIR="$(mktemp -d /tmp/student-loyalty-pg.XXXXXX)"
initdb -D "$DEMO_PG_DIR/data" -A trust --no-locale -E UTF8
pg_ctl -D "$DEMO_PG_DIR/data" -l "$DEMO_PG_DIR/server.log" \
  -o "-h 127.0.0.1 -p 55439 -k $DEMO_PG_DIR" start
```

Trust authentication here is for this loopback-only disposable local cluster.
For a multi-user development machine, configure normal password authentication.
This is not a production database configuration.

From the repository root:

```sh
createdb -h 127.0.0.1 -p 55439 loyalty_demo
.venv/bin/python scripts/loyalty_demo.py --prepare
.venv/bin/python scripts/loyalty_demo.py --port 8001
```

Open `http://127.0.0.1:8001/`. The launcher sets a process-local demo setting and
session key before importing the existing `.env` loader, and defaults to the local
`loyalty_demo` URL. It does not edit `.env` or production variables. `--prepare`
explicitly migrates and seeds only the guarded local database. Repeating prepare
preserves balances/orders/passwords and does not restock sold items.

Sample-only local login: `rewards-demo@example.edu` / `CampusRewards2026!`.
These are public demonstration fixture credentials, not production credentials.

1. Sign in; open Rewards to show zero balance on a fresh database.
2. Search for `Rewards demo: first purchase` (100,000 KZT), then open checkout.
3. Keep yourself selected as the demo buyer. Add the displayed test card
   `4242 4242 4242 4242`, sample holder name, expiry `12/39`, CVV `123`.
4. Complete Approved simulated checkout. Receipt/dashboard show 5,000 points.
5. Open `Rewards demo: redeem points` (10,000 KZT). Apply 3,000 points: payable
   7,000 KZT; estimated cashback 350. Remove points to show the original total,
   then apply them again and complete checkout.
6. Receipt/dashboard show balance 2,350, total earned 5,350, total redeemed 3,000.
7. On Rewards, choose **Simulate full refund** for this second order. Balance
   returns to 5,000; restored points 3,000; reversed cashback 350. Review all five
   immutable history entries. The refunded listing remains sold.
8. Switch EN/RU/KZ and resize to phone/tablet/desktop to demonstrate localization.
9. Declined checkout leaves the item available and awards nothing. Cancelling
   the checkout page before submission creates no purchase or point reservation.

Development browser verification already exercised the first two fixtures in the
current `loyalty_demo` database. Its demo account now has 5,000 available points
and the retained refund trail; `Rewards demo: another find` remains available.
For a fresh zero-balance presentation, use a new local database name:

```sh
createdb -h 127.0.0.1 -p 55439 loyalty_presentation
DATABASE_URL=postgresql://127.0.0.1:55439/loyalty_presentation \
  .venv/bin/python scripts/loyalty_demo.py --prepare
DATABASE_URL=postgresql://127.0.0.1:55439/loyalty_presentation \
  .venv/bin/python scripts/loyalty_demo.py --port 8003
```

Stop the local app with Ctrl+C. Stop the disposable PostgreSQL cluster with
`pg_ctl -D "$DEMO_PG_DIR/data" stop` when no longer needed. No destructive cleanup
or automatic database deletion is required.

## Automated testing and results

Create a separate local test database once, then explicitly override BOTH app URLs
and the test URL so the existing root `.env` cannot select shared Neon:

```sh
createdb -h 127.0.0.1 -p 55439 loyalty_test
DATABASE_URL=postgresql://127.0.0.1:55439/loyalty_test \
DATABASE_URL_UNPOOLED=postgresql://127.0.0.1:55439/loyalty_test \
TEST_DATABASE_URL=postgresql://127.0.0.1:55439/loyalty_test \
SECRET_KEY=local-test-session-only \
  .venv/bin/python scripts/check_integration.py
```

The test launcher now refuses to fall back to the application database when
`TEST_DATABASE_URL` is missing. New loyalty integration tests also reject remote
or non-`loyalty_*` targets. Integration tests create disposable schemas and clean
up only those schemas. No shared database reset/reseed occurs.

Results on 29 November 2026, local PostgreSQL 16.15 / Python 3.13:

| Check | Result |
| --- | --- |
| Unmodified baseline suite | 72 passed; 0 failures/errors/skips |
| Complete suite with loyalty | 110 passed; 0 failures/errors/skips |
| Loyalty additions | 38 tests |
| Python compileall | Passed |
| New/changed JavaScript syntax | Passed (`node --check`) |
| JSON catalogs and Jinja localization coverage | Passed in suite |
| Migration/backfill/repeated migration | Passed in disposable schema |
| Empty-ledger schema rollback/reapply | Passed |
| Rollback with financial history | Refused as designed; data retained |
| Static build / Flask entrypoint import | Passed; no database migration in build |
| Git whitespace validation | Passed |

Coverage includes zero accounts and migration preservation; documented rounding
and configurable policy; valid/invalid/negative/excessive redemption; pending,
failed and cancelled purchases; actual-money cashback base; same-order retries;
self-purchases; guest and IDOR attempts; CSRF; receipt/history privacy; forged
prices/status/balances; production simulation blocking; stored verified evidence;
simulated payments unable to masquerade as verified; local-only demo guards;
append-only ledger; direct balance/snapshot tampering; duplicate conflict inserts;
refund/reversal/debt; concurrent redemptions, concurrent first completions,
duplicate refunds and completion racing refund; all three languages; quote apply
and remove; safe migration rollback. The original authentication, messaging,
RBAC, cart, bookings, purchases and UI tests remain unchanged and pass.

Browser verification used only `127.0.0.1:8001`: local sign-in, initial empty
state, product estimate, test-card dialog, successful earning, apply/remove,
redemption purchase, updated receipt/balance, and controlled refund/history.
EN/RU/KK switching succeeded. Layout widths 1440px desktop, 768px tablet, and
390px mobile showed no document horizontal overflow; 320px rendering was also
visually inspected. Browser console checks returned no errors/warnings for these
flows. Keyboard Tab/Enter applied points with a visible 2px focus outline; changing the demo buyer cleared and disabled account redemption. The local health endpoint returned HTTP 200 with an up-to-date schema, and all demo accounts reconciled with their ledger sums. Screenshots were captured as separate local review artifacts.

Observed database results after the browser workflow:

```text
balance 5000 = ledger sum 5000
lifetime earned 5350; redeemed 3000; restored 3000; reversed 350
second order: agreed 10000; money paid 7000; subsidy 3000;
commission 300; seller payout 9700; reward state refunded
```

No dedicated Python linter is configured in the repository. Compilation, the
complete unittest suite, JS parser checks, template/catalog checks, static build
and diff validation are the available validation steps. Real provider callbacks,
real settlements, Vercel deployment, and shared Neon migrations were not tested
or executed; they require a separate approved release and payment integration.

## Migration, rollback and deployment

The new version requires migration 011 before serving authenticated reward pages.
Use the existing explicit migration runner on an isolated target first:

```sh
DATABASE_URL=postgresql://127.0.0.1:55439/loyalty_test \
DATABASE_URL_UNPOOLED=postgresql://127.0.0.1:55439/loyalty_test \
  .venv/bin/python -m backend.app --migrate-db
```

Deployment requires separate owner approval, a database backup, review of the SQL
and lock/backfill duration for the actual dataset, an approved direct database
connection, explicit application of migration 011, and then the approved app
release. Keep demo mode disabled in production and run `/api/health` afterwards.
No shared migration/deployment has been applied as part of this feature.

**Build behavior changed:** `scripts/build_static.py` verifies imports and copies
assets only. It no longer executes migrations on Vercel. Operators must perform
schema upgrades as an explicit release step; builds must not write to a shared
production database. Flask, psycopg2, PostgreSQL/Neon, static paths, dependency
files and `vercel.json` remain compatible with the existing architecture.

Recommended rollback after reward activity: roll back the application while
retaining the additive schema and ledger. Do not delete financial history. If no
ledger entries have ever existed and the database has been backed up, the manual
schema rollback is `backend/rollbacks/011_loyalty_rewards.sql`. Execute the entire
file in one transaction against the explicitly selected approved database (for a
local exercise, `psql <local-url> --single-transaction -v ON_ERROR_STOP=1 -f ...`).
It refuses to drop any nonempty ledger. Restore the prior app version with a
schema rollback; the current app requires the new tables. Reapplying the normal
migration runner restores the empty feature schema and zero accounts.

## Changed files

Created:

- `backend/loyalty.py`
- `backend/loyalty_rules.py`
- `backend/migrations/011_loyalty_rewards.sql`
- `backend/rollbacks/011_loyalty_rewards.sql`
- `frontend/templates/rewards.html`
- `frontend/templates/reward_checkout.html`
- `frontend/static/loyalty.css`
- `frontend/static/loyalty.js`
- `scripts/loyalty_demo.py`
- `tests/test_loyalty.py`
- `docs/loyalty-rewards-system.md`

Modified:

- `backend/app.py`, `backend/payments.py`, `backend/cart.py`, `backend/database.py`
- `backend/i18n.py`, `backend/locales/ru.json`, `backend/locales/kk.json`
- `frontend/templates/base.html`, `cart.html`, `checkout.html`, `item.html`,
  `receipt.html`, `sales.html`
- `frontend/static/checkout.js`
- `scripts/build_static.py`, `scripts/check_integration.py`
- `README.md` (feature link, test launcher and explicit migration instructions)

No dependency, production environment, real user credential, deployment setting,
existing test, or unrelated design page was changed.

## Limits and future work

- Real payment-provider verification and payout/subsidy settlement are future
  integration work; production simulated reward earning/spending is intentionally
  disabled. This is not a claim of real-money launch readiness.
- Only full reward refunds are implemented. Partial refunds require per-line
  allocation and additional idempotency rules.
- Demo refunds retain Sold status and the original order because the existing
  schema permits one purchase per product. Re-listing/resale requires a separately
  designed lifecycle, not deleting the original purchase.
- Production cancellation must be wired to trusted provider events; there is no
  public production refund endpoint or manual balance credit.
- History pages are bounded to page 10,000 (200,000 entries). Keyset pagination,
  ledger export, automated reconciliation and larger-volume operations can be
  added if needed.
- Points have no expiry, transfers, withdrawals, tiers or referral bonuses.
- Verification covers functional and security regression tests and browser
  inspection, not an independent penetration test or a production load test.

## Suggested commit and pull request (not executed)

Suggested commit: `feat: add loyalty rewards with isolated demo mode`

Suggested PR title: **Add loyalty rewards, checkout redemption, and local demo refunds**

Suggested PR description:

> Add account rewards with 5% cashback and a 30% redemption cap using exact money
> calculations, an immutable ledger and atomic PostgreSQL balance updates. Add a
> localized Rewards Dashboard, sidebar balance, product estimates, checkout
> apply/remove controls and receipt/refund summaries in the existing design.
>
> Explicit demo mode supports the full academic presentation only against guarded
> local databases. Production rejects simulated reward earning/spending and
> requires stored verified payment evidence through a future trusted adapter.
> Platform-funded discounts retain the seller's original proceeds. Refunds append
> compensating entries, including debt recovery when cashback has been spent.
>
> Validation: baseline 72 tests; final 110 tests passing with no skips; local
> migration/rollback, concurrency/security tests, static/syntax checks and desktop,
> tablet, mobile and EN/RU/KK browser verification. Migration 011 must be applied
> explicitly before release. Builds no longer apply database migrations. No push,
> deployment or shared database write was performed.

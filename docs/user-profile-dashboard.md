# User Profile & Seller Dashboard

Implementation and verification: 30 November 2026. Work is isolated on
`feature/user-profile-dashboard`, based on `9da144143d994c011f16cc8c50d98bc930e960f5`.
No commit, push, merge, deployment, production environment change, or shared Neon
connection/migration was performed for this feature.

## Release prerequisite

**Apply migration `012_user_profiles.sql` before deploying this application version.**
The authenticated identity and login queries use the new profile table and
credential session version. Deploying code before the migration can prevent login
and authenticated requests. Merging into an automatically deployed branch must
therefore wait until the team has separately approved and coordinated the schema
upgrade. A Git branch does not isolate Neon.

For a release owner, after backup/recovery planning and explicit database approval:
use the existing `python -m backend.app --migrate-db` command with the intended
connection supplied securely outside source control. This command migrates without
seeding demo records. Do **not** use `--init-db` or `scripts/profile_demo.py` against
shared data. The Vercel static build deliberately does not migrate databases.
Demo mode must stay disabled in production. No new production variables or
runtime dependencies are required.

## Repository audit and base

The fetched `origin/main` commit is merge PR #9 of
`feature/loyalty-rewards-system`. Its tree matches loyalty commit `481e49a` and
contains the Plum & Apricot redesign, English/Russian/Kazakh localization,
authentication, messaging, RBAC, bookings, cart, purchases, and loyalty service.
The older local `main` was not used as the feature base. Initial unrelated changes
to `.DS_Store` and `STUDENT_MARKETPLACE_FEATURE_AUDIT.md` were preserved and are
excluded from the implementation.

The application uses Flask blueprints and Jinja templates, parameterized SQL via
`backend/database.py`, ordered SQL migrations recorded in `schema_migrations`,
Flask-WTF CSRF, signed sessions, Werkzeug password hashes, and PostgreSQL.
Existing product photos are validated/re-encoded with Pillow and stored as BYTEA.
The profile follows that architecture; it does not use persistent Vercel disk.
Existing routes remain responsible for listings, bookings, checkout, reviews,
conversations and reward transactions. No duplicate domain systems were added.
The Vercel configuration and Neon environment configuration are unchanged.

Baseline before implementation: **110 tests passed, zero failures or skips**.
The original test modules were not edited.

## User flows and dashboard

The sidebar has one My profile entry. The existing account avatar and name open
the private dashboard. Product cards and item details link to public seller pages.
Existing catalog, cart, favorites, bookings, rewards, messages and moderation
navigation remain available.

The private header shows the real name, avatar or initials, study program/year,
credential creation date, eligible seller rating and review count. Missing dates
and ratings have explicit fallbacks. University data is not present in the model
and is not fabricated.

Six reusable cards show active listings, products whose persisted status is Sold,
completed purchases, average seller rating, existing available rewards and recorded
seller proceeds. Tabs provide:

- **Overview:** seller snapshot, recent sales, existing reward summary and shortcuts.
- **My Listings:** owner-scoped cards, publication date, status filters, existing edit,
  promotion, reversible withdrawal and restoration routes, and publication link.
- **Purchases:** owner-scoped orders, original price, redeemed points, recorded cash
  payment, net awarded cashback, receipt, contact seller, reward history and eligible
  existing review form.
- **Sales:** owner-scoped history, buyer display name, original sale amount,
  commission and seller payout, lifecycle and all-time/current-month/last-30-day
  filters. With at least two eligible sales, a CSS activity chart and accessible
  data table show recorded monthly totals, within the latest six months.
- **Reviews:** existing eligible reviews, average and 1–5 star distribution.
- **Rewards:** existing account totals and transaction ledger; links to `/rewards`.
- **Settings:** personal information/avatar editing, browser language preference,
  password change with current-password verification, and logout.

Private histories use pages of 20 rows and bounded page numbers. Public listings
are also paginated. The public review preview shows the latest 20 eligible reviews;
its rating/count include all eligible reviews.

Withdrawal is a confirmed soft hide through the existing Removed status. There
is no physical product deletion or account deletion. Existing purchase-linked
products cannot be edited or withdrawn, including legacy inconsistent Available
rows. Booking and conversation history are retained under the existing rules.

## Routes and architecture

`backend/profiles.py` defines the `profiles` blueprint and narrowly scoped query,
validation, avatar and lifecycle helpers.

| Method | Route | Access / behavior |
|---|---|---|
| GET | `/profile`, `/profile/<section>` | Authenticated user's private dashboard |
| GET, POST | `/profile/edit` | Edit only the session owner's allowed fields/avatar |
| POST | `/profile/password` | Verify current password; rotate own session version |
| GET | `/sellers/<student_id>` | Explicit public seller projection |
| GET | `/avatars/<uuid>` | Public normalized JPEG, opaque identifier |

Listing, receipt, review, reward and message actions reuse their existing routes.
`backend/app.py` adds eligibility checks to the existing review write route and
uses the same eligible seller rating aggregate on catalog and item pages.
Community product ratings remain a separate existing feature.

## Statistics and payment semantics

All financial values come from PostgreSQL records and use Decimal; points remain
integers. The profile cannot complete purchases or modify a reward balance.

Eligible completion is a non-self purchase with no cancelled/failed/refunded state:

- Legacy mode `none`: recorded `payment_status='Demo paid'` is a completed simulated
  purchase, clearly labeled as simulated; this does not enable reward earning.
- Mode `demo`: completed loyalty state and recorded Demo paid status.
- Mode `verified`: completed loyalty state, non-Demo Card method, stored verification
  timestamp and nonblank server verification reference.

No provider verification or delivery lifecycle was invented. Pending/unverified,
failed, cancelled and refunded purchases are excluded from completed counts,
revenue, eligible seller reviews and activity. Historical reviews remain in storage
when their order becomes ineligible and are no longer aggregated/displayed.

**Sold products is a product-status count, not a completed-sales count.** A refunded
product may remain Sold under existing marketplace semantics. The completed-sales
snapshot and seller proceeds exclude that refund. Reserved means Available with
an unexpired existing booking; active excludes those reservations.

Revenue is the sum of persisted **seller_payout after commission**, not the cash
paid by the buyer. The existing loyalty system records a platform-funded subsidy
for redeemed points, so rewards do not reduce the seller's recorded proceeds.
For example, a 10,000 KZT sale with 3,000 redeemed points still records the existing
9,700 KZT seller payout after 3% commission, while the buyer pays 7,000 KZT and the
platform subsidy records 3,000 KZT. This remains simulated accounting in demo mode,
not a real settlement. A dedicated test verifies this relationship.

The sales period affects eligible-sales totals, revenue and activity; the status
filter affects history rows. The other header totals remain account-wide.
Net cashback sums existing EARN and CASHBACK_REVERSAL ledger entries. Demo labels
and counts explain that recorded simulated proceeds are not real money transfers.
Loyalty policies, account locking, ledger constraints, cashback rounding and
production/demo separation are unchanged; see [loyalty documentation](loyalty-rewards-system.md).

## Database changes

Migration `012_user_profiles.sql` adds:

- `student_profiles`: student_id PK/FK to students (cascade on account deletion),
  biography (maximum 500 characters), unique nullable avatar UUID, nullable BYTEA,
  updated_at. ID/data must be present together; encoded images are bounded to 1 MB.
- `student_credentials.session_version`: nonnegative integer, default zero.
- Buyer/date/purchase index and seller/status/publication-date index for dashboard
  queries. Existing records and loyalty relationships remain intact.

No metadata row is needed until a user edits their profile. Existing signed
sessions with implicit version zero remain compatible until password rotation.
Only migration SQL uses DDL; application startup does not migrate automatically.

### Rollback

Prefer rolling application code back while retaining this additive schema and
user data. An earlier application version does not enforce the new session
revocation field; assess session invalidation before downgrading authentication.

`backend/rollbacks/012_user_profiles.sql` is a manual rollback for an untouched
schema only. It refuses if profile metadata exists or any password session version
is nonzero, preventing silent loss of edited data/revocation state. It drops the
new table, column, indexes and migration tracker entry. Run only with explicit
approval, a safe backup, a compatible application version and an isolated database
for rehearsal. Never run it automatically. Migration/reapply and refusal paths
were tested locally.

## Security and privacy

Private owner IDs are derived from authenticated sessions and bound in SQL.
Public seller SQL selects only ID, display name, biography and avatar reference;
public templates receive no seller email, identifiers, password/role/session
fields, private order history, revenue or loyalty data. Reviewers are shown by
existing display name only. Authenticated global navigation naturally describes
the viewer's own account, not the viewed seller.

Editing uses explicit fields, backend length/control-character/year validation,
transactions and a row lock. Attempts to supply identity, email, role, permissions,
verification or balance fields are rejected. Jinja escaping handles names and
biographies; queries are parameterized with code-owned SQL identifiers and
whitelisted filter values. All write forms use existing global CSRF protection.

Avatar validation reuses existing image decoding, content format, byte and pixel
limits, strips metadata, crops to 256×256 JPEG, and stores bytes in PostgreSQL with
a generated UUID. Original filenames are never used. JPG, PNG and WebP input are
supported; SVG and invalid images are rejected. Removing an avatar restores
initials. Public immutable image caching lasts up to one day; an already cached
old image can remain visible until its cache expires after removal/replacement.

Password changes require the current password and a distinct matching 12–128
character replacement. Existing hash mechanisms are reused. A locked credential
update increments the version, preserves the current login with its new version
and invalidates the same user's other sessions on their next request. It does
not sign out teammates. Language remains in the existing browser preference.
No email update, privilege update, reward grant, account deletion or new payment
verification endpoint exists.

## Localization, responsive UI and accessibility

English remains the source-language catalog; Russian and Kazakh strings extend
the existing JSON catalogs. All new headings, filters, errors, forms, labels and
empty states use the existing translator, including dynamic labels.
Plum & Apricot colors, Inter/Manrope, header/sidebar, cards, inputs and buttons are
reused. Profile CSS is scoped. Header/cards adapt to smaller screens; tab navigation
scrolls within its container. Labels, native controls, aria-current navigation,
focus styles, descriptive avatar alternatives, confirmation disclosures and
44-pixel main controls support keyboard/touch use. Charts include textual tables.
No additional frontend framework or chart dependency is introduced.

## Local launch and demonstration

Use **a separate local PostgreSQL database**, not the shared `.env` connection.
Python 3.13 and existing dependencies are sufficient. The following is the verified
local setup (PostgreSQL 16 running on 127.0.0.1:55443):

```sh
cd /Users/aruzhanmedetkhan/Desktop/Student-Marketplace-RBAC
# Create these empty local databases once, using your local PostgreSQL tools:
createdb -h 127.0.0.1 -p 55443 loyalty_profile_demo
createdb -h 127.0.0.1 -p 55443 loyalty_profile_test

DATABASE_URL=postgresql://127.0.0.1:55443/loyalty_profile_demo \
  .venv/bin/python scripts/profile_demo.py --prepare
DATABASE_URL=postgresql://127.0.0.1:55443/loyalty_profile_demo \
  .venv/bin/python scripts/profile_demo.py --port 8004
```

The demo script overrides the unpooled URL to the same local database before
loading application configuration, enables existing guarded demo mode and binds
to localhost. It refuses a remote/shared database through existing demo guards.
No `.env` or production variable is changed. `--prepare` applies migrations and
creates sample-only accounts/listings, completed and refunded purchases, an active
booking and eligible reviews using existing services. It never seeds a reward
balance directly. Existing named fixtures and profile edits are retained; renaming
fixture listings can cause a subsequent prepare run to create replacement named
fixtures. Use only an isolated presentation database.

Open **http://127.0.0.1:8004/profile** and log in with:

| Sample account | Email | Sample-only password |
|---|---|---|
| Seller | profile-seller@example.edu | CampusProfile2026! |
| Buyer | profile-buyer@example.edu | CampusProfile2026! |

These credentials are fictional local fixtures, not production accounts.
Demonstrate profile editing/avatar, listings filters/withdrawal/restoration,
purchases and review editing, sales/refund filtering, reward summary and existing
Rewards Dashboard, language switching, and the separate public seller view after
logout. Settings includes password rotation; changing the sample password will
require its replacement on subsequent login (prepare does not overwrite it).

The original temporary cluster for this verification lives at
`/tmp/student-profile-pg.bv83vW/data`. If stopped, on this workstation:

```sh
/opt/homebrew/opt/postgresql@16/bin/pg_ctl \
  -D /tmp/student-profile-pg.bv83vW/data \
  -l /tmp/student-profile-pg.bv83vW/server.log start
```

Temporary files may disappear after system cleanup. For a permanent setup create
your own local PostgreSQL cluster and supply its URL; keep the database name
starting with `loyalty_` to satisfy existing demo safety guards.

## Automated verification

Run with all application and test connections explicitly local:

```sh
DATABASE_URL=postgresql://127.0.0.1:55443/loyalty_profile_test \
DATABASE_URL_UNPOOLED=postgresql://127.0.0.1:55443/loyalty_profile_test \
TEST_DATABASE_URL=postgresql://127.0.0.1:55443/loyalty_profile_test \
LOYALTY_DEMO_MODE=0 SECRET_KEY=local-profile-tests \
  .venv/bin/python scripts/check_integration.py
```

Tests use disposable random PostgreSQL schemas and remove only those schemas.
**Final: 142 tests passed; baseline: 110; added: 32; no failures or skips.**
New tests cover authenticated/private/public boundaries, ownership and mass
assignment, CSRF/XSS, invalid profile/avatar input, avatar normalization/removal,
password validation and session revocation, actual lifecycle statistics, seller
subsidy accounting, filters/pagination, reviews/self-review rules, loyalty reuse,
three-language rendering and migration/rollback safety. All original authentication,
messaging, moderation, RBAC, cart, booking, checkout and loyalty tests pass unchanged.

Additional final checks passed: `git diff --check`, Python compilation, locale
JSON parsing, existing Jinja/localization tests, static Vercel build with an
unreachable local database (proving the build did not require a DB connection),
the CLI `--migrate-db` against the isolated local test database, and local
`/api/health` reporting database OK. There is no separately configured lint command
in this repository. Feature-file secret pattern scanning found no credentials;
only `.env.example` is tracked and environment files were not changed. Final diff
review covered 20 feature files; the two unrelated initial files remain excluded.
Browser keyboard Tab navigation produced a visible 2-pixel solid focus outline.

Logs from this local session: `/tmp/student-profile-baseline.log` and
`/tmp/student-profile-full-tests.log`. Additional final validation is recorded in
the implementation report accompanying this document.

## Browser verification (isolated fixtures)

Verified in the local browser:

- Sign-in, profile editing (program/year/bio) and synthetic avatar upload persisted.
- Listing edit, confirmed withdrawal, hidden filtering and restoration succeeded.
- Purchase history showed only the sample owner's purchase; a 5-star review saved
  through the existing review endpoint and returned to the profile.
- Seller total was 17,460 KZT for two completed sales, excluding the refunded sale;
  refunded/month filtering showed the correct history record.
- Existing loyalty summary and ledger displayed 125 points from a completed sample
  purchase. No profile endpoint changed rewards.
- Guest public seller page showed only permitted seller content and eligible reviews.
- English desktop 1440×1000, Russian mobile 390×844, Kazakh tablet 768×1024 and
  Kazakh mobile purchase history 390×844 rendered. Measured page width equaled
  viewport width in the mobile/tablet checks. No captured browser warning/error
  appeared during the inspected session.

Screenshots are stored in `/tmp/student-profile-screenshots/`: desktop, sales,
public seller, Russian mobile, Kazakh tablet and Kazakh purchase history.
Password rotation and hostile-request cases were verified by automated tests,
not manually submitted in the browser. This was not an exhaustive device,
screen-reader, load, penetration or real payment-provider test.

## Changed files

New: `backend/profiles.py`, migration and rollback 012,
`frontend/static/profile.css`, templates `profile.html`, `profile_components.html`,
`profile_edit.html`, `seller_profile.html`, `scripts/profile_demo.py`,
`tests/test_profiles.py`, this document.

Modified: `backend/app.py`, `backend/auth.py`, `backend/locales/ru.json`,
`backend/locales/kk.json`, templates `base.html`, `item.html`,
`marketplace_card.html`, `my_listings.html`, and README.
No payment/loyalty service, environment, dependency or deployment configuration
was modified.

## Limitations and next steps

- No real payment provider was added; existing trusted verification evidence is
  required for non-demo rewards. Legacy simulated purchases remain labeled.
- Public profile review preview is limited to the latest 20 entries. Private reviews
  and listing/order histories are paginated. Very large account datasets may warrant
  query plan profiling and keyset pagination later.
- Registration date comes from existing credentials, not invented student metadata.
  University is unavailable in the current model; study program/year are supported.
- Language is the existing browser preference, not a new cross-device account field.
- The pre-existing `/sales` view remains compatible; new private dashboard histories
  do not redefine the visibility of unrelated legacy endpoints.
- Avatar bytes increase PostgreSQL storage modestly; an approved object-storage
  integration can replace this existing architecture later if scale requires it.
- The script and screenshots use temporary local resources; no production deployment
  or shared-Neon verification was performed or claimed.

## Suggested review metadata

Commit message (not committed): `feat: add user profiles and seller dashboard`

Pull request title: **Add user profiles and seller dashboard with private account views**

Suggested description:

> Add an authenticated profile with editable personal details and validated database
> avatars, owner-scoped listings/purchases/sales, eligible seller reviews, existing
> reward history and account settings. Add public seller profiles with an explicit
> public-field projection and preserve platform-funded reward discount accounting.
> Reuse the Plum & Apricot UI and English/Russian/Kazakh localization.
>
> Apply additive migration 012 before deploying the code; no shared database changes
> or deployment were performed. Validation: 142 tests pass (110 baseline plus 32
> new), local PostgreSQL migration/rollback checks, and desktop/tablet/mobile browser
> flows. Password session revocation and privacy/ownership cases are tested.

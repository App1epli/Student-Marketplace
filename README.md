# Student Marketplace

| BIS end-term | Details |
|---|---|
| Lecture day and time | Thursday, 08:00–11:00 |
| Group number and name | 15 — Student Marketplace |
| Team number | 15 |
| Project name | Student Marketplace |

| Student ID | GitHub username | My contribution |
|---|---|---|
| 24B032081 | [App1epli](https://github.com/App1epli) | Project setup, simulated checkout, ratings, likes, 24-hour bookings, and deployment checks ([booking](https://github.com/App1epli/Student-Marketplace/commit/27d2961), [CI](https://github.com/App1epli/Student-Marketplace/commit/802a628)). |
| 24B070509 | [medetkhanaruzhan](https://github.com/medetkhanaruzhan) | Authentication, messaging, moderation, interface and localization, loyalty rewards, and profiles ([authentication](https://github.com/App1epli/Student-Marketplace/commit/e62db3d), [moderation](https://github.com/App1epli/Student-Marketplace/commit/125a33b), [localization](https://github.com/App1epli/Student-Marketplace/commit/635e5ff), [profiles](https://github.com/App1epli/Student-Marketplace/commit/1a4d448)). |
| 24B031631 | [lonssses](https://github.com/lonssses) | Cart, purchase search and filters, multi-item orders, testing, and printable receipts ([cart](https://github.com/App1epli/Student-Marketplace/commit/7f35cb0), [tests](https://github.com/App1epli/Student-Marketplace/commit/5850998), [receipts](https://github.com/App1epli/Student-Marketplace/commit/6233a7c)). |
| 24B032053 | [daulet-tn](https://github.com/daulet-tn) | PostgreSQL schema and index improvements, migration fixes, listing management, seller commission and promotions ([listing management](https://github.com/App1epli/Student-Marketplace/commit/fb025a6), [commission and promotions](https://github.com/App1epli/Student-Marketplace/commit/38b2a66), [indexes](https://github.com/App1epli/Student-Marketplace/commit/bfaf436)). |
| 24B032016 | [ZharasSembayev](https://github.com/ZharasSembayev) | Security architecture documentation covering database, query and transaction safeguards ([security architecture](https://github.com/App1epli/Student-Marketplace/commit/ec8b775)). |

## What the system does

Student Marketplace is a Flask and PostgreSQL application for buying and selling textbooks, electronics and other student essentials. Students can find listings, contact sellers, reserve items and complete simulated checkout. Administrators can review reported conversations. The checkout demo moves no real money. [Hosted demo](https://student-marketplace-roan.vercel.app)

## Run locally

Requirements are **Python 3.13** and **PostgreSQL 14+**. Use an empty local database for the demo. The commands below use PowerShell and assume the repository is already cloned.

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements.txt
```

If you already have a local PostgreSQL server, create an empty demo database and set `DATABASE_URL` in `.env`. If you use Docker Compose, the example configuration works with the included PostgreSQL service:

```powershell
docker compose up -d --wait db
```

Then run the following commands from the repository root.

```powershell
python -m backend.app --init-db
python -m backend.app
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Register a new demo user at `/register` and sign in at `/login`. Register two users to demonstrate actions between a buyer and a seller. [Seed data](seed/README.md)

For an existing deployment, run `python -m backend.app --migrate-db` against its approved database, using `DATABASE_URL_UNPOOLED` for the direct connection if configured. The static build does not run database migrations. Keep real credentials and session keys in the local `.env` or the hosting environment. [Vercel and Neon deployment guide](docs/deployment.md) · [Environment template](.env.example) · [Git ignore rules](.gitignore)

## End-term demo status

| Component | Status | What to show |
|---|---|---|
| 5+ functions | Implemented | Register and sign in, browse the catalog, publish and edit a listing, save an item, reserve it for 24 hours, add items to the cart, complete simulated checkout, view an order or receipt, and message the seller. |
| Multi-language | Implemented | Switch among Kazakh, Russian and English and refresh to verify the preference persists. The switch translates the interface. Listings and messages display the text entered by their authors. |
| Search | Implemented | Search for `calculator` from the catalog. Narrow results by category, price, condition or availability and change the sort order. |
| Admin panel | Implemented, requires an admin account | Show the dashboard, open a conversation report and update its status. Show the audit log entry. See [admin demo setup](#admin-demo). |

### Admin demo

Register a user with a reserved example address such as `demo.admin@example.test`. On the **local demo database only**, the database owner can assign that account the administrator role:

```sql
INSERT INTO user_roles (student_id, role)
SELECT student_id, 'admin'
FROM students
WHERE email = 'demo.admin@example.test'
ON CONFLICT (student_id) DO UPDATE SET role = EXCLUDED.role;
```

Sign in as that user and open `/admin/dashboard`. To populate the reports list, start a conversation on a listing between two student accounts and submit a report from one of the participants.

## Project documentation

- [Aim and objectives](docs/PROJECT_OVERVIEW.md)
- [Competitor analysis and SWOT](docs/COMPETITOR_ANALYSIS.md)
- [Use-case diagram](docs/use-cases.puml) · [PNG preview](docs/use-cases-marketplace.png)
- [Entity–relationship diagram](docs/entity-relationship.puml) · [PNG preview](docs/entity-relationship.png)
- [AI use and verification](AI_USAGE.md)
- [Source index](src/README.md) · [Flask and PostgreSQL code](backend/) · [Frontend templates and assets](frontend/) · [Demo seed](seed/)
- [Security architecture](SECURITY_ARCHITECTURE.md) · [Payments](docs/PAYMENTS.md) · [Orders, offers and coupons](docs/orders-offers-coupons.md) · [Search and filters](docs/catalog-search-filters.md) · [Loyalty demo](docs/loyalty-rewards-system.md) · [Profiles and dashboards](docs/user-profile-dashboard.md) · [Interface design](docs/STITCH_DESIGN.md)

## Verification

```powershell
python -m unittest discover -s tests -v
python scripts/build_static.py
```

Set `TEST_DATABASE_URL` to a separate local test database to run database-backed tests with `python scripts/check_integration.py`. The suite creates disposable schemas. To check a running local instance, run `python scripts/smoke_deployment.py http://127.0.0.1:8000`. [GitHub Actions workflow](.github/workflows/ci.yml)

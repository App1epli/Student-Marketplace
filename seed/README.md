# Demo data

[demo_data.py](demo_data.py) contains the records that the database initializer uses. On a clean local PostgreSQL database, it loads five sample student profiles, four categories, 26 listings and one historical cash purchase. The listings cover the Available, Sold and Removed states. Migration 014 creates sample coupon codes.

Set `DATABASE_URL` and, if configured, `DATABASE_URL_UNPOOLED` to your local demo database. From the repository root, run:

```powershell
python -m backend.app --init-db
```

The command applies the schema and migrations, then loads the catalog. If run again, it refreshes the display names of the sample profiles and adds missing rows from the expanded catalog. Use [the migration command](../README.md#run-locally) for an existing deployment.

Seeded student profiles provide sellers and sample records for the demo. Register fresh accounts at `/register` to demonstrate features that require login. See [the local admin walkthrough](../README.md#admin-demo) for the moderation role.

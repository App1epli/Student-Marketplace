"""Tests for migration 013_database_optimization.sql, rollback parity, and audit scripts.

Unit tests validate migration numbering, SQL safety, and rollback parity without a
database. PostgreSQL tests run in an isolated disposable schema when TEST_DATABASE_URL
is configured (e.g., local Docker/PostgreSQL or GitHub Actions CI).
"""
from __future__ import annotations

import json
import os
import re
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

try:
    from psycopg2 import sql
except ImportError:
    sql = None

from backend import database

MIGRATION_013 = database.BASE_DIR / "backend" / "migrations" / "013_database_optimization.sql"
ROLLBACK_013 = database.BASE_DIR / "backend" / "rollbacks" / "013_database_optimization.sql"
AUDIT_SQL = database.BASE_DIR / "scripts" / "database_audit.sql"
BENCHMARK_SQL = database.BASE_DIR / "scripts" / "database_explain_benchmarks.sql"

EXPECTED_INDEXES = (
    "idx_products_available_price_id",
    "idx_products_status_category_price_id",
    "idx_products_seller_listed_desc",
    "idx_purchases_date_id_desc",
    "idx_purchases_demo_completed_buyer",
    "idx_listing_promotions_window",
    "idx_conversations_buyer_id_desc",
    "idx_conversations_seller_id_desc",
    "idx_messages_sender_id",
    "idx_moderation_reports_status_id_desc",
    "idx_moderation_logs_target",
)


class DatabaseOptimizationStaticTests(unittest.TestCase):
    def test_migration_013_and_rollback_exist_and_number_is_unique(self):
        self.assertTrue(MIGRATION_013.exists(), "013_database_optimization.sql is missing")
        self.assertTrue(ROLLBACK_013.exists(), "rollback 013_database_optimization.sql is missing")
        migrations_013 = list((database.BASE_DIR / "backend" / "migrations").glob("013_*.sql"))
        self.assertEqual([p.name for p in migrations_013], ["013_database_optimization.sql"])

    def test_migration_013_is_additive_transactional_and_non_destructive(self):
        sql_text = MIGRATION_013.read_text(encoding="utf-8")
        upper = sql_text.upper()
        # migrate_database() runs inside a transaction block; CONCURRENTLY is invalid there.
        self.assertNotIn("CONCURRENTLY", upper)
        self.assertNotIn("DROP INDEX", upper)
        self.assertNotIn("DROP TABLE", upper)
        self.assertNotIn("DELETE FROM", upper)
        self.assertNotIn("TRUNCATE", upper)
        created = re.findall(r"CREATE INDEX IF NOT EXISTS\s+([a-zA-Z0-9_]+)", sql_text)
        self.assertEqual(created, list(EXPECTED_INDEXES))
        self.assertEqual(len(created), len(set(created)), "Duplicate index names in 013")

    def test_rollback_013_drops_exact_migration_indexes(self):
        rollback_text = ROLLBACK_013.read_text(encoding="utf-8")
        dropped = re.findall(r"DROP INDEX IF EXISTS\s+([a-zA-Z0-9_]+)", rollback_text)
        self.assertEqual(set(dropped), set(EXPECTED_INDEXES))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '013_database_optimization.sql'", rollback_text)

    def test_audit_and_benchmark_scripts_are_present_and_read_only(self):
        for path in (AUDIT_SQL, BENCHMARK_SQL):
            self.assertTrue(path.exists(), f"{path.name} is missing")
            text = path.read_text(encoding="utf-8")
            # Strip SQL line comments before checking for accidental write statements.
            code_only = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--")).upper()
            for forbidden in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "TRUNCATE ", "CREATE "):
                self.assertNotIn(forbidden, code_only, f"Unexpected write statement {forbidden.strip()} in {path.name}")


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "TEST_DATABASE_URL is not set")
class DatabaseOptimizationPostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["TEST_DATABASE_URL"]
        target = urlsplit(cls.url)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or not target.path.startswith("/loyalty_"):
            raise RuntimeError("Database optimization tests require an isolated local loyalty_* database")
        cls.original_connect = staticmethod(database.connect)

    def _create_isolated_schema(self, prefix: str) -> str:
        schema = f"{prefix}_{uuid4().hex}"
        with self.original_connect(self.url) as conn:
            conn.raw.cursor().execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(self._drop_schema, schema)
        return schema

    def _drop_schema(self, schema: str) -> None:
        with self.original_connect(self.url) as conn:
            conn.raw.cursor().execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

    def _connect_schema(self, schema: str):
        conn = self.original_connect(self.url)
        conn.raw.cursor().execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        conn.execute("SET lock_timeout = '5s'")
        return conn

    def _apply_through_012(self, conn) -> None:
        conn.executescript(database.POSTGRES_SCHEMA)
        conn.executescript(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        for migration in sorted((database.BASE_DIR / "backend" / "migrations").glob("*.sql")):
            if migration.name >= "013_":
                continue
            conn.executescript(migration.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (migration.name,))

    def _seed_sample_data(self, conn) -> None:
        conn.executemany(
            "INSERT INTO students (student_number, full_name, email, study_program, study_year) VALUES (?, ?, ?, ?, ?)",
            database.STUDENTS,
        )
        conn.executemany(
            "INSERT INTO categories (category_name, description) VALUES (?, ?)",
            database.CATEGORIES,
        )
        conn.executemany(
            "INSERT INTO products (seller_id, category_id, product_name, description, price, item_condition, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
            database.PRODUCTS,
        )
        conn.execute(
            """INSERT INTO purchases (buyer_id, product_id, agreed_price, payment_method, payment_status, platform_fee, seller_payout, commission_rate)
               VALUES (4, 5, 3800.00, 'Cash', 'Demo paid', 0.00, 3800.00, 0.0000)"""
        )
        conn.execute(
            "INSERT INTO listing_promotions (product_id, student_id, duration_days, demo_price, expires_at) VALUES (1, 1, 3, 500.00, CURRENT_TIMESTAMP + INTERVAL '3 days')"
        )
        conn.execute("INSERT INTO conversations (product_id, buyer_id, seller_id) VALUES (1, 2, 1)")
        conn.execute("INSERT INTO messages (conversation_id, sender_id, message_text) VALUES (1, 2, 'Is this still available')")
        conn.execute(
            "INSERT INTO moderation_reports (conversation_id, reporter_id, reason, explanation) VALUES (1, 2, 'Other', 'Test audit report')"
        )
        conn.execute(
            "INSERT INTO moderation_logs (admin_id, action, target_type, target_id, details) VALUES (1, 'VIEW_REPORTED_CONVERSATION', 'report', 1, 'Test log')"
        )

    def test_migration_013_applies_idempotently_rolls_back_and_reapplies(self):
        schema = self._create_isolated_schema("test_opt_mig")
        with self._connect_schema(schema) as conn:
            self._apply_through_012(conn)
            self._seed_sample_data(conn)
            before_counts = {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("students", "products", "purchases", "conversations", "messages", "moderation_logs")
            }

            # Apply 013 and run a second time to verify idempotency.
            database.apply_migrations(conn)
            database.apply_migrations(conn)

            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
            self.assertIn("013_database_optimization.sql", applied)

            created_rows = conn.execute(
                """SELECT i.relname, ix.indisvalid
                   FROM pg_index ix
                   JOIN pg_class i ON i.oid = ix.indexrelid
                   JOIN pg_class t ON t.oid = ix.indrelid
                   JOIN pg_namespace n ON n.oid = t.relnamespace
                   WHERE n.nspname = current_schema()
                     AND i.relname = ANY(%s)""",
                (list(EXPECTED_INDEXES),),
            ).fetchall()
            self.assertEqual({r[0] for r in created_rows}, set(EXPECTED_INDEXES))
            self.assertTrue(all(r[1] for r in created_rows), "All 013 indexes must be valid")

            # Verify no existing rows were lost or altered.
            for table, expected_count in before_counts.items():
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], expected_count)

            # Roll back 013 and verify cleanup + data preservation.
            conn.executescript(ROLLBACK_013.read_text(encoding="utf-8"))
            applied_after_rb = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
            self.assertNotIn("013_database_optimization.sql", applied_after_rb)

            remaining = conn.execute(
                """SELECT i.relname
                   FROM pg_index ix
                   JOIN pg_class i ON i.oid = ix.indexrelid
                   JOIN pg_class t ON t.oid = ix.indrelid
                   JOIN pg_namespace n ON n.oid = t.relnamespace
                   WHERE n.nspname = current_schema()
                     AND i.relname = ANY(%s)""",
                (list(EXPECTED_INDEXES),),
            ).fetchall()
            self.assertEqual(remaining, [])

            for table, expected_count in before_counts.items():
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], expected_count)

            # Re-apply 013 cleanly after rollback.
            database.apply_migrations(conn)
            applied_final = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
            self.assertIn("013_database_optimization.sql", applied_final)

    def test_audit_and_benchmark_sql_execute_cleanly_after_migration_013(self):
        schema = self._create_isolated_schema("test_opt_sql")
        with self._connect_schema(schema) as conn:
            self._apply_through_012(conn)
            database.apply_migrations(conn)
            self._seed_sample_data(conn)

            # Split multi-statement SQL scripts safely into individual statements.
            for script_path in (AUDIT_SQL, BENCHMARK_SQL):
                text = script_path.read_text(encoding="utf-8")
                uncommented = "\n".join(
                    line for line in text.splitlines() if not line.lstrip().startswith("--")
                )
                statements = [s.strip() for s in uncommented.split(";") if s.strip()]
                self.assertGreater(len(statements), 0)
                for stmt in statements:
                    with self.subTest(script=script_path.name, statement=stmt[:60]):
                        cursor = conn.raw.cursor()
                        cursor.execute(stmt)
                        cursor.fetchall()

    def test_planner_can_use_new_indexes_on_key_queries(self):
        schema = self._create_isolated_schema("test_opt_plan")
        with self._connect_schema(schema) as conn:
            self._apply_through_012(conn)
            database.apply_migrations(conn)
            self._seed_sample_data(conn)

            # Discourage sequential scans inside this test transaction so PostgreSQL
            # verifies index applicability even with small seed tables.
            conn.execute("SET LOCAL enable_seqscan = off")

            checks = (
                (
                    "idx_moderation_logs_target",
                    "EXPLAIN (FORMAT JSON) SELECT log_id FROM moderation_logs WHERE target_type='report' AND target_id=1 ORDER BY log_id DESC",
                ),
                (
                    "idx_moderation_reports_status_id_desc",
                    "EXPLAIN (FORMAT JSON) SELECT report_id FROM moderation_reports WHERE status='Pending' ORDER BY report_id DESC LIMIT 100",
                ),
                (
                    "idx_products_available_price_id",
                    "EXPLAIN (FORMAT JSON) SELECT product_id FROM products WHERE status='Available' ORDER BY price, product_id",
                ),
                (
                    "idx_listing_promotions_window",
                    "EXPLAIN (FORMAT JSON) SELECT product_id FROM listing_promotions WHERE starts_at <= CURRENT_TIMESTAMP AND expires_at > CURRENT_TIMESTAMP",
                ),
                (
                    "idx_purchases_demo_completed_buyer",
                    "EXPLAIN (FORMAT JSON) SELECT purchase_id FROM purchases WHERE buyer_id=4 AND loyalty_mode='demo' AND loyalty_state='completed' ORDER BY purchase_id DESC LIMIT 20",
                ),
            )
            for expected_index, query in checks:
                with self.subTest(index=expected_index):
                    plan_json = json.dumps(conn.execute(query).fetchone()[0])
                    self.assertIn(expected_index, plan_json)

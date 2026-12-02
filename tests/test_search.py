"""Tests for smart catalog search (backend/search.py and catalog() in backend/app.py).

Unit tests run without a database. PostgreSQL tests run in an isolated
temporary schema on a local PostgreSQL instance when TEST_DATABASE_URL is set.
"""
from __future__ import annotations

import html
import importlib
import os
import re
import unittest
import uuid
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from psycopg2 import sql

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci-only")

from backend import database
from backend.search import (
    MAX_QUERY_LENGTH,
    MAX_SEARCH_WORDS,
    build_catalog_search,
    escape_like,
    normalize_query,
)

web = importlib.import_module("backend.app")


def _csrf_token(client, path="/register"):
    body = client.get(path).get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', body)
    if not match:
        raise AssertionError(f"No CSRF token found on {path}")
    return match.group(1)


class SearchUnitTests(unittest.TestCase):
    def test_escape_like_escapes_backslash_percent_and_underscore(self):
        self.assertEqual(escape_like(r"100%_a\b"), r"100\%\_a\\b")
        self.assertEqual(escape_like("plain"), "plain")

    def test_normalize_query_handles_empty_whitespace_and_limits(self):
        self.assertEqual(normalize_query(None), ("", [], True))
        self.assertEqual(normalize_query(""), ("", [], True))
        self.assertEqual(normalize_query("   \t\n  "), ("", [], True))
        self.assertEqual(normalize_query("  wireless   mouse  "), ("wireless mouse", ["wireless", "mouse"], True))

        # NUL byte is rejected as invalid rather than becoming an empty query
        _, words, valid = normalize_query("\x00")
        self.assertFalse(valid)
        self.assertEqual(words, [])

        # Over length limit (aligned with catalog_filters MAX_QUERY_LENGTH=200)
        long_query = "a" * (MAX_QUERY_LENGTH + 1)
        _, words, valid = normalize_query(long_query)
        self.assertFalse(valid)
        self.assertEqual(words, [])

        # Over word count limit
        many_words = " ".join(f"w{i}" for i in range(MAX_SEARCH_WORDS + 1))
        _, words, valid = normalize_query(many_words)
        self.assertFalse(valid)
        self.assertEqual(words, [])

    def test_build_catalog_search_parameter_counts_and_sorts(self):
        clauses, args, order_sql, order_args = build_catalog_search("   ")
        self.assertEqual(clauses, [])
        self.assertEqual(args, [])
        self.assertEqual(order_sql, "CASE p.status WHEN 'Available' THEN 0 ELSE 1 END, p.price ASC, p.product_id ASC")
        self.assertEqual(order_args, [])

        clauses, args, order_sql, order_args = build_catalog_search("x" * (MAX_QUERY_LENGTH + 5))
        self.assertEqual(clauses, ["1 = 0"])
        self.assertEqual(args, [])
        self.assertEqual(order_args, [])

        clauses, args, order_sql, order_args = build_catalog_search("wireless mouse")
        self.assertEqual(len(clauses), 2)
        self.assertTrue(all("ILIKE ? ESCAPE '\\'" in c for c in clauses))
        self.assertEqual(sum(c.count("?") for c in clauses), len(args))
        self.assertEqual(order_sql.count("?"), len(order_args))

        # Explicit non-default sorts (price_desc, newest) bypass relevance ORDER BY
        for sort_key, expected_tail in (
            ("price_desc", "p.price DESC, p.product_id DESC"),
            ("newest", "p.listed_at DESC, p.product_id DESC"),
        ):
            _, _, s_order, s_args = build_catalog_search(
                "wireless mouse",
                sort=sort_key,
                fallback_order_by=expected_tail,
            )
            self.assertEqual(s_order, f"CASE p.status WHEN 'Available' THEN 0 ELSE 1 END, {expected_tail}")
            self.assertEqual(s_args, [])


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "TEST_DATABASE_URL is not set")
class SearchPostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["TEST_DATABASE_URL"]
        parsed = urlsplit(cls.url)
        if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise RuntimeError("SearchPostgreSQLTests require a local PostgreSQL database")

        cls.schema = "test_search_" + uuid.uuid4().hex
        cls.original_connect = database.connect
        with cls.original_connect(cls.url) as conn:
            conn.raw.cursor().execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.addClassCleanup(cls.drop_schema)

        def isolated_connect(url=None):
            conn = cls.original_connect(cls.url)
            conn.raw.cursor().execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(cls.schema)))
            return conn

        cls.db_patch = patch.object(database, "connect", side_effect=isolated_connect)
        cls.web_patch = patch.object(web, "connect", side_effect=isolated_connect)
        cls.db_patch.start()
        cls.addClassCleanup(cls.db_patch.stop)
        cls.web_patch.start()
        cls.addClassCleanup(cls.web_patch.stop)
        database.initialize_database()

    @classmethod
    def drop_schema(cls):
        with cls.original_connect(cls.url) as conn:
            conn.raw.cursor().execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self):
        self.client = web.app.test_client()

    def _insert_product(
        self,
        name: str,
        description: str = "Test description",
        *,
        price: float = 1000.0,
        category_id: int = 1,
        seller_id: int = 1,
        item_condition: str = "Good",
        status: str = "Available",
        days_ago: int = 0,
    ) -> int:
        with database.connect() as conn:
            row = conn.execute(
                """INSERT INTO products (seller_id, category_id, product_name, description, price, item_condition, status, listed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP - (? * INTERVAL '1 day')) RETURNING product_id""",
                (seller_id, category_id, name, description, price, item_condition, status, days_ago),
            ).fetchone()
            return row[0]

    def _delete_product(self, product_id: int) -> None:
        with database.connect() as conn:
            conn.execute("DELETE FROM liked_products WHERE product_id = ?", (product_id,))
            conn.execute("DELETE FROM product_bookings WHERE product_id = ?", (product_id,))
            conn.execute("DELETE FROM products WHERE product_id = ?", (product_id,))

    def _catalog_titles(self, query_string: str = "", expected_status: int = 200) -> list[str]:
        path = f"/{query_string}" if query_string.startswith("?") else f"/?{query_string}" if query_string else "/"
        res = self.client.get(path)
        self.assertEqual(res.status_code, expected_status)
        body = res.get_data(as_text=True)
        matches = re.findall(
            r'<article class="listing market-card" id="item-\d+">.*?<h3><a[^>]*>(.*?)</a></h3>',
            body,
            flags=re.S,
        )
        return [html.unescape(m) for m in matches]

    def test_case_insensitive_and_partial_match(self):
        for q in ("scientific calculator", "SCIENTIFIC CALCULATOR", "sCiEnTiFiC", "calc"):
            with self.subTest(q=q):
                titles = self._catalog_titles(f"q={quote(q)}")
                self.assertIn("Scientific Calculator", titles)

    def test_multiple_words_reversed_order_and_extra_spaces(self):
        for q in ("wireless usb", "mouse wireless", "   wireless    mouse   ", "textbook java"):
            with self.subTest(q=q):
                titles = self._catalog_titles(f"q={quote(q)}")
                if "textbook" in q:
                    self.assertIn("Java Programming Textbook", titles)
                else:
                    self.assertIn("Wireless Mouse", titles)
                    self.assertNotIn("USB-C Hub", titles)

    def test_relevance_ranking_exact_and_title_before_description_and_available_first(self):
        p_desc = self._insert_product("Relevance Bundle", "Contains a gadgetalpha inside", price=500.0)
        p_sub = self._insert_product("Super Gadgetalpha Set", "Nice set", price=4000.0)
        p_prefix = self._insert_product("Gadgetalpha Pro", "Pro edition", price=5000.0)
        p_exact = self._insert_product("Gadgetalpha", "Exact match item", price=9000.0)
        p_sold_exact = self._insert_product("Gadgetalpha", "Sold exact match", price=100.0, status="Sold")
        for pid in (p_desc, p_sub, p_prefix, p_exact, p_sold_exact):
            self.addCleanup(self._delete_product, pid)

        titles = self._catalog_titles("q=gadgetalpha&status=All")
        self.assertEqual(
            titles,
            [
                "Gadgetalpha",
                "Gadgetalpha Pro",
                "Super Gadgetalpha Set",
                "Relevance Bundle",
                "Gadgetalpha",
            ],
        )

    def test_empty_and_whitespace_query_preserves_default_order(self):
        default_titles = self._catalog_titles("")
        self.assertEqual(self._catalog_titles("q="), default_titles)
        self.assertEqual(self._catalog_titles("q=%20%20%20"), default_titles)

    def test_special_characters_escaped_safely(self):
        p_pct = self._insert_product("100% Cotton Hoodie", "Warm 100% cotton")
        p_num = self._insert_product("1000 Page Notebook", "Plain notebook")
        p_under = self._insert_product("python_notes_v2", "Underscore item")
        p_slash = self._insert_product(r"C:\Docs\Guide", "Backslash item")
        for pid in (p_pct, p_num, p_under, p_slash):
            self.addCleanup(self._delete_product, pid)

        self.assertEqual(self._catalog_titles(f"q={quote('%')}"), ["100% Cotton Hoodie"])
        self.assertEqual(self._catalog_titles(f"q={quote('100%')}"), ["100% Cotton Hoodie"])
        self.assertEqual(self._catalog_titles(f"q={quote('_')}"), ["python_notes_v2"])
        self.assertEqual(self._catalog_titles(f"q={quote('\\')}"), [r"C:\Docs\Guide"])

    def test_sql_injection_and_overlimit_queries_do_not_leak_or_dump_catalog(self):
        with database.connect() as conn:
            before_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]

        for payload in ("' OR '1'='1", "'; DROP TABLE products; --", "%') UNION SELECT 1,2,3 --"):
            with self.subTest(payload=payload):
                self.assertEqual(self._catalog_titles(f"q={quote(payload)}"), [])

        # Over word-count limit returns 200 with 0 results (never dumps catalog)
        many_words = " ".join(f"word{i}" for i in range(MAX_SEARCH_WORDS + 3))
        self.assertEqual(self._catalog_titles(f"q={quote(many_words)}"), [])

        # Over character-length limit returns 400 validation error and 0 results
        too_long = "a" * (MAX_QUERY_LENGTH + 1)
        self.assertEqual(self._catalog_titles(f"q={quote(too_long)}", expected_status=400), [])

        with database.connect() as conn:
            after_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        self.assertEqual(before_count, after_count)

    def test_russian_and_kazakh_cyrillic_search(self):
        p_ru = self._insert_product("Учебник по алгоритмам", "Книга для подготовки к экзамену")
        p_kk = self._insert_product("Қазақша сөздік кітап", "Оқулық және әдістемелік құрал ғұмыр")
        self.addCleanup(self._delete_product, p_ru)
        self.addCleanup(self._delete_product, p_kk)

        self.assertEqual(self._catalog_titles(f"q={quote('учебник')}"), ["Учебник по алгоритмам"])
        self.assertEqual(self._catalog_titles(f"q={quote('АЛГОРИТМАМ')}"), ["Учебник по алгоритмам"])
        self.assertEqual(self._catalog_titles(f"q={quote('экзамену учебник')}"), ["Учебник по алгоритмам"])

        self.assertEqual(self._catalog_titles(f"q={quote('қазақша кітап')}"), ["Қазақша сөздік кітап"])
        self.assertEqual(self._catalog_titles(f"q={quote('ҚҰРАЛ СӨЗДІК')}"), ["Қазақша сөздік кітап"])

    def test_search_with_category_status_price_range_and_condition(self):
        p1 = self._insert_product("FilterAlpha New", "Match", price=1500.0, category_id=1, item_condition="New")
        p2 = self._insert_product("FilterAlpha Good", "Match", price=3500.0, category_id=1, item_condition="Good")
        p3 = self._insert_product("FilterAlpha Book", "Match", price=2500.0, category_id=2, item_condition="Good")
        p4 = self._insert_product("FilterAlpha Sold", "Match", price=2000.0, category_id=1, item_condition="Good", status="Sold")
        for pid in (p1, p2, p3, p4):
            self.addCleanup(self._delete_product, pid)

        self.assertEqual(self._catalog_titles("q=filteralpha&category=1&status=Available"), ["FilterAlpha New", "FilterAlpha Good"])
        self.assertEqual(self._catalog_titles("q=filteralpha&status=Sold"), ["FilterAlpha Sold"])
        self.assertEqual(self._catalog_titles("q=filteralpha&min_price=2000&max_price=3600&status=Available"), ["FilterAlpha Book", "FilterAlpha Good"])
        self.assertEqual(self._catalog_titles("q=filteralpha&condition=New"), ["FilterAlpha New"])
        self.assertEqual(self._catalog_titles("q=filteralpha&category=1&condition=Good&min_price=3000&max_price=4000"), ["FilterAlpha Good"])

    def test_search_with_explicit_price_and_newest_sorts(self):
        p_cheap_old = self._insert_product("SortAlpha Cheap", "desc", price=1000.0, days_ago=10)
        p_mid_mid = self._insert_product("SortAlpha Mid", "desc", price=3000.0, days_ago=5)
        p_exp_new = self._insert_product("SortAlpha", "exact title, expensive and newest", price=9000.0, days_ago=1)
        for pid in (p_cheap_old, p_mid_mid, p_exp_new):
            self.addCleanup(self._delete_product, pid)

        # Default/relevance puts exact match "SortAlpha" first despite highest price
        self.assertEqual(self._catalog_titles("q=sortalpha"), ["SortAlpha", "SortAlpha Cheap", "SortAlpha Mid"])
        # Explicit price_desc puts most expensive first
        self.assertEqual(self._catalog_titles("q=sortalpha&sort=price_desc"), ["SortAlpha", "SortAlpha Mid", "SortAlpha Cheap"])
        # Explicit newest puts most recently listed first
        self.assertEqual(self._catalog_titles("q=sortalpha&sort=newest"), ["SortAlpha", "SortAlpha Mid", "SortAlpha Cheap"])
        # Explicit price_asc (same tie-breaking order when same relevance, or relevance when searching)
        self.assertEqual(self._catalog_titles("q=sortalpha+cheap&sort=price_asc"), ["SortAlpha Cheap"])

    def test_search_in_mine_liked_and_booked_scopes(self):
        p_mine = self._insert_product("ScopeAlpha Mine", "item", seller_id=1)
        p_other = self._insert_product("ScopeAlpha Other", "item", seller_id=2)
        for pid in (p_mine, p_other):
            self.addCleanup(self._delete_product, pid)

        with database.connect() as conn:
            conn.execute("INSERT INTO liked_products (student_id, product_id) VALUES (1, ?)", (p_other,))
            conn.execute("INSERT INTO product_bookings (product_id, student_id) VALUES (?, 1)", (p_other,))

        with self.client.session_transaction() as sess:
            sess["student_id"] = 1

        self.assertEqual(self._catalog_titles("scope=mine&q=scopealpha"), ["ScopeAlpha Mine"])
        self.assertEqual(self._catalog_titles("scope=liked&q=scopealpha"), ["ScopeAlpha Other"])
        self.assertEqual(self._catalog_titles("scope=booked&q=scopealpha"), ["ScopeAlpha Other"])

    def test_cache_does_not_leak_across_search_queries(self):
        # Even if in-process cache is populated, search and filtered views bypass catalog_default
        web._CACHE.clear()
        prev_testing = web.app.testing
        web.app.testing = False
        try:
            with patch.dict(os.environ, {"TEST_DATABASE_URL": ""}):
                # Warm cache with default guest catalog
                default_titles = self._catalog_titles("")
                self.assertGreater(len(default_titles), 1)
                self.assertIsNotNone(web._cache_get("catalog_default"))
                # Search must NOT return the cached default catalog
                search_titles = self._catalog_titles("q=Scientific+Calculator")
                self.assertNotEqual(search_titles, default_titles)
                self.assertIn("Scientific Calculator", search_titles)
                self.assertNotIn("Wireless Mouse", search_titles)
        finally:
            web.app.testing = prev_testing
            web._CACHE.clear()

    def test_filters_and_search_preserved_on_like_redirect_and_no_results(self):
        p = self._insert_product("RedirectAlpha Item", "Test item", price=1500.0, category_id=1, item_condition="New")
        self.addCleanup(self._delete_product, p)

        with self.client.session_transaction() as sess:
            sess["student_id"] = 2

        res = self.client.post(
            f"/items/{p}/like",
            data={
                "csrf_token": _csrf_token(self.client),
                "liked": "1",
                "return_view": "catalog",
                "return_q": "RedirectAlpha",
                "return_category": "1",
                "return_status": "Available",
                "return_min_price": "1000",
                "return_max_price": "2000",
                "return_condition": "New",
                "return_sort": "newest",
            },
        )
        self.assertEqual(res.status_code, 303)
        qs = parse_qs(urlsplit(res.location).query)
        self.assertEqual(qs["q"], ["RedirectAlpha"])
        self.assertEqual(qs["min_price"], ["1000"])
        self.assertEqual(qs["max_price"], ["2000"])
        self.assertEqual(qs["condition"], ["New"])
        self.assertEqual(qs["sort"], ["newest"])

        # No results
        self.assertEqual(self._catalog_titles("q=zzzznonexistentitem999"), [])


if __name__ == "__main__":
    unittest.main()

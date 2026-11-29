"""Real PostgreSQL reward, security, concurrency and migration coverage.

Every integration test uses a disposable schema in an explicitly selected local
loyalty_* database. No shared Neon connection is made by this test module.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from threading import Barrier
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from uuid import uuid4

from psycopg2 import sql

from backend import database, i18n, loyalty
from backend.app import app
from backend.loyalty_rules import POLICY, LoyaltyError, RewardPolicy, money, points, quote
from tests.test_app import post_form, post_json


class RewardCalculationTests(unittest.TestCase):
    def test_documented_examples_and_rounding(self):
        self.assertEqual(quote(10000, 0)['cashback'], 500)
        result = quote(10000, 3000, 3000)
        self.assertEqual((result['payable'], result['cashback']), (Decimal('7000.00'), 350))
        self.assertEqual(POLICY.cashback('19.99'), 0)
        self.assertEqual(POLICY.cashback('20.00'), 1)
        self.assertEqual(POLICY.limit('99.99'), 29)
        self.assertEqual(quote('99.99', 100, 29)['payable'], Decimal('70.99'))

    def test_strict_point_input(self):
        for value in (-1, '-1', '1.5', '1e3', 'NaN', 'Infinity', '', ' 2', '1;DROP TABLE students', True, None, 2.0, {}, [], '9'*100):
            with self.subTest(value=value), self.assertRaises(LoyaltyError):
                points(value)
        self.assertEqual(points('0'), 0)
        self.assertEqual(points(3000), 3000)

    def test_money_never_accepts_floats_or_invalid_precision(self):
        for value in (1.1, True, '-0.01', 'NaN', 'Infinity', '0.001', '100000000', None):
            with self.subTest(value=value), self.assertRaises(LoyaltyError):
                money(value)

    def test_balance_and_percentage_limits_are_independent(self):
        for balance, requested, expected in ((20, 21, 'enough'), (10000, 3001, 'limit')):
            with self.assertRaisesRegex(LoyaltyError, expected):
                quote(10000, balance, requested)
        self.assertEqual(quote(10000, -200)['maximum'], 0)
        with self.assertRaises(LoyaltyError):
            quote(10000, -200, 1)

    def test_policy_is_configurable_in_one_place(self):
        policy = RewardPolicy(Decimal('0.10'), Decimal('0.20'))
        self.assertEqual(quote(10000, 2000, 2000, policy=policy)['cashback'], 800)
        with self.assertRaises(ValueError):
            RewardPolicy(cashback_rate=0.05)

    def test_demo_guard_rejects_remote_server_tunnel_and_hosting(self):
        for host, address, name, vercel in (
            ('remote.neon.tech', '127.0.0.1', 'loyalty_demo', ''),
            ('127.0.0.1', '10.1.0.1', 'loyalty_demo', ''),
            ('127.0.0.1', '127.0.0.1', 'production', ''),
            ('127.0.0.1', '127.0.0.1', 'loyalty_demo', '1')):
            conn = MagicMock()
            conn.raw.info.host = host
            conn.execute.return_value.fetchone.return_value = {'address': address, 'name': name}
            with patch.dict(os.environ, LOYALTY_DEMO_MODE='1', VERCEL=vercel), self.assertRaises(LoyaltyError):
                loyalty.demo_enabled(conn)

    def test_production_mode_is_default(self):
        with patch.dict(os.environ, LOYALTY_DEMO_MODE='0'):
            self.assertFalse(loyalty.demo_enabled(MagicMock()))

    def test_demo_blocks_all_remote_database_connections_before_network(self):
        with patch.dict(os.environ, LOYALTY_DEMO_MODE='1', VERCEL=''), patch.object(database.psycopg2, 'connect') as connect:
            for url in ('postgresql://example.neon.tech/loyalty_demo', 'postgresql://127.0.0.1/production',
                        'host=localhost hostaddr=10.0.0.1 dbname=loyalty_demo'):
                with self.assertRaises(RuntimeError):
                    database.connect(url)
            connect.assert_not_called()

    def test_all_reward_errors_and_ledger_labels_are_localized(self):
        messages = set(loyalty.TRANSACTION_LABELS.values()) | set(loyalty.STATE_LABELS.values())
        for module in ('loyalty.py', 'loyalty_rules.py'):
            tree = ast.parse((database.BASE_DIR / 'backend' / module).read_text())
            for call in ast.walk(tree):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'LoyaltyError':
                    if call.args and isinstance(call.args[0], ast.Constant):
                        messages.add(call.args[0].value)
        for language in ('ru', 'kk'):
            self.assertFalse(messages - i18n.CATALOGS[language].keys())


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'TEST_DATABASE_URL is not set')
class LoyaltyPostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ['TEST_DATABASE_URL']
        target = urlsplit(cls.url)
        if target.hostname not in ('localhost', '127.0.0.1', '::1') or not target.path.startswith('/loyalty_'):
            raise RuntimeError('Loyalty tests require an isolated local loyalty_* database')
        cls.original_connect = database.connect
        cls.schema = 'test_loyalty_' + uuid4().hex
        with cls.original_connect(cls.url) as conn:
            conn.raw.cursor().execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(cls.schema)))
        cls.addClassCleanup(cls.drop_schema)

        def isolated_connect(url=None):
            conn = cls.original_connect(cls.url)
            conn.raw.cursor().execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(cls.schema)))
            conn.execute("SET lock_timeout = '5s'")
            return conn

        from backend import app as web
        for module in (database, web):
            replacement = patch.object(module, 'connect', side_effect=isolated_connect)
            replacement.start()
            cls.addClassCleanup(replacement.stop)
        database.initialize_database()

    @classmethod
    def drop_schema(cls):
        with cls.original_connect(cls.url) as conn:
            conn.raw.cursor().execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))

    def setUp(self):
        mode = patch.dict(os.environ, LOYALTY_DEMO_MODE='1', VERCEL='')
        mode.start()
        self.addCleanup(mode.stop)
        self.client = app.test_client()
        self.buyer = self.student('Buyer')
        self.seller = self.student('Seller')
        self.other = self.student('Other')
        with self.client.session_transaction() as session:
            session['student_id'] = self.buyer
        self.card = None

    def student(self, name):
        key = uuid4().hex
        with database.connect() as conn:
            return conn.execute("""INSERT INTO students(student_number, full_name, email, study_program, study_year)
                VALUES (?, ?, ?, 'Computing', 2) RETURNING student_id""", (key, name + key, key + '@example.edu')).fetchone()[0]

    def product(self, price='10000.00', seller=None):
        with database.connect() as conn:
            return conn.execute("""INSERT INTO products(seller_id, category_id, product_name, description, price, item_condition)
                VALUES (?, 1, ?, 'Reward integration test', ?, 'Good') RETURNING product_id""",
                (seller or self.seller, 'Reward item ' + uuid4().hex, Decimal(price))).fetchone()[0]

    def balance(self):
        with database.connect() as conn:
            return loyalty.summary(conn, self.buyer)

    def order(self, purchase_id):
        with database.connect() as conn:
            return conn.execute('SELECT * FROM purchases WHERE purchase_id=?', (purchase_id,)).fetchone()

    def checkout(self, product_id=None, requested='0', **extra):
        product_id = product_id or self.product()
        self.client.get(f'/checkout/{product_id}')
        if not self.card:
            response = post_json(self.client, '/api/demo-card', dict(buyer_id=str(self.buyer),
                number='4242424242424242', holder_name='Test Student', expiry='12/39', cvv='123'))
            self.assertEqual(response.status_code, 201)
            self.card = response.json['card']['card_id']
        form = dict(buyer_id=str(self.buyer), payment_method='Demo Card', payment_reference=str(uuid4()),
                    card_id=self.card, demo_result='approved', reward_points=requested)
        form.update(extra)
        return post_form(self.client, f'/checkout/{product_id}', form), form, product_id

    def buy(self, price='10000.00', requested='0'):
        response, form, _ = self.checkout(self.product(price), requested)
        self.assertEqual(response.status_code, 303, response.text)
        with database.connect() as conn:
            purchase_id = conn.execute('SELECT purchase_id FROM purchases WHERE payment_reference=?', (form['payment_reference'],)).fetchone()[0]
        return purchase_id

    def pending(self, *, mode='demo', method='Demo Card', price='10000.00'):
        product = self.product(price)
        with database.connect() as conn:
            return conn.execute("""INSERT INTO purchases(buyer_id, product_id, agreed_price, payment_method,
                seller_payout, payment_status, payment_reference, loyalty_mode)
                VALUES (?, ?, ?, ?, ?, 'Pending', ?, ?) RETURNING purchase_id""",
                (self.buyer, product, Decimal(price), method, Decimal(price), str(uuid4()), mode)).fetchone()[0]

    def test_new_and_existing_users_start_at_zero(self):
        self.assertEqual(self.balance()['balance'], 0)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM students s LEFT JOIN loyalty_accounts a USING(student_id) WHERE a.account_id IS NULL').fetchone()[0], 0)

    def test_balance_failure_renders_safe_service_unavailable(self):
        with patch.object(loyalty, 'summary', side_effect=RuntimeError('private-database-detail')):
            response = self.client.get('/rewards')
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(b'private-database-detail', response.data)

    def test_successful_purchase_and_duplicate_completion(self):
        purchase = self.buy()
        self.assertEqual(self.balance()['balance'], 500)
        with database.connect() as conn:
            for _ in range(3):
                self.assertEqual(loyalty.award_cashback(conn, purchase), 500)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM loyalty_transactions WHERE purchase_id=?', (purchase,)).fetchone()[0], 1)
        self.assertEqual(self.balance()['balance'], 500)

    def test_pending_failed_cancelled_do_not_earn(self):
        for state in ('pending', 'failed', 'cancelled'):
            purchase = self.pending()
            with database.connect() as conn:
                conn.execute('UPDATE purchases SET loyalty_state=?, reward_cashback=500 WHERE purchase_id=?', (state, purchase))
                self.assertEqual(loyalty.award_cashback(conn, purchase), 0)
        self.assertEqual(self.balance()['balance'], 0)

    def test_declined_checkout_is_atomic(self):
        response, _, product = self.checkout(demo_result='declined')
        self.assertEqual(response.status_code, 402)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM purchases WHERE product_id=?', (product,)).fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT status FROM products WHERE product_id=?', (product,)).fetchone()[0], 'Available')
        self.assertEqual(self.balance()['balance'], 0)

    def test_valid_redemption_cashback_and_seller_proceeds(self):
        self.buy('100000.00')
        purchase = self.buy(requested='3000')
        row = self.order(purchase)
        self.assertEqual((row['agreed_price'], row['reward_money_paid'], row['reward_platform_subsidy']),
                         (Decimal('10000'), Decimal('7000'), Decimal('3000')))
        self.assertEqual((row['seller_payout'], row['platform_fee']), (Decimal('9700'), Decimal('300')))
        self.assertEqual(row['reward_cashback'], 350)
        self.assertEqual(self.balance()['balance'], 2350)

    def test_excessive_and_invalid_redemptions_leave_no_purchase(self):
        self.buy('100000.00')
        for value, status in (('5001', 409), ('3001', 400), ('-1', 400), ('1.5', 400), ('NaN', 400), ('1e2', 400)):
            response, _, product = self.checkout(requested=value)
            self.assertEqual(response.status_code, status, response.text)
            with database.connect() as conn:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM purchases WHERE product_id=?', (product,)).fetchone()[0], 0)
        self.assertEqual(self.balance()['balance'], 5000)

    def test_checkout_retry_has_one_redemption_and_one_earn(self):
        self.buy('100000.00')
        response, form, product = self.checkout(requested='3000')
        self.assertEqual(response.status_code, 303)
        self.assertEqual(post_form(self.client, f'/checkout/{product}', form).status_code, 303)
        self.assertEqual(self.balance()['balance'], 2350)
        self.assertEqual(post_form(self.client, f'/checkout/{product}', {**form, 'reward_points': '2000'}).status_code, 409)
        self.assertEqual(self.balance()['balance'], 2350)

    def test_refund_restores_redemption_and_reverses_cashback_once(self):
        self.buy('100000.00')
        purchase = self.buy(requested='3000')
        for _ in range(2):
            self.assertEqual(post_form(self.client, f'/rewards/purchases/{purchase}/refund').status_code, 303)
        account = self.balance()
        self.assertEqual((account['balance'], account['total_refunded'], account['total_reversed']), (5000, 3000, 350))
        with database.connect() as conn:
            self.assertEqual(loyalty.award_cashback(conn, purchase), 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM loyalty_transactions WHERE purchase_id=?', (purchase,)).fetchone()[0], 4)

    def test_failure_and_cancellation_release_pending_redemption_once(self):
        self.buy('100000.00')
        for state in ('failed', 'cancelled'):
            purchase = self.pending()
            with database.connect() as conn:
                loyalty.reserve_redemption(conn, purchase, self.buyer, 1000)
            self.assertEqual(self.balance()['balance'], 4000)
            with database.connect() as conn:
                loyalty.reverse_rewards(conn, purchase, self.buyer, state=state)
                loyalty.reverse_rewards(conn, purchase, self.buyer, state=state)
            self.assertEqual(self.balance()['balance'], 5000)

    def test_spent_cashback_reversal_creates_debt_and_blocks_spending(self):
        original = self.buy()
        self.buy('2000.00', requested='500')
        self.assertEqual(self.balance()['balance'], 75)
        self.assertEqual(post_form(self.client, f'/rewards/purchases/{original}/refund').status_code, 303)
        self.assertEqual((self.balance()['balance'], self.balance()['available']), (-425, 0))
        self.assertEqual(self.checkout(requested='1')[0].status_code, 409)
        self.assertIn(b'Reward adjustment outstanding', self.client.get('/rewards').data)
        self.buy()
        self.assertEqual(self.balance()['balance'], 75)

    def test_guest_and_different_buyer_cannot_spend_account_points(self):
        self.buy('100000.00')
        self.assertEqual(self.checkout(requested='100', buyer_id=str(self.other))[0].status_code, 409)
        with self.client.session_transaction() as session:
            session.clear()
        self.assertEqual(self.checkout(requested='100')[0].status_code, 409)
        response, form, _ = self.checkout(requested='0')
        self.assertEqual(response.status_code, 303)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT loyalty_mode FROM purchases WHERE payment_reference=?', (form['payment_reference'],)).fetchone()[0], 'none')
        self.assertEqual(self.balance()['balance'], 5000)

    def test_authentication_ownership_csrf_and_history_isolation(self):
        purchase = self.buy()
        order = self.order(purchase)
        other = app.test_client()
        self.assertEqual(other.get('/rewards').status_code, 302)
        self.assertEqual(post_form(other, f'/rewards/purchases/{purchase}/refund').status_code, 302)
        self.assertEqual(post_form(other, '/rewards/quote/1').status_code, 302)
        with other.session_transaction() as session:
            session['student_id'] = self.other
        self.assertEqual(post_form(other, f'/rewards/purchases/{purchase}/refund').status_code, 404)
        self.assertEqual(other.get(f'/payments/{order["payment_reference"]}').status_code, 404)
        self.assertEqual(app.test_client().get(f'/payments/{order["payment_reference"]}').status_code, 404)
        self.assertIn(b'Your rewards story starts here', other.get(f'/rewards?student_id={self.buyer}').data)
        self.assertEqual(self.client.post(f'/rewards/purchases/{purchase}/refund').status_code, 400)
        self.assertEqual(self.client.post('/rewards/quote/1', data={'points': '0'}).status_code, 400)
        self.assertEqual(self.client.get('/rewards?page=-1').status_code, 400)
        self.assertEqual(self.client.get('/rewards?page=abc').status_code, 400)

    def test_self_purchase_is_rejected_and_cannot_earn(self):
        product = self.product(seller=self.buyer)
        self.assertEqual(self.checkout(product)[0].status_code, 400)
        with database.connect() as conn:
            purchase = conn.execute("""INSERT INTO purchases(buyer_id, product_id, agreed_price, payment_method,
                seller_payout, payment_status, loyalty_mode, loyalty_state, reward_cashback)
                VALUES (?, ?, 10000, 'Demo Card', 10000, 'Demo paid', 'demo', 'completed', 500) RETURNING purchase_id""",
                (self.buyer, product)).fetchone()[0]
            self.assertEqual(loyalty.award_cashback(conn, purchase), 0)
        self.assertEqual(self.balance()['balance'], 0)

    def test_concurrent_redemptions_cannot_double_spend(self):
        self.buy('100000.00')
        purchases = [self.pending(), self.pending()]
        barrier = Barrier(2)
        def redeem(purchase):
            try:
                with database.connect() as conn:
                    barrier.wait(timeout=5)
                    loyalty.reserve_redemption(conn, purchase, self.buyer, 3000)
                return 'ok'
            except LoyaltyError:
                return 'insufficient'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(redeem, purchases))
        self.assertCountEqual(results, ['ok', 'insufficient'])
        self.assertEqual(self.balance()['balance'], 2000)

    def test_concurrent_completion_and_refund_are_idempotent(self):
        purchase = self.buy()
        barrier = Barrier(2)
        def refund(_):
            with database.connect() as conn:
                barrier.wait(timeout=5)
                loyalty.reverse_rewards(conn, purchase, self.buyer)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(refund, range(2)))
        self.assertEqual(self.balance()['balance'], 0)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM loyalty_transactions WHERE purchase_id=?', (purchase,)).fetchone()[0], 2)

    def test_concurrent_first_completion_awards_only_once(self):
        purchase = self.pending()
        with database.connect() as conn:
            loyalty.reserve_redemption(conn, purchase, self.buyer, 0)
            conn.execute("UPDATE purchases SET loyalty_state='completed', payment_status='Demo paid' WHERE purchase_id=?", (purchase,))
        barrier = Barrier(2)
        def complete(_):
            with database.connect() as conn:
                barrier.wait(timeout=5)
                return loyalty.award_cashback(conn, purchase)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(complete, range(2))), [500, 500])
        self.assertEqual(self.balance()['balance'], 500)

    def test_completion_racing_refund_cannot_leave_earned_points(self):
        purchase = self.pending()
        with database.connect() as conn:
            loyalty.reserve_redemption(conn, purchase, self.buyer, 0)
            conn.execute("UPDATE purchases SET loyalty_state='completed', payment_status='Demo paid' WHERE purchase_id=?", (purchase,))
        barrier = Barrier(2)
        def operation(kind):
            with database.connect() as conn:
                barrier.wait(timeout=5)
                if kind == 'earn':
                    loyalty.award_cashback(conn, purchase)
                else:
                    loyalty.reverse_rewards(conn, purchase, self.buyer)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(operation, ('earn', 'refund')))
        self.assertEqual(self.balance()['balance'], 0)
        self.assertEqual(self.order(purchase)['loyalty_state'], 'refunded')

    def test_production_simulator_neither_earns_nor_redeems(self):
        self.buy('100000.00')
        with patch.dict(os.environ, LOYALTY_DEMO_MODE='0'):
            self.assertEqual(self.checkout(requested='1')[0].status_code, 409)
            self.buy()
            self.assertEqual(self.balance()['balance'], 5000)
            self.assertIn(b'Rewards require verified payment', self.client.get('/rewards').data)

    def test_verified_completion_requires_stored_evidence(self):
        with patch.dict(os.environ, LOYALTY_DEMO_MODE='0'):
            purchase = self.pending(mode='verified', method='Bank Transfer')
            with database.connect() as conn:
                loyalty.reserve_redemption(conn, purchase, self.buyer, 0)
                conn.execute("UPDATE purchases SET loyalty_state='completed' WHERE purchase_id=?", (purchase,))
                self.assertEqual(loyalty.award_cashback(conn, purchase), 0)
                conn.execute('UPDATE purchases SET reward_verified_at=CURRENT_TIMESTAMP, reward_verification_reference=? WHERE purchase_id=?',
                             ('test-provider:' + uuid4().hex, purchase))
                self.assertEqual(loyalty.award_cashback(conn, purchase), 500)
            self.assertEqual(self.balance()['balance'], 500)

    def test_verified_mode_cannot_launder_simulated_payment(self):
        purchase = self.pending(mode='verified')
        with patch.dict(os.environ, LOYALTY_DEMO_MODE='0'), database.connect() as conn:
            conn.execute("""UPDATE purchases SET loyalty_state='completed', payment_status='Demo paid',
                reward_cashback=500, reward_verified_at=CURRENT_TIMESTAMP, reward_verification_reference=?
                WHERE purchase_id=?""", ('fake:' + uuid4().hex, purchase))
            self.assertEqual(loyalty.award_cashback(conn, purchase), 0)
        self.assertEqual(self.balance()['balance'], 0)

    def test_safe_rollback_refuses_to_destroy_reward_history(self):
        self.buy()
        with self.assertRaises(database.psycopg2.Error):
            with database.connect() as conn:
                conn.executescript((database.BASE_DIR / 'backend/rollbacks/011_loyalty_rewards.sql').read_text())
        self.assertEqual(self.balance()['balance'], 500)

    def test_forged_client_amount_status_and_owner_are_ignored(self):
        response, form, _ = self.checkout(price='0.01', cashback='9999999', balance='9999999', payment_status='Verified', student_id=str(self.other))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.balance()['balance'], 500)
        product = self.product()
        result = post_form(self.client, f'/rewards/quote/{product}', {'points': '0', 'price': '1', 'student_id': str(self.other)})
        self.assertEqual(result.json['original'], '10000.00')
        self.assertEqual(result.json['cashback'], 500)

    def test_ledger_is_append_only_and_balances_reconcile(self):
        purchase = self.buy()
        for command in ('UPDATE loyalty_transactions SET points=999 WHERE purchase_id=?',
                        'DELETE FROM loyalty_transactions WHERE purchase_id=?'):
            with self.assertRaises(database.psycopg2.IntegrityError):
                with database.connect() as conn:
                    conn.execute(command, (purchase,))
        with database.connect() as conn:
            row = conn.execute('''SELECT a.balance, COALESCE(SUM(t.points),0) FROM loyalty_accounts a
                LEFT JOIN loyalty_transactions t USING(account_id) WHERE a.student_id=? GROUP BY a.account_id''', (self.buyer,)).fetchone()
            self.assertEqual(row[0], row[1])
        self.assertEqual(self.balance()['balance'], 500)

    def test_database_blocks_direct_balance_change_and_snapshot_tampering(self):
        purchase = self.buy()
        for statement, arguments in (
            ('UPDATE loyalty_accounts SET balance=balance+1, total_earned=total_earned+1 WHERE student_id=?', (self.buyer,)),
            ('UPDATE purchases SET reward_cashback=999 WHERE purchase_id=?', (purchase,)),
            ("UPDATE purchases SET loyalty_state='pending' WHERE purchase_id=?", (purchase,))):
            with self.assertRaises(database.psycopg2.IntegrityError):
                with database.connect() as conn:
                    conn.execute(statement, arguments)
        self.assertEqual(self.balance()['balance'], 500)

    def test_duplicate_insert_conflict_has_no_balance_side_effect(self):
        purchase = self.buy()
        with database.connect() as conn:
            conn.execute('''INSERT INTO loyalty_transactions(account_id, purchase_id, transaction_type,
                points, reason_code, idempotency_key, mode)
                SELECT account_id, purchase_id, transaction_type, points, reason_code, idempotency_key, mode
                FROM loyalty_transactions WHERE purchase_id=? ON CONFLICT DO NOTHING''', (purchase,))
        self.assertEqual(self.balance()['balance'], 500)

    def test_dashboard_checkout_receipt_and_errors_in_three_languages(self):
        purchase = self.buy()
        order = self.order(purchase)
        product = self.product()
        for code, heading in (('en', 'Your campus rewards'), ('ru', 'Ваши студенческие бонусы'), ('kk', 'Студенттік бонустарыңыз')):
            self.client.set_cookie('language', code)
            self.assertIn(heading, self.client.get('/rewards').text)
            self.assertEqual(self.client.get(f'/checkout/{product}').status_code, 200)
            self.assertEqual(self.client.get(f'/payments/{order["payment_reference"]}').status_code, 200)
            response = post_form(self.client, f'/rewards/quote/{product}', {'points': '-1'})
            self.assertEqual(response.status_code, 400)
            expected = i18n.CATALOGS.get(code, {}).get('Enter a non-negative whole number of reward points.', 'Enter a non-negative whole number of reward points.')
            self.assertEqual(response.json['error'], expected)

    def test_quote_apply_and_remove_without_balance_mutation(self):
        self.buy('100000.00')
        product = self.product()
        applied = post_form(self.client, f'/rewards/quote/{product}', {'points': '3000'}).json
        self.assertEqual((applied['payable'], applied['cashback']), ('7000.00', 350))
        removed = post_form(self.client, f'/rewards/quote/{product}', {'points': '0'}).json
        self.assertEqual((removed['payable'], removed['cashback']), ('10000.00', 500))
        self.assertEqual(self.balance()['balance'], 5000)

    def test_migration_backfill_preserves_data_and_safe_rollback_reapplies(self):
        schema = 'test_loyalty_migration_' + uuid4().hex
        with type(self).original_connect(self.url) as conn:
            conn.raw.cursor().execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            conn.raw.cursor().execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            conn.executescript(database.POSTGRES_SCHEMA)
            conn.executescript('CREATE TABLE schema_migrations(version TEXT PRIMARY KEY)')
            for migration in sorted((database.BASE_DIR / 'backend/migrations').glob('*.sql')):
                if migration.name == '011_loyalty_rewards.sql':
                    continue
                conn.executescript(migration.read_text())
                conn.execute('INSERT INTO schema_migrations(version) VALUES (?)', (migration.name,))
            conn.execute("INSERT INTO students(student_number, full_name, email, study_program, study_year) VALUES ('existing','Existing Student','existing@example.edu','CS',2)")
            before = tuple(conn.execute('SELECT * FROM students').fetchone())
            database.apply_migrations(conn)
            database.apply_migrations(conn)
            self.assertEqual(tuple(conn.execute('SELECT * FROM students').fetchone()), before)
            self.assertEqual(conn.execute('SELECT balance FROM loyalty_accounts').fetchone()[0], 0)
            conn.executescript((database.BASE_DIR / 'backend/rollbacks/011_loyalty_rewards.sql').read_text())
            self.assertEqual(tuple(conn.execute('SELECT * FROM students').fetchone()), before)
            database.apply_migrations(conn)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM loyalty_accounts').fetchone()[0], 1)
            # Roll back this entire disposable migration exercise, including DDL.
            conn.rollback()

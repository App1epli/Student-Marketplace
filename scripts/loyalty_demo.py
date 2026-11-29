"""Prepare or run the isolated local academic demonstration. Never uses .env DBs."""
import argparse
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true', help='Migrate and seed local demo data, then exit')
    parser.add_argument('--port', type=int, default=8001)
    args = parser.parse_args()
    # Set these BEFORE importing database/app, whose existing loader reads .env.
    # Explicit process DATABASE_URL is honored, subject to the local-only guard.
    os.environ.setdefault('DATABASE_URL', 'postgresql://127.0.0.1:55439/loyalty_demo')
    os.environ['DATABASE_URL_UNPOOLED'] = os.environ['DATABASE_URL']
    os.environ['LOYALTY_DEMO_MODE'] = '1'
    os.environ.setdefault('SECRET_KEY', secrets.token_hex(32))
    from backend import database, loyalty
    from backend.app import app
    # Guard every execution path, before migration, seed or server startup.
    with database.connect() as conn:
        loyalty.demo_enabled(conn)
    if args.prepare:
        from werkzeug.security import generate_password_hash
        database.initialize_database()
        with database.connect() as conn:
            conn.execute("""INSERT INTO students(student_number, full_name, email, study_program, study_year)
                VALUES ('loyalty-demo-local', 'Loyalty Demo Student', 'rewards-demo@example.edu', 'Computing', 2)
                ON CONFLICT DO NOTHING""")
            buyer = conn.execute("SELECT student_id FROM students WHERE student_number='loyalty-demo-local'").fetchone()[0]
            conn.execute("""INSERT INTO student_credentials(student_id, email, password_hash) VALUES (?, ?, ?)
                ON CONFLICT DO NOTHING""", (buyer, 'rewards-demo@example.edu', generate_password_hash('CampusRewards2026!')))
            seller = conn.execute('SELECT MIN(student_id) FROM students WHERE student_id<>?', (buyer,)).fetchone()[0]
            category = conn.execute('SELECT MIN(category_id) FROM categories').fetchone()[0]
            for name, price in (('Rewards demo: first purchase', '100000.00'),
                                ('Rewards demo: redeem points', '10000.00'),
                                ('Rewards demo: another find', '10000.00')):
                conn.execute("""INSERT INTO products(seller_id, category_id, product_name, description, price, item_condition)
                    SELECT ?, ?, ?, 'Local simulated rewards presentation item', ?, 'New'
                    WHERE NOT EXISTS (SELECT 1 FROM products WHERE product_name=? AND seller_id=?)""",
                    (seller, category, name, price, name, seller))
        print('Local demo prepared. Existing orders and balances were preserved.')
        print('Sample-only login: rewards-demo@example.edu / CampusRewards2026!')
        return
    app.run(host='127.0.0.1', port=args.port, debug=False)


if __name__ == '__main__':
    main()

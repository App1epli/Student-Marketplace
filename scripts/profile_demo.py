"""Prepare/run a local-only profile presentation; never inherits a shared .env DB."""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import sys
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare',action='store_true')
    parser.add_argument('--port',type=int,default=8004)
    args=parser.parse_args()
    # Set before importing the existing environment loader. The shared .env is
    # never edited or selected as a fallback connection by this launcher.
    os.environ.setdefault('DATABASE_URL','postgresql://127.0.0.1:55443/loyalty_profile_demo')
    os.environ['DATABASE_URL_UNPOOLED']=os.environ['DATABASE_URL']
    os.environ['LOYALTY_DEMO_MODE']='1'
    os.environ.setdefault('SECRET_KEY',secrets.token_hex(32))
    from backend import database,loyalty
    from backend.app import app
    with database.connect() as conn:
        loyalty.demo_enabled(conn)
    if not args.prepare:
        app.run(host='127.0.0.1',port=args.port,debug=False)
        return
    from werkzeug.security import generate_password_hash
    from backend.cards import add_card
    from backend.payments import complete_purchase
    database.initialize_database()
    with database.connect() as conn:
        users={}
        for kind,name in [('seller','Campus Demo Seller'),('buyer','Campus Demo Buyer')]:
            email=f'profile-{kind}@example.edu'
            conn.execute('''INSERT INTO students(student_number,full_name,email,study_program,study_year)
                VALUES (?,?,?,'Computer Science',3) ON CONFLICT DO NOTHING''',('profile-demo-'+kind,name,email))
            users[kind]=conn.execute('SELECT student_id FROM students WHERE student_number=?',('profile-demo-'+kind,)).fetchone()[0]
            conn.execute('''INSERT INTO student_credentials(student_id,email,password_hash) VALUES (?,?,?)
                ON CONFLICT DO NOTHING''',(users[kind],email,generate_password_hash('CampusProfile2026!')))
        conn.execute('''INSERT INTO student_profiles(student_id,biography) VALUES (?,?) ON CONFLICT DO NOTHING''',
                     (users['seller'],'Local demonstration account. Books, useful tech, and a little more room in the dorm.'))
        seed_seller=conn.execute('SELECT MIN(student_id) FROM students WHERE student_id NOT IN (?,?)',tuple(users.values())).fetchone()[0]
        products={}
        for key,name,price,seller,status in (
            ('completed','Profile demo: completed sale','10000',users['seller'],'Available'),
            ('another','Profile demo: another sale','8000',users['seller'],'Available'),
            ('refunded','Profile demo: refunded sale','6000',users['seller'],'Available'),
            ('purchase','Profile demo: my purchase','2500',seed_seller,'Available'),
            ('active','Profile demo: desk companion','4500',users['seller'],'Available'),
            ('reserved','Profile demo: study essentials','3500',users['seller'],'Available'),
            ('hidden','Profile demo: archived find','2000',users['seller'],'Removed')):
            conn.execute('''INSERT INTO products(seller_id,category_id,product_name,description,price,item_condition,status)
                SELECT ?,1,?,'Isolated local presentation listing',?,'Good',?
                WHERE NOT EXISTS (SELECT 1 FROM products WHERE seller_id=? AND product_name=?)''',(seller,name,price,status,seller,name))
            products[key]=conn.execute('SELECT product_id FROM products WHERE seller_id=? AND product_name=?',(seller,name)).fetchone()[0]
        wallet=hashlib.sha256(b'local-profile-presentation-fixtures').hexdigest()
        for key in ('completed','another','refunded','purchase'):
            product_id=products[key]
            buyer=users['seller'] if key=='purchase' else users['buyer']
            existing=conn.execute('SELECT purchase_id FROM purchases WHERE product_id=?',(product_id,)).fetchone()
            if existing:
                continue
            card=add_card(conn,dict(buyer_id=str(buyer),number='4242424242424242',holder_name='Demo Student',expiry='12/39',cvv='123'),wallet)
            reference=str(uuid5(NAMESPACE_URL,'local-profile-purchase:'+str(product_id)))
            complete_purchase(conn,product_id=product_id,buyer_id=buyer,method='Demo Card',reference=reference,
                              card_id=card['card_id'],wallet_hash=wallet,authenticated_buyer_id=buyer)
            purchase_id=conn.execute('SELECT purchase_id FROM purchases WHERE product_id=?',(product_id,)).fetchone()[0]
            if key=='refunded':
                loyalty.reverse_rewards(conn,purchase_id,buyer)
            elif key in ('completed','another'):
                conn.execute('''INSERT INTO seller_reviews(purchase_id,stars,comment) VALUES (?,?,?)
                    ON CONFLICT DO NOTHING''',(purchase_id,5 if key=='completed' else 4,
                    'Friendly seller and a useful find.' if key=='completed' else 'Clear communication. Thank you!'))
        conn.execute('INSERT INTO product_bookings(product_id,student_id) VALUES (?,?) ON CONFLICT DO NOTHING',
                     (products['reserved'],users['buyer']))
    print('Local profile presentation prepared; existing profile edits, orders and reviews were preserved.')
    print('Sample-only seller login: profile-seller@example.edu / CampusProfile2026!')
    print('Sample-only buyer login: profile-buyer@example.edu / CampusProfile2026!')


if __name__=='__main__':
    main()

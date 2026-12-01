"""Profile privacy, lifecycle, editing, uploads, sessions and migration tests.

Integration fixtures use disposable schemas in an explicit local loyalty_* DB.
No shared Neon connection or production write is permitted by this module.
"""
import ast
from decimal import Decimal
from io import BytesIO
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from flask import template_rendered
from PIL import Image
from psycopg2 import sql
from psycopg2.extensions import make_dsn, parse_dsn
from werkzeug.security import generate_password_hash, check_password_hash

from backend import app as web, database, i18n, loyalty, profiles
from backend.payments import calculate_seller_amounts
from tests.test_app import post_form


class ProfilePolicyTests(unittest.TestCase):
    def test_unicode_initials_and_safe_fallback(self):
        for name, expected in [('Aruzhan Medetkhan','AM'),('Әлия Жан','ӘЖ'),('Иван','И'),('  ','?')]:
            self.assertEqual(profiles.initials(name), expected)

    def test_public_projection_does_not_select_private_fields(self):
        from unittest.mock import MagicMock
        conn = MagicMock()
        profiles.public_profile(conn, 1)
        statement = conn.execute.call_args.args[0]
        for field in ('email','student_number','password_hash','study_program','balance','role','session_version'):
            self.assertNotIn(field, statement)

    def test_dynamic_labels_and_errors_are_localized(self):
        messages={text for options in (profiles.TABS,profiles.LISTING_FILTERS,profiles.ORDER_FILTERS,profiles.PERIODS) for _,text in options}
        messages.update(('Profile updated.','Password updated. Other sessions have been signed out.','Profile unavailable',
                         'Only completed purchases from another seller can be reviewed.','Seller profile',
                         'Active listings','Sold products','Completed purchases','Average seller rating',
                         'Available reward points','Recorded seller proceeds','Completed sales after commission'))
        for call in ast.walk(ast.parse((database.BASE_DIR/'backend/profiles.py').read_text(encoding='utf-8'))):
            if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='ProfileError' and isinstance(call.args[0],ast.Constant):
                messages.add(call.args[0].value)
        for code in ('ru','kk'):
            self.assertFalse(messages-i18n.CATALOGS[code].keys())


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'),'TEST_DATABASE_URL is not set')
class ProfilePostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ['TEST_DATABASE_URL']
        target=urlsplit(cls.url)
        if target.hostname not in ('127.0.0.1','localhost','::1') or not target.path.startswith('/loyalty_'):
            raise RuntimeError('Profile tests require an isolated local loyalty_* database')
        cls.original_connect=database.connect
        cls.schema='test_profiles_'+uuid4().hex
        with cls.original_connect(cls.url) as conn:
            conn.raw.cursor().execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(cls.schema)))
        cls.addClassCleanup(cls.drop_schema)
        def isolated_connect(url=None):
            conn=cls.original_connect(cls.url)
            conn.raw.cursor().execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(cls.schema)))
            return conn
        for module in (database,web):
            replacement=patch.object(module,'connect',side_effect=isolated_connect)
            replacement.start()
            cls.addClassCleanup(replacement.stop)
        database.initialize_database()

    @classmethod
    def drop_schema(cls):
        with cls.original_connect(cls.url) as conn:
            conn.raw.cursor().execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))

    def setUp(self):
        self.client=web.app.test_client()
        self.user=self.student('Account Buyer')
        self.seller=self.student('Public Seller')
        self.other=self.student('Unrelated Student')
        self.sign_in(self.client,self.user['student_id'])

    def student(self,name):
        key=uuid4().hex
        values=dict(student_number='private-number-'+key, full_name=name+' '+key[:6], email=key+'@private.example.edu',
                    study_program='Private Program '+key[:8], study_year=2)
        with database.connect() as conn:
            row=conn.execute('''INSERT INTO students(student_number,full_name,email,study_program,study_year)
                VALUES (?,?,?,?,?) RETURNING student_id''',tuple(values.values())).fetchone()
            values['student_id']=row[0]
            conn.execute('INSERT INTO student_credentials(student_id,email,password_hash) VALUES (?,?,?)',
                         (row[0],values['email'],generate_password_hash('OriginalPass2026!')))
        return values

    def sign_in(self,client,student_id):
        with client.session_transaction() as sess:
            sess['student_id']=student_id
            sess['session_version']=0

    def product(self, *, seller=None, name=None, status='Available', price='10000.00'):
        seller=seller or self.user['student_id']
        with database.connect() as conn:
            return conn.execute('''INSERT INTO products(seller_id,category_id,product_name,description,price,item_condition,status)
                VALUES (?,1,?,'Profile test item',?,'Good',?) RETURNING product_id''',
                (seller,name or 'Profile item '+uuid4().hex,Decimal(price),status)).fetchone()[0]

    def order(self, *, seller=None, buyer=None, name=None, price='10000.00', payment='Demo paid', mode='none', state='pending', days=0, verified=False):
        seller=seller or self.seller['student_id']
        buyer=buyer or self.user['student_id']
        product=self.product(seller=seller,name=name,status='Sold',price=price)
        fee,payout=calculate_seller_amounts(Decimal(price))
        with database.connect() as conn:
            row=conn.execute('''INSERT INTO purchases(buyer_id,product_id,agreed_price,payment_method,payment_status,
                payment_reference,platform_fee,seller_payout,commission_rate,loyalty_mode,loyalty_state,
                purchase_date,reward_verified_at,reward_verification_reference)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP-(?*INTERVAL '1 day'),
                    CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END,?) RETURNING purchase_id''',
                (buyer,product,Decimal(price),'Bank Transfer' if mode=='verified' else 'Demo Card',payment,str(uuid4()),
                 fee,payout,Decimal('0.03'),mode,state,days,verified,'provider:'+uuid4().hex if verified else None)).fetchone()
        return row[0],product

    def valid_form(self, **changes):
        data=dict(full_name='Updated Student',study_program='Computer Science',study_year='3',biography='Hello, campus!')
        data.update(changes)
        return data

    def context(self,path):
        captured=[]
        def receiver(sender,template,context,**extra):
            captured.append(context)
        with template_rendered.connected_to(receiver,web.app):
            response=self.client.get(path)
        self.assertEqual(response.status_code,200,response.text)
        return captured[-1],response

    def test_authenticated_profile_and_all_tabs_render(self):
        for section,_ in profiles.TABS:
            response=self.client.get('/profile/'+section)
            self.assertEqual(response.status_code,200,response.text)
            self.assertIn(self.user['full_name'],response.text)
        self.assertEqual(self.client.get('/profile/edit').status_code,200)

    def test_unauthenticated_private_routes_are_protected(self):
        guest=web.app.test_client()
        for path in ['/profile','/profile/edit']+['/profile/'+key for key,_ in profiles.TABS]:
            self.assertEqual(guest.get(path).status_code,302)
        self.assertEqual(post_form(guest,'/profile/edit',self.valid_form()).status_code,302)
        self.assertEqual(post_form(guest,'/profile/password',{}).status_code,302)

    def test_edit_supported_fields_and_keep_identity_credentials(self):
        with database.connect() as conn:
            before=conn.execute('SELECT * FROM student_credentials WHERE student_id=?',(self.user['student_id'],)).fetchone()
        self.assertEqual(post_form(self.client,'/profile/edit',self.valid_form()).status_code,303)
        with database.connect() as conn:
            row=conn.execute('SELECT * FROM students WHERE student_id=?',(self.user['student_id'],)).fetchone()
            self.assertEqual((row['full_name'],row['study_program'],row['study_year']),('Updated Student','Computer Science',3))
            self.assertEqual((row['email'],row['student_number']),(self.user['email'],self.user['student_number']))
            self.assertEqual(tuple(conn.execute('SELECT * FROM student_credentials WHERE student_id=?',(self.user['student_id'],)).fetchone()),tuple(before))
            self.assertEqual(conn.execute('SELECT biography FROM student_profiles WHERE student_id=?',(self.user['student_id'],)).fetchone()[0],'Hello, campus!')

    def test_invalid_fields_rejected_without_partial_edits(self):
        for changes in (dict(full_name='x'),dict(full_name='x'*121),dict(full_name='New\nName'),
                        dict(study_program=''),dict(study_year='5'),dict(study_year='2.5'),dict(biography='x'*501)):
            self.assertEqual(post_form(self.client,'/profile/edit',self.valid_form(**changes)).status_code,400)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT full_name FROM students WHERE student_id=?',(self.user['student_id'],)).fetchone()[0],self.user['full_name'])

    def test_mass_assignment_and_foreign_profile_edits_rejected(self):
        for field,value in [('student_id',self.other['student_id']),('role','admin'),('reward_balance','999999'),
                            ('email','changed@example.edu'),('student_number','changed'),('verified','1')]:
            self.assertEqual(post_form(self.client,'/profile/edit',self.valid_form(**{field:str(value)})).status_code,400)
        self.assertEqual(post_form(self.client,f"/profile/{self.other['student_id']}/edit",self.valid_form()).status_code,404)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT full_name FROM students WHERE student_id=?',(self.other['student_id'],)).fetchone()[0],self.other['full_name'])
            self.assertEqual(loyalty.summary(conn,self.user['student_id'])['balance'],0)
            self.assertIsNone(conn.execute('SELECT 1 FROM user_roles WHERE student_id=?',(self.user['student_id'],)).fetchone())

    def test_csrf_required_for_profile_password_and_avatar(self):
        self.assertEqual(self.client.post('/profile/edit',data=self.valid_form()).status_code,400)
        self.assertEqual(self.client.post('/profile/password',data={}).status_code,400)

    def test_public_profile_never_contains_private_fields_or_hidden_products(self):
        public=self.product(seller=self.seller['student_id'],name='Public listing marker')
        self.product(seller=self.seller['student_id'],name='Private hidden marker',status='Removed')
        self.order(seller=self.seller['student_id'],name='Private order marker')
        with database.connect() as conn:
            conn.execute('INSERT INTO student_profiles(student_id,biography) VALUES (?,?)',(self.seller['student_id'],'Public bio marker'))
            projected=profiles.public_profile(conn,self.seller['student_id'])
            self.assertEqual(set(projected.keys()),{'student_id','full_name','biography','avatar_id'})
        response=web.app.test_client().get('/sellers/'+str(self.seller['student_id']))
        self.assertEqual(response.status_code,200)
        for allowed in (self.seller['full_name'],'Public bio marker','Public listing marker'):
            self.assertIn(allowed,response.text)
        for private in (self.seller['email'],self.seller['student_number'],self.seller['study_program'],
                        'Private hidden marker','Private order marker','Available reward points','Recorded seller proceeds'):
            self.assertNotIn(private,response.text)

    def test_public_unknown_and_oversized_ids_return_not_found(self):
        for path in ('/sellers/2147483647','/sellers/999999999999999999999','/avatars/'+str(uuid4())):
            self.assertEqual(self.client.get(path).status_code,404)

    def test_public_profile_escapes_user_content(self):
        response=post_form(self.client,'/profile/edit',self.valid_form(full_name='<script>name</script>',biography='<img src=x onerror=alert(1)>'))
        self.assertEqual(response.status_code,303)
        public=web.app.test_client().get('/sellers/'+str(self.user['student_id']))
        self.assertIn('&lt;script&gt;',public.text)
        self.assertIn('&lt;img',public.text)
        self.assertNotIn('<script>name</script>',public.text)

    def test_own_listing_filters_and_active_booking(self):
        own=self.user['student_id']
        active=self.product(name='My active marker')
        reserved=self.product(name='My reserved marker')
        self.product(name='My hidden marker',status='Removed')
        self.product(name='My sold marker',status='Sold')
        self.product(seller=self.other['student_id'],name='Foreign product marker')
        with database.connect() as conn:
            conn.execute('INSERT INTO product_bookings(product_id,student_id) VALUES (?,?)',(reserved,self.other['student_id']))
        for status,name in [('active','My active marker'),('reserved','My reserved marker'),('hidden','My hidden marker'),('sold','My sold marker')]:
            context,response=self.context('/profile/listings?status='+status)
            self.assertEqual([row['product_name'] for row in context['entries']],[name])
            self.assertNotIn('Foreign product marker',response.text)
        self.assertEqual(self.client.get('/profile/listings?status=../secret').status_code,400)

    def test_listing_edit_withdraw_restore_and_other_owner_rejection(self):
        own=self.product()
        foreign=self.product(seller=self.other['student_id'])
        self.assertEqual(post_form(self.client,f'/listings/{foreign}/delete').status_code,404)
        self.assertEqual(self.client.get(f'/listings/{foreign}/edit').status_code,404)
        data=dict(product_name='Updated listing marker',description='Updated text',price='12000',category_id='1',item_condition='Good')
        self.assertEqual(post_form(self.client,f'/listings/{foreign}/edit',data).status_code,404)
        self.assertEqual(post_form(self.client,f'/listings/{own}/edit',data).status_code,303)
        self.assertEqual(post_form(self.client,f'/listings/{own}/delete').status_code,303)
        self.assertEqual(post_form(self.client,f'/listing/{own}/restore').status_code,303)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT product_name,status FROM products WHERE product_id=?',(own,)).fetchone()[0],'Updated listing marker')

    def test_sold_or_order_linked_products_cannot_be_edited_or_withdrawn(self):
        _,product=self.order(seller=self.user['student_id'],buyer=self.other['student_id'])
        with database.connect() as conn:
            # An old or pending order may still point at an Available product.
            conn.execute("UPDATE products SET status='Available' WHERE product_id=?",(product,))
        self.assertEqual(self.client.get(f'/listings/{product}/edit').status_code,404)
        self.assertEqual(post_form(self.client,f'/listings/{product}/delete').status_code,404)
        data=dict(product_name='Cannot change',description='No change',price='1',category_id='1',item_condition='Good')
        self.assertEqual(post_form(self.client,f'/listings/{product}/edit',data).status_code,404)

    def test_purchases_and_sales_are_scoped_to_authenticated_user(self):
        self.order(name='Own purchase marker')
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],name='Own sale marker')
        self.order(seller=self.seller['student_id'],buyer=self.other['student_id'],name='Unrelated order marker')
        purchases=self.client.get('/profile/purchases?student_id='+str(self.other['student_id']))
        sales=self.client.get('/profile/sales?student_id='+str(self.other['student_id']))
        self.assertIn('Own purchase marker',purchases.text)
        self.assertNotIn('Own sale marker',purchases.text)
        self.assertIn('Own sale marker',sales.text)
        self.assertNotIn('Own purchase marker',sales.text)
        self.assertNotIn('Unrelated order marker',purchases.text+sales.text)

    def test_statistics_exclude_pending_cancelled_failed_and_refunded(self):
        for state in ('cancelled','failed','refunded'):
            self.order(seller=self.user['student_id'],buyer=self.other['student_id'],state=state,mode='demo')
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],payment='Pending')
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],payment='Not recorded')
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'])
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],mode='verified',state='completed',verified=True,payment='Pending')
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],mode='verified',state='completed',verified=False,payment='Pending')
        context,_=self.context('/profile/sales')
        self.assertEqual(context['stats']['completed_sales'],2)
        self.assertEqual(context['stats']['simulated_sales'],1)
        self.assertEqual(context['stats']['revenue'],Decimal('19400.00'))
        self.assertEqual(context['stats']['completed_purchases'],0)

    def test_period_and_status_filters_use_recorded_data(self):
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],price='10000',name='Recent sale')
        self.order(seller=self.user['student_id'],buyer=self.other['student_id'],price='20000',name='Older sale',days=70)
        for period in ('month','30days'):
            context,response=self.context('/profile/sales?period='+period)
            self.assertEqual(context['stats']['revenue'],Decimal('9700.00'))
            self.assertNotIn('Older sale',response.text)
        context,response=self.context('/profile/sales?period=all&status=completed')
        self.assertEqual(context['stats']['revenue'],Decimal('29100.00'))
        self.assertEqual(sum(row['count'] for row in context['chart']),2)
        self.assertEqual(self.client.get('/profile/sales?period=invalid').status_code,400)

    def test_ratings_and_distribution_use_eligible_existing_reviews(self):
        valid,_=self.order()
        second,_=self.order(buyer=self.other['student_id'])
        cancelled,_=self.order(mode='demo',state='cancelled')
        with database.connect() as conn:
            for purchase,stars,text in [(valid,5,'A useful seller'),(second,3,'Good communication'),(cancelled,1,'Excluded legacy review')]:
                conn.execute('INSERT INTO seller_reviews(purchase_id,stars,comment) VALUES (?,?,?)',(purchase,stars,text))
            result=profiles.review_summary(conn,self.seller['student_id'])
        self.assertEqual((result['average'],result['count']),(Decimal('4.0'),2))
        self.assertEqual({row['stars']:row['count'] for row in result['distribution']},{5:1,4:0,3:1,2:0,1:0})
        public=web.app.test_client().get('/sellers/'+str(self.seller['student_id']))
        self.assertIn('A useful seller',public.text)
        self.assertNotIn('Excluded legacy review',public.text)

    def test_review_ownership_lifecycle_and_duplicate_update(self):
        completed,_=self.order()
        for state in ('pending','cancelled','failed','refunded'):
            invalid,_=self.order(payment='Pending' if state=='pending' else 'Demo paid',state=state,mode='demo')
            self.assertEqual(post_form(self.client,f'/reviews/{invalid}',dict(stars='5')).status_code,409)
        self_review,_=self.order(seller=self.user['student_id'])
        self.assertEqual(post_form(self.client,f'/reviews/{self_review}',dict(stars='5')).status_code,409)
        for stars in ('5','4'):
            self.assertEqual(post_form(self.client,f'/reviews/{completed}',dict(stars=stars,comment='Real review',return_view='profile')).status_code,303)
        other=web.app.test_client();self.sign_in(other,self.other['student_id'])
        self.assertEqual(post_form(other,f'/reviews/{completed}',dict(stars='1')).status_code,403)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT stars FROM seller_reviews WHERE purchase_id=?',(completed,)).fetchone()[0],4)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM seller_reviews WHERE purchase_id=?',(completed,)).fetchone()[0],1)

    def test_existing_loyalty_summary_and_ledger_are_reused(self):
        purchase,_=self.order()
        with patch.dict(os.environ,LOYALTY_DEMO_MODE='1',VERCEL=''),database.connect() as conn:
            loyalty.enroll_demo_purchase(conn,purchase,self.user['student_id'],0)
        context,response=self.context('/profile/rewards')
        self.assertEqual(context['account']['available'],500)
        self.assertEqual(context['account']['total_earned'],500)
        self.assertEqual(len(context['entries']),1)
        self.assertIn('Open Rewards Dashboard',response.text)
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM loyalty_accounts WHERE student_id=?',(self.user['student_id'],)).fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM loyalty_transactions WHERE purchase_id=?',(purchase,)).fetchone()[0],1)

    def test_platform_discount_does_not_reduce_seller_revenue(self):
        seed,_=self.order(price='100000.00')
        purchase,_=self.order()
        with patch.dict(os.environ,LOYALTY_DEMO_MODE='1',VERCEL=''),database.connect() as conn:
            loyalty.enroll_demo_purchase(conn,seed,self.user['student_id'],0)
            loyalty.enroll_demo_purchase(conn,purchase,self.user['student_id'],3000)
        context,_=self.context('/profile/purchases')
        discounted=next(row for row in context['entries'] if row['purchase_id']==purchase)
        self.assertEqual((discounted['agreed_price'],discounted['reward_money_paid'],discounted['cashback']),
                         (Decimal('10000.00'),Decimal('7000.00'),350))
        seller_client=web.app.test_client();self.sign_in(seller_client,self.seller['student_id'])
        self.assertIn('106 700.00 ₸',seller_client.get('/profile/sales').text)

    def avatar_bytes(self):
        data=BytesIO()
        image=Image.new('RGB',(400,300),'purple')
        exif=Image.Exif();exif[270]='Private camera metadata'
        image.save(data,format='JPEG',exif=exif)
        return data.getvalue()

    def test_avatar_upload_reencodes_and_uses_public_opaque_identifier(self):
        data=self.valid_form(avatar=(BytesIO(self.avatar_bytes()),'../../unsafe-name.jpg'))
        self.assertEqual(post_form(self.client,'/profile/edit',data).status_code,303)
        with database.connect() as conn:
            avatar_id=conn.execute('SELECT avatar_id FROM student_profiles WHERE student_id=?',(self.user['student_id'],)).fetchone()[0]
        response=web.app.test_client().get('/avatars/'+str(avatar_id))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.mimetype,'image/jpeg')
        with Image.open(BytesIO(response.data)) as image:
            self.assertEqual(image.size,(256,256))
            self.assertFalse(image.getexif())
        self.assertNotIn(b'Private camera metadata',response.data)
        self.assertIn('immutable',response.headers['Cache-Control'])

    def test_invalid_and_oversized_avatars_do_not_change_profile(self):
        for content,name in [(b'<svg onload="alert(1)"></svg>','bad.svg'),(b'x'*1048577,'large.jpg'),(b'not an image','bad.png')]:
            response=post_form(self.client,'/profile/edit',self.valid_form(avatar=(BytesIO(content),name)))
            self.assertEqual(response.status_code,400)
            response.close()
            response.request.close()
        with database.connect() as conn:
            self.assertEqual(conn.execute('SELECT full_name FROM students WHERE student_id=?',(self.user['student_id'],)).fetchone()[0],self.user['full_name'])

    def test_avatar_removal_falls_back_to_initials(self):
        post_form(self.client,'/profile/edit',self.valid_form(avatar=(BytesIO(self.avatar_bytes()),'photo.jpg')))
        with database.connect() as conn:
            old=conn.execute('SELECT avatar_id FROM student_profiles WHERE student_id=?',(self.user['student_id'],)).fetchone()[0]
        self.assertEqual(post_form(self.client,'/profile/edit',self.valid_form(remove_avatar='1')).status_code,303)
        self.assertEqual(self.client.get('/avatars/'+str(old)).status_code,404)
        with database.connect() as conn:
            self.assertIsNone(conn.execute('SELECT avatar_data FROM student_profiles WHERE student_id=?',(self.user['student_id'],)).fetchone()[0])

    def test_password_change_requires_current_password_and_validation(self):
        wrong=dict(current_password='wrong',new_password='NewPassword2026!',confirm_password='NewPassword2026!')
        self.assertEqual(post_form(self.client,'/profile/password',wrong).status_code,403)
        for new,confirm in [('short','short'),('x'*129,'x'*129),('NewPassword2026!','mismatch')]:
            self.assertEqual(post_form(self.client,'/profile/password',dict(current_password='OriginalPass2026!',new_password=new,confirm_password=confirm)).status_code,400)
        with database.connect() as conn:
            row=conn.execute('SELECT password_hash,session_version FROM student_credentials WHERE student_id=?',(self.user['student_id'],)).fetchone()
            self.assertTrue(check_password_hash(row['password_hash'],'OriginalPass2026!'))
            self.assertEqual(row['session_version'],0)

    def test_password_change_revokes_only_own_other_sessions(self):
        old=web.app.test_client();self.sign_in(old,self.user['student_id'])
        other=web.app.test_client();self.sign_in(other,self.other['student_id'])
        self.client.set_cookie('language','ru')
        data=dict(current_password='OriginalPass2026!',new_password='NewPassword2026!',confirm_password='NewPassword2026!')
        self.assertEqual(post_form(self.client,'/profile/password',data).status_code,303)
        self.assertEqual(self.client.get('/profile').status_code,200)
        self.assertEqual(self.client.get_cookie('language').value,'ru')
        self.assertEqual(old.get('/profile').status_code,302)
        self.assertEqual(other.get('/profile').status_code,200)
        login=web.app.test_client()
        self.assertEqual(post_form(login,'/login',dict(email=self.user['email'],password='OriginalPass2026!')).status_code,401)
        self.assertEqual(post_form(login,'/login',dict(email=self.user['email'],password='NewPassword2026!')).status_code,302)
        self.assertEqual(login.get('/profile').status_code,200)

    def test_registration_date_is_real_and_missing_date_has_fallback(self):
        context,_=self.context('/profile')
        with database.connect() as conn:
            actual=conn.execute('SELECT created_at FROM student_credentials WHERE student_id=?',(self.user['student_id'],)).fetchone()[0]
        self.assertEqual(context['person']['registered_at'],actual)
        with database.connect() as conn:
            conn.execute('DELETE FROM student_credentials WHERE student_id=?',(self.user['student_id'],))
        context,response=self.context('/profile')
        self.assertIsNone(context['person']['registered_at'])
        self.assertIn('Registration date unavailable',response.text)

    def test_three_languages_render_every_account_tab_and_public_profile(self):
        for code,label in [('en','My profile'),('ru','Мой профиль'),('kk','Менің профилім')]:
            self.client.set_cookie('language',code)
            for section,_ in profiles.TABS:
                response=self.client.get('/profile/'+section)
                self.assertEqual(response.status_code,200,response.text)
                self.assertIn(label,response.text)
            self.assertEqual(self.client.get('/profile/edit').status_code,200)
            self.assertEqual(self.client.get('/sellers/'+str(self.seller['student_id'])).status_code,200)

    def test_listing_pagination_is_bounded_and_has_no_duplicates(self):
        for index in range(21):
            self.product(name=f'Pagination item {index:02}')
        first,_=self.context('/profile/listings')
        second,_=self.context('/profile/listings?page=2')
        self.assertEqual((len(first['entries']),len(second['entries'])),(20,1))
        self.assertTrue(first['has_next'])
        self.assertFalse(second['has_next'])
        self.assertFalse({r['product_id'] for r in first['entries']} & {r['product_id'] for r in second['entries']})
        for value in ('0','-1','abc','10001','1;DROP TABLE students'):
            self.assertEqual(self.client.get('/profile/listings?page='+value).status_code,400)

    def test_profile_migration_is_additive_and_empty_rollback_reapplies(self):
        schema='test_profile_migration_'+uuid4().hex
        with type(self).original_connect(self.url) as conn:
            conn.raw.cursor().execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            conn.raw.cursor().execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            conn.executescript(database.POSTGRES_SCHEMA)
            conn.executescript('CREATE TABLE schema_migrations(version TEXT PRIMARY KEY)')
            for migration in sorted((database.BASE_DIR/'backend/migrations').glob('*.sql')):
                if migration.name=='012_user_profiles.sql': continue
                conn.executescript(migration.read_text())
                conn.execute('INSERT INTO schema_migrations(version) VALUES (?)',(migration.name,))
            conn.execute("INSERT INTO students(student_number,full_name,email,study_program,study_year) VALUES ('kept','Kept Student','kept@example.edu','CS',2)")
            conn.execute("INSERT INTO student_credentials(student_id,email,password_hash) VALUES (1,'kept@example.edu','kept-hash')")
            before=tuple(conn.execute('SELECT * FROM students').fetchone())
            database.apply_migrations(conn);database.apply_migrations(conn)
            self.assertEqual(tuple(conn.execute('SELECT * FROM students').fetchone()),before)
            self.assertEqual(conn.execute('SELECT session_version FROM student_credentials').fetchone()[0],0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM student_profiles').fetchone()[0],0)
            conn.executescript((database.BASE_DIR/'backend/rollbacks/012_user_profiles.sql').read_text())
            database.apply_migrations(conn)
            self.assertEqual(tuple(conn.execute('SELECT * FROM students').fetchone()),before)
            conn.rollback()

    def test_schema_rollback_refuses_to_discard_edited_profiles(self):
        post_form(self.client,'/profile/edit',self.valid_form())
        with self.assertRaises(database.psycopg2.Error):
            with database.connect() as conn:
                conn.executescript((database.BASE_DIR/'backend/rollbacks/012_user_profiles.sql').read_text())
        self.assertEqual(self.client.get('/profile').status_code,200)


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'TEST_DATABASE_URL is not set')
class ProfileReleaseTests(unittest.TestCase):
    def test_profile_release_requires_migration_012(self):
        url = os.environ['TEST_DATABASE_URL']
        target = parse_dsn(url)
        if (target.get('host') not in ('127.0.0.1', 'localhost', '::1')
                or target.get('hostaddr', '127.0.0.1') not in ('127.0.0.1', '::1')
                or not target.get('dbname', '').startswith('loyalty_')):
            self.fail('The release rehearsal requires a local loyalty_* test database')

        schema = 'test_profile_release_' + uuid4().hex
        with database.connect(url) as conn:
            conn.raw.cursor().execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(self.drop_schema, url, schema)

        scoped_url = make_dsn(url, options=f'-c search_path={schema}')
        migrations = database.BASE_DIR / 'backend' / 'migrations'
        email = 'profile-release@example.edu'
        password = 'ReleaseTestPass2026!'
        with patch.dict(os.environ, DATABASE_URL=scoped_url, DATABASE_URL_UNPOOLED=scoped_url,
                        LOYALTY_DEMO_MODE='0'):
            with database.connect() as conn:
                conn.executescript(database.POSTGRES_SCHEMA)
                conn.execute('''CREATE TABLE schema_migrations (
                    version TEXT PRIMARY KEY, applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
                for migration in sorted(migrations.glob('*.sql')):
                    if migration.name >= '012_user_profiles.sql':
                        break
                    conn.executescript(migration.read_text(encoding='utf-8'))
                    conn.execute('INSERT INTO schema_migrations (version) VALUES (?)', (migration.name,))
                student_id = conn.execute('''INSERT INTO students
                    (student_number, full_name, email, study_program, study_year)
                    VALUES ('release-demo', 'Release Demo Student', ?, 'Information Systems', 2)
                    RETURNING student_id''', (email,)).fetchone()[0]
                conn.execute('INSERT INTO student_credentials (student_id, email, password_hash) VALUES (?,?,?)',
                             (student_id, email, generate_password_hash(password)))

            client = web.app.test_client()
            credentials = {'email': email, 'password': password}
            health = client.get('/api/health')
            self.assertEqual(health.status_code, 503)
            self.assertEqual(health.json['schema'], 'migration_required')
            self.assertEqual(post_form(client, '/login?next=/profile', credentials).status_code, 503)

            database.migrate_database()

            health = client.get('/api/health')
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json['database'], 'ok')
            profile = post_form(client, '/login?next=/profile', credentials, follow_redirects=True)
            self.assertEqual(profile.status_code, 200)
            self.assertEqual(profile.request.path, '/profile')
            self.assertIn('Release Demo Student', profile.text)

    def drop_schema(self, url, schema):
        with database.connect(url) as conn:
            conn.raw.cursor().execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

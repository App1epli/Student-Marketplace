"""Catalog discovery behavior against disposable local PostgreSQL schemas."""
from decimal import Decimal
from html import unescape
import os
import re
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from backend import catalog_filters as filters, database, i18n
from backend.app import app
from tests import test_profiles as fixture
from tests.test_app import post_form


class CatalogFilterValidationTests(unittest.TestCase):
    def test_invalid_money_is_never_rounded_or_interpolated(self):
        for value in ('-1','NaN','Infinity','1e3','0.001','1,000','100000000','1;DROP TABLE products','9'*100):
            with self.subTest(value=value):
                parsed=filters.parse({'min_price':value})
                self.assertIn('min_price',parsed.errors)
                self.assertIsNone(parsed.minimum)
        self.assertEqual(filters.parse({'min_price':'125,50'}).minimum,Decimal('125.50'))
        self.assertFalse(filters.parse({'min_price':'0','max_price':'99999999.99'}).errors)

    def test_invalid_sort_cannot_become_sql(self):
        parsed=filters.parse({'sort':'price; DROP TABLE products','condition':'unknown'})
        self.assertIn('sort',parsed.errors);self.assertIn('condition',parsed.errors)
        self.assertEqual(parsed.order_by,filters.ORDER_BY['price_asc'])

    def test_dynamic_sort_labels_and_validation_are_localized(self):
        messages=set(dict(filters.SORT_OPTIONS).values())
        for args in ({'min_price':'bad'},{'max_price':'bad'},{'min_price':'2','max_price':'1'},
                     {'sort':'bad'},{'condition':'bad'},{'q':'x'*201}):
            messages.update(filters.parse(args).errors.values())
        for code in ('ru','kk'):self.assertFalse(messages-i18n.CATALOGS[code].keys())


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'),'TEST_DATABASE_URL is not set')
class CatalogFilterPostgreSQLTests(unittest.TestCase):
    setUpClass=classmethod(fixture.ProfilePostgreSQLTests.setUpClass.__func__)
    drop_schema=classmethod(fixture.ProfilePostgreSQLTests.drop_schema.__func__)
    student=fixture.ProfilePostgreSQLTests.student
    sign_in=fixture.ProfilePostgreSQLTests.sign_in
    product=fixture.ProfilePostgreSQLTests.product
    context=fixture.ProfilePostgreSQLTests.context

    def setUp(self):
        fixture.ProfilePostgreSQLTests.setUp(self)
        self.prefix='Discovery '+uuid4().hex
        self.products=[]
        for index,(price,condition) in enumerate((('101.25','New'),('250.50','Like New'),('800','Good'),('5000','Fair'))):
            pid=self.product(seller=self.seller['student_id'],name=self.prefix+' '+str(index),price=price)
            with database.connect() as conn:
                conn.execute("UPDATE products SET item_condition=?,listed_at=CURRENT_TIMESTAMP-(?*INTERVAL '1 day') WHERE product_id=?",(condition,3-index,pid))
            self.products.append(pid)

    def view(self,**values):
        args=dict(q=self.prefix,**values)
        context,response=self.context('/?'+urlencode(args))
        return context,response,[r['product_id'] for r in context['rows']]

    def test_combined_search_category_price_and_condition(self):
        _,_,ids=self.view(category='1',min_price='200',max_price='900',condition='Like New')
        self.assertEqual(ids,[self.products[1]])

    def test_decimal_boundaries_are_inclusive_with_comma_input(self):
        _,_,ids=self.view(min_price='101,25',max_price='250.50')
        self.assertEqual(ids,self.products[:2])
        _,_,ids=self.view(min_price='250.50',max_price='250.50')
        self.assertEqual(ids,[self.products[1]])

    def test_independent_minimum_maximum_and_zero(self):
        self.assertEqual(self.view(min_price='800')[2],self.products[2:])
        self.assertEqual(self.view(max_price='101.25')[2],self.products[:1])
        self.assertEqual(self.view(max_price='0')[2],[])

    def test_sorting_and_tie_breaks_use_real_records(self):
        self.assertEqual(self.view()[2],self.products)
        self.assertEqual(self.view(sort='price_desc')[2],list(reversed(self.products)))
        self.assertEqual(self.view(sort='newest')[2],list(reversed(self.products)))
        pid=self.product(seller=self.seller['student_id'],name=self.prefix+' tie',price='250.50')
        ids=self.view(sort='price_asc')[2]
        self.assertLess(ids.index(self.products[1]),ids.index(pid))

    def test_search_is_case_insensitive_and_wildcards_are_literal(self):
        _,_,ids=self.view()
        ctx,_=self.context('/?'+urlencode({'q':self.prefix.lower()}))
        self.assertEqual([r['product_id'] for r in ctx['rows']],ids)
        pid=self.product(name='Literal%_! '+uuid4().hex)
        ctx,_=self.context('/?'+urlencode({'q':'Literal%_!'}))
        self.assertEqual([r['product_id'] for r in ctx['rows']],[pid])

    def test_invalid_input_returns_clear_error_without_results(self):
        for values in ({'min_price':'-1'},{'max_price':'bad'},{'min_price':'900','max_price':'200'},
                       {'sort':'drop table products'},{'condition':'bad'},{'q':'x'*201}):
            response=self.client.get('/?'+urlencode(values))
            self.assertEqual(response.status_code,400)
            self.assertIn(b'Check your filters',response.data)
            self.assertNotIn('class="listing market-card"',response.text)
            self.assertIn('aria-invalid="true"',response.text)

    def test_category_links_preserve_every_filter_and_scope(self):
        ctx,response,ids=self.view(scope='mine',status='All',min_price='100',max_price='900',condition='Good',sort='newest')
        links=[unescape(link) for link in re.findall(r'href="([^"]+)" class="category-link',response.text)]
        self.assertTrue(links)
        for link in links:
            query=parse_qs(urlsplit(link).query)
            self.assertEqual(query['q'],[self.prefix]);self.assertEqual(query['scope'],['mine'])
            for key,value in {'min_price':'100','max_price':'900','condition':'Good','sort':'newest','status':'All'}.items():
                self.assertEqual(query[key],[value])

    def test_single_chip_removes_only_one_filter_and_reset_keeps_scope(self):
        ctx,_,_=self.view(scope='liked',min_price='100',max_price='900',condition='Good',sort='newest')
        chip=next(c for c in ctx['filter_chips'] if c['label']=='Minimum price')
        query=parse_qs(urlsplit(chip['url']).query)
        self.assertNotIn('min_price',query)
        self.assertEqual(query['max_price'],['900']);self.assertEqual(query['condition'],['Good'])
        self.assertEqual(query['q'],[self.prefix]);self.assertEqual(query['scope'],['liked'])
        reset=parse_qs(urlsplit(ctx['reset_filters_url']).query)
        self.assertEqual(reset,{'scope':['liked']})

    def test_liked_and_booked_filters_keep_owner_scoping(self):
        with database.connect() as conn:
            conn.execute('INSERT INTO liked_products(student_id,product_id) VALUES (?,?)',(self.user['student_id'],self.products[1]))
            conn.execute('INSERT INTO liked_products(student_id,product_id) VALUES (?,?)',(self.other['student_id'],self.products[2]))
            conn.execute('INSERT INTO product_bookings(product_id,student_id) VALUES (?,?)',(self.products[1],self.user['student_id']))
            conn.execute('INSERT INTO product_bookings(product_id,student_id) VALUES (?,?)',(self.products[2],self.other['student_id']))
        self.assertEqual(self.view(scope='liked',min_price='200',max_price='900')[2],[self.products[1]])
        self.assertEqual(self.view(scope='booked',min_price='200',max_price='900')[2],[self.products[1]])
        for scope in ('mine','liked','booked'):
            self.assertEqual(app.test_client().get('/?scope='+scope+'&min_price=1').status_code,302)

    def test_like_action_retains_new_filters(self):
        result=post_form(self.client,f'/items/{self.products[0]}/like',dict(liked='1',return_view='catalog',return_q=self.prefix,
            return_category='1',return_status='Available',return_scope='',return_min_price='100',return_max_price='500',return_condition='New',return_sort='newest'))
        self.assertEqual(result.status_code,303)
        query=parse_qs(urlsplit(result.location).query)
        self.assertEqual(query['min_price'],['100']);self.assertEqual(query['sort'],['newest'])
        self.assertEqual(query['condition'],['New'])

    def test_empty_results_have_reset_and_filters_escape_user_text(self):
        _,response,ids=self.view(min_price='10000')
        self.assertFalse(ids);self.assertIn(b'Reset filters',response.data)
        response=self.client.get('/?'+urlencode({'q':'<script>alert(1)</script>'}))
        self.assertNotIn('<script>alert(1)</script>',response.text)
        self.assertIn('&lt;script&gt;',response.text)

    def test_three_languages_render_filters_errors_and_empty_state(self):
        for code in ('en','ru','kk'):
            self.client.set_cookie('language',code)
            for suffix,status in (('?min_price=900&max_price=100',400),('?max_price=0&sort=newest',200),('?condition=Good&sort=price_desc',200)):
                response=self.client.get('/'+suffix)
                self.assertEqual(response.status_code,status)
                self.assertIn('name="min_price"',response.text)
                self.assertIn('name="condition"',response.text)
                self.assertIn('name="sort"',response.text)

    def test_promoted_items_do_not_ignore_active_filters(self):
        with database.connect() as conn:
            conn.execute("INSERT INTO listing_promotions(product_id,student_id,duration_days,demo_price,starts_at,expires_at) VALUES (?,?,1,100,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP+INTERVAL '1 day')",(self.products[3],self.seller['student_id']))
        _,response,_=self.view(max_price='200')
        self.assertNotIn('class="hot-offers"',response.text)

    def test_rating_action_retains_filters_and_search_is_not_translated(self):
        result=post_form(self.client,f'/items/{self.products[0]}/rating',dict(stars='5',return_view='catalog',return_q=self.prefix,
            return_min_price='100',return_max_price='900',return_condition='New',return_sort='newest',return_status='Available'))
        self.assertEqual(result.status_code,303)
        query=parse_qs(urlsplit(result.location).query)
        self.assertEqual(query['min_price'],['100']);self.assertEqual(query['condition'],['New'])
        self.assertEqual(query['sort'],['newest']);self.assertEqual(query['q'],[self.prefix])
        self.client.set_cookie('language','ru')
        ctx,_=self.context('/?q=Good')
        chip=next(c for c in ctx['filter_chips'] if c['label']=='Search')
        self.assertEqual(chip['value'],'Good');self.assertFalse(chip['translate_value'])

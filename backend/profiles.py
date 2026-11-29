"""Private account views and explicitly projected public seller information.

Products, orders, conversations, seller_reviews and reward services remain the
authoritative systems. No profile endpoint writes purchase or loyalty records.
"""
from decimal import Decimal
from io import BytesIO
import re
from uuid import uuid4

from flask import Blueprint, Response, abort, g, redirect, render_template, request, session, url_for
from PIL import Image, ImageOps
from werkzeug.security import check_password_hash, generate_password_hash

from backend import auth, database, loyalty
from backend.media import prepare_photos

bp = Blueprint('profiles', __name__)
TABS = (('overview', 'Overview'), ('listings', 'My listings'), ('purchases', 'Purchases'),
        ('sales', 'Sales'), ('reviews', 'Reviews'), ('rewards', 'Rewards'), ('settings', 'Settings'))
LISTING_FILTERS = (('all', 'All listings'), ('active', 'Active'), ('reserved', 'Reserved'),
                   ('sold', 'Sold'), ('hidden', 'Hidden'))
ORDER_FILTERS = (('all', 'All transactions'), ('completed', 'Completed'), ('pending', 'Pending'),
                 ('refunded', 'Refunded'), ('cancelled', 'Cancelled'), ('failed', 'Failed'),
                 ('not-recorded', 'Not recorded'))
PERIODS = (('all', 'All time'), ('month', 'Current month'), ('30days', 'Last 30 days'))


class ProfileError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def completed_sql(purchase='pu', product='p'):
    # Identifiers are code-owned; no request value is interpolated into SQL.
    if purchase != 'pu' or product not in ('p', 'pr'):
        raise ValueError('Unexpected SQL alias')
    return f"""({purchase}.buyer_id <> {product}.seller_id
        AND {purchase}.loyalty_state NOT IN ('cancelled','failed','refunded') AND (
        ({purchase}.loyalty_mode='none' AND {purchase}.payment_status='Demo paid') OR
        ({purchase}.loyalty_mode='demo' AND {purchase}.loyalty_state='completed' AND {purchase}.payment_status='Demo paid') OR
        ({purchase}.loyalty_mode='verified' AND {purchase}.loyalty_state='completed'
            AND {purchase}.payment_method <> 'Demo Card' AND {purchase}.reward_verified_at IS NOT NULL
            AND NULLIF(trim({purchase}.reward_verification_reference),'') IS NOT NULL)))"""


def state_sql():
    return f"""CASE WHEN pu.loyalty_state IN ('refunded','cancelled','failed') THEN pu.loyalty_state
        WHEN {completed_sql()} THEN 'completed'
        WHEN pu.payment_status='Pending' OR pu.loyalty_mode<>'none' THEN 'pending'
        ELSE 'not-recorded' END"""


def initials(name):
    parts = str(name or '').split()
    return ''.join(word[0] for word in (parts[:1] + parts[-1:] if len(parts) > 1 else parts)).upper() or '?'


def page_number():
    text = request.args.get('page', '1')
    if not re.fullmatch(r'[0-9]{1,5}', text) or not 1 <= int(text) <= 10000:
        raise ProfileError('Invalid profile page.')
    return int(text)


def selected(name, options, default='all'):
    value = request.args.get(name, default)
    if value not in dict(options):
        raise ProfileError('Choose a valid dashboard filter.')
    return value


def own_profile(conn, student_id):
    return conn.execute('''SELECT s.student_id, s.full_name, s.email, s.study_program, s.study_year,
        c.created_at AS registered_at, COALESCE(sp.biography,'') AS biography, sp.avatar_id
        FROM students s LEFT JOIN student_credentials c ON c.student_id=s.student_id
        LEFT JOIN student_profiles sp ON sp.student_id=s.student_id WHERE s.student_id=?''', (student_id,)).fetchone()


def public_profile(conn, student_id):
    # Whitelist at the SQL boundary: private columns are never loaded here.
    return conn.execute('''SELECT s.student_id, s.full_name, COALESCE(sp.biography,'') AS biography, sp.avatar_id
        FROM students s LEFT JOIN student_profiles sp ON sp.student_id=s.student_id
        WHERE s.student_id=?''', (student_id,)).fetchone()


def review_summary(conn, student_id):
    rows = conn.execute(f'''SELECT rv.stars, COUNT(*) AS count FROM seller_reviews rv
        JOIN purchases pu ON pu.purchase_id=rv.purchase_id JOIN products p ON p.product_id=pu.product_id
        WHERE p.seller_id=? AND {completed_sql()} GROUP BY rv.stars''', (student_id,)).fetchall()
    counts = {stars: 0 for stars in range(1, 6)}
    counts.update({row['stars']: row['count'] for row in rows})
    total = sum(counts.values())
    average = (Decimal(sum(stars * count for stars, count in counts.items())) / total).quantize(Decimal('0.1')) if total else None
    return dict(count=total, average=average,
                distribution=[dict(stars=stars, count=counts[stars], percent=counts[stars]*100//total if total else 0)
                              for stars in range(5, 0, -1)])


def reviews(conn, student_id, page=1):
    return conn.execute(f'''SELECT rv.stars, rv.comment, rv.created_at, buyer.full_name AS reviewer, p.product_name
        FROM seller_reviews rv JOIN purchases pu ON pu.purchase_id=rv.purchase_id
        JOIN products p ON p.product_id=pu.product_id JOIN students buyer ON buyer.student_id=pu.buyer_id
        WHERE p.seller_id=? AND {completed_sql()} ORDER BY rv.created_at DESC, rv.purchase_id DESC
        LIMIT 21 OFFSET ?''', (student_id, (page-1)*20)).fetchall()


def listing_stats(conn, student_id):
    return dict(conn.execute('''SELECT
        COUNT(*) FILTER (WHERE p.status='Available' AND NOT EXISTS (SELECT 1 FROM product_bookings b WHERE b.product_id=p.product_id AND b.expires_at>CURRENT_TIMESTAMP)) AS active,
        COUNT(*) FILTER (WHERE p.status='Available' AND EXISTS (SELECT 1 FROM product_bookings b WHERE b.product_id=p.product_id AND b.expires_at>CURRENT_TIMESTAMP)) AS reserved,
        COUNT(*) FILTER (WHERE p.status='Sold') AS sold
        FROM products p WHERE p.seller_id=?''', (student_id,)).fetchone())


def listing_rows(conn, student_id, status='all', page=1, *, public=False, viewer_id=None):
    clauses, params = ['p.seller_id=?'], [student_id]
    if public:
        clauses.append("p.status='Available'")
    elif status in ('active', 'reserved'):
        clauses.append("p.status='Available'")
        clauses.append(('NOT ' if status == 'active' else '') + 'EXISTS (SELECT 1 FROM product_bookings b WHERE b.product_id=p.product_id AND b.expires_at>CURRENT_TIMESTAMP)')
    elif status in ('sold', 'hidden'):
        clauses.append('p.status=?')
        params.append('Sold' if status == 'sold' else 'Removed')
    return conn.execute('''SELECT p.product_id, p.seller_id, p.product_name, p.description, p.price,
        p.item_condition, p.status, p.listed_at, c.category_name, s.full_name AS seller,
        (SELECT photo_id FROM product_photos ph WHERE ph.product_id=p.product_id ORDER BY position LIMIT 1) AS photo_id,
        (SELECT student_id FROM product_bookings b WHERE b.product_id=p.product_id AND b.expires_at>CURRENT_TIMESTAMP) AS booked_by,
        EXISTS (SELECT 1 FROM liked_products l WHERE l.product_id=p.product_id AND l.student_id=?) AS liked,
        (SELECT ROUND(AVG(stars),1) FROM product_ratings WHERE product_id=p.product_id) AS product_rating,
        (SELECT COUNT(*) FROM product_ratings WHERE product_id=p.product_id) AS product_rating_count,
        (SELECT stars FROM product_ratings WHERE product_id=p.product_id AND student_id=?) AS my_stars
        FROM products p JOIN categories c ON c.category_id=p.category_id JOIN students s ON s.student_id=p.seller_id
        WHERE ''' + ' AND '.join(clauses) + ' ORDER BY p.listed_at DESC, p.product_id DESC LIMIT 21 OFFSET ?',
        [viewer_id, viewer_id] + params + [(page-1)*20]).fetchall()


def period_clause(period):
    return {'all': '', 'month': " AND pu.purchase_date >= date_trunc('month',CURRENT_TIMESTAMP)",
            '30days': " AND pu.purchase_date >= CURRENT_TIMESTAMP-INTERVAL '30 days'"}[period]


def order_stats(conn, student_id, period='all'):
    sales = conn.execute(f'''SELECT COUNT(*) AS completed_sales,
        COALESCE(SUM(pu.seller_payout),0) AS revenue,
        COUNT(*) FILTER (WHERE pu.payment_status='Demo paid') AS simulated_sales
        FROM purchases pu JOIN products p ON p.product_id=pu.product_id
        WHERE p.seller_id=? AND {completed_sql()}''' + period_clause(period), (student_id,)).fetchone()
    purchases = conn.execute(f'''SELECT COUNT(*) FROM purchases pu JOIN products p ON p.product_id=pu.product_id
        WHERE pu.buyer_id=? AND {completed_sql()}''', (student_id,)).fetchone()[0]
    return dict(sales, completed_purchases=purchases)


def order_rows(conn, student_id, *, seller=False, period='all', status='all', page=1):
    where = 'p.seller_id=?' if seller else 'pu.buyer_id=?'
    params = [student_id]
    if status != 'all':
        where += f' AND ({state_sql()})=?'
        params.append(status)
    return conn.execute(f'''SELECT pu.purchase_id, pu.product_id, pu.purchase_date, pu.agreed_price,
        pu.payment_status, pu.payment_method, pu.payment_reference, pu.loyalty_mode, pu.loyalty_state,
        pu.reward_points_redeemed, pu.reward_money_paid, pu.seller_payout, pu.platform_fee,
        p.product_name, p.seller_id, buyer.full_name AS buyer, seller.full_name AS seller, c.category_name,
        (SELECT photo_id FROM product_photos WHERE product_id=p.product_id ORDER BY position LIMIT 1) AS photo_id,
        (SELECT stars FROM seller_reviews WHERE purchase_id=pu.purchase_id) AS review_stars,
        (SELECT comment FROM seller_reviews WHERE purchase_id=pu.purchase_id) AS review_comment,
        COALESCE((SELECT SUM(points) FROM loyalty_transactions WHERE purchase_id=pu.purchase_id AND transaction_type IN ('EARN','CASHBACK_REVERSAL')),0) AS cashback,
        (SELECT conversation_id FROM conversations WHERE product_id=p.product_id AND buyer_id=pu.buyer_id) AS conversation_id,
        {completed_sql()} AS eligible, {state_sql()} AS dashboard_state
        FROM purchases pu JOIN products p ON p.product_id=pu.product_id
        JOIN categories c ON c.category_id=p.category_id JOIN students buyer ON buyer.student_id=pu.buyer_id
        JOIN students seller ON seller.student_id=p.seller_id WHERE {where}''' + period_clause(period) +
        ' ORDER BY pu.purchase_date DESC, pu.purchase_id DESC LIMIT 21 OFFSET ?', params + [(page-1)*20]).fetchall()


def activity(conn, student_id, period):
    rows = conn.execute(f'''SELECT date_trunc('month',pu.purchase_date)::date AS month,
        COUNT(*) AS count, SUM(pu.seller_payout) AS revenue FROM purchases pu
        JOIN products p ON p.product_id=pu.product_id WHERE p.seller_id=? AND {completed_sql()}
        AND pu.purchase_date >= date_trunc('month',CURRENT_TIMESTAMP)-INTERVAL '5 months'
        AND pu.purchase_date < date_trunc('month',CURRENT_TIMESTAMP)+INTERVAL '1 month'
        {period_clause(period)} GROUP BY 1 ORDER BY 1''', (student_id,)).fetchall()
    maximum = max((row['count'] for row in rows), default=1)
    return [dict(row, width=row['count']*100//maximum) for row in rows]


@bp.app_context_processor
def profile_helpers():
    return {'profile_initials': initials, 'profile_tabs': TABS, 'profile_listing_filters': LISTING_FILTERS,
            'profile_order_filters': ORDER_FILTERS, 'profile_periods': PERIODS,
            'profile_order_labels': dict(ORDER_FILTERS)}


@bp.get('/profile')
@bp.get('/profile/<section>')
@auth.login_required
def dashboard(section='overview'):
    if section not in dict(TABS):
        abort(404)
    page = page_number()
    status = selected('status', LISTING_FILTERS if section == 'listings' else ORDER_FILTERS)
    period = selected('period', PERIODS)
    student_id = auth.current_student()['student_id']
    with database.connect() as conn:
        person = own_profile(conn, student_id)
        rating = review_summary(conn, student_id)
        stats = dict(listing_stats(conn, student_id), **order_stats(conn, student_id, period))
        account = loyalty.summary(conn, student_id)
        g.rewards_summary = account
        entries, chart = [], []
        if section == 'listings':
            entries = listing_rows(conn, student_id, status, page)
        elif section in ('purchases', 'sales', 'overview'):
            entries = order_rows(conn, student_id, seller=section != 'purchases', period=period, status=status, page=page)
            if section == 'sales' and stats['completed_sales'] >= 2:
                chart = activity(conn, student_id, period)
        elif section == 'reviews':
            entries = reviews(conn, student_id, page)
        elif section == 'rewards':
            entries = loyalty.history(conn, student_id, page)
    return render_template('profile.html', title='My profile', person=person, rating=rating, stats=stats,
        account=account, section=section, entries=entries[:20], has_next=len(entries)>20,
        page=page, status=status, period=period, chart=chart, notice=request.args.get('notice',''))


def validate_profile(form):
    if {'student_id','seller_id','email','student_number','role','is_admin','permissions','reward_balance','balance','verified'} & set(form):
        raise ProfileError('Only the displayed profile fields can be changed.')
    name, program, bio = (form.get(key,'').strip() for key in ('full_name','study_program','biography'))
    if not 2 <= len(name) <= 120 or any(ord(c)<32 for c in name):
        raise ProfileError('Enter a name between 2 and 120 characters.')
    if not 2 <= len(program) <= 120 or any(ord(c)<32 for c in program):
        raise ProfileError('Enter a study program between 2 and 120 characters.')
    if len(bio)>500 or any(ord(c)<32 and c not in '\r\n\t' for c in bio):
        raise ProfileError('Keep your biography within 500 characters.')
    year = form.get('study_year','')
    if year not in ('1','2','3','4'):
        raise ProfileError('Choose your study year.')
    return dict(full_name=name, study_program=program, biography=bio, study_year=int(year))


def prepare_avatar(files):
    files = [file for file in files if file.filename]
    if len(files)>1:
        raise ProfileError('Upload one JPG, PNG or WebP avatar, up to 1 MB.')
    if not files:
        return None
    try:
        validated = prepare_photos(files)[0]
        with Image.open(BytesIO(validated)) as image:
            avatar = ImageOps.fit(image, (256,256))
            buffer = BytesIO()
            avatar.save(buffer, format='JPEG', quality=85, optimize=True)
            return buffer.getvalue()
    except ValueError:
        raise ProfileError('Upload one JPG, PNG or WebP avatar, up to 1 MB.') from None


@bp.route('/profile/edit', methods=['GET','POST'])
@auth.login_required
def edit():
    student_id = auth.current_student()['student_id']
    error, status = '', 200
    if request.method == 'POST':
        try:
            values = validate_profile(request.form)
            avatar = prepare_avatar(request.files.getlist('avatar'))
            remove = request.form.get('remove_avatar') == '1'
            if remove and avatar:
                raise ProfileError('Choose either a new avatar or remove the current avatar.')
            with database.connect() as conn:
                # Serialize profile edits for the authenticated account only.
                conn.execute('SELECT student_id FROM students WHERE student_id=? FOR UPDATE', (student_id,))
                conn.execute('UPDATE students SET full_name=?, study_program=?, study_year=? WHERE student_id=?',
                             (values['full_name'],values['study_program'],values['study_year'],student_id))
                conn.execute('''INSERT INTO student_profiles(student_id,biography) VALUES (?,?)
                    ON CONFLICT(student_id) DO UPDATE SET biography=EXCLUDED.biography, updated_at=CURRENT_TIMESTAMP''',
                    (student_id,values['biography']))
                if avatar or remove:
                    conn.execute('UPDATE student_profiles SET avatar_id=?, avatar_data=? WHERE student_id=?',
                                 (str(uuid4()) if avatar else None, database.psycopg2.Binary(avatar) if avatar else None, student_id))
            return redirect(url_for('profiles.dashboard', notice='Profile updated.'), code=303)
        except ProfileError as exc:
            error, status = str(exc), exc.status
    with database.connect() as conn:
        person = own_profile(conn, student_id)
    form = request.form if request.method == 'POST' else person
    return render_template('profile_edit.html', title='Edit profile', person=person, form=form, error=error), status


@bp.post('/profile/password')
@auth.login_required
def change_password():
    student_id = auth.current_student()['student_id']
    current, new, confirm = (request.form.get(key,'') for key in ('current_password','new_password','confirm_password'))
    if not current or len(current)>1024 or not 12<=len(new)<=128 or new!=confirm or current==new:
        raise ProfileError('Use a different password of 12–128 characters and matching confirmation.')
    with database.connect() as conn:
        credential = conn.execute('SELECT password_hash, session_version FROM student_credentials WHERE student_id=? FOR UPDATE', (student_id,)).fetchone()
        if not credential or not check_password_hash(credential['password_hash'], current):
            raise ProfileError('Your current password is incorrect.', 403)
        version = conn.execute('''UPDATE student_credentials SET password_hash=?, session_version=session_version+1
            WHERE student_id=? RETURNING session_version''', (generate_password_hash(new),student_id)).fetchone()[0]
    session.clear()
    session['student_id'], session['session_version'] = student_id, version
    return redirect(url_for('profiles.dashboard', section='settings', notice='Password updated. Other sessions have been signed out.'), code=303)


@bp.get('/avatars/<uuid:avatar_id>')
def avatar(avatar_id):
    with database.connect() as conn:
        row = conn.execute('SELECT avatar_data FROM student_profiles WHERE avatar_id=?', (str(avatar_id),)).fetchone()
    if not row:
        abort(404)
    response = Response(bytes(row[0]), mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'public, max-age=86400, immutable'
    return response


@bp.get('/sellers/<int:student_id>')
def seller(student_id):
    if not 0 < student_id <= 2147483647:
        abort(404)
    page = page_number()
    user = auth.current_student()
    with database.connect() as conn:
        person = public_profile(conn, student_id)
        if not person:
            abort(404)
        rating = review_summary(conn, student_id)
        listings = listing_rows(conn, student_id, page=page, public=True, viewer_id=user['student_id'] if user else None)
        listings = [dict(row, rating=rating['average']) for row in listings]
        feedback = reviews(conn, student_id)[:20]
        counts = listing_stats(conn, student_id)
        # Only public availability counts are returned, never revenue/purchases.
        public_count = counts['active']+counts['reserved']
    return render_template('seller_profile.html', title='Seller profile', person=person, rating=rating,
        entries=listings[:20], feedback=feedback, public_count=public_count, has_next=len(listings)>20,
        page=page, section='listings', status='all', period='all', search='', category='', cart_product_ids=set())


@bp.errorhandler(ProfileError)
def profile_error(error):
    return render_template('error.html', title='Profile unavailable', message=str(error)), error.status

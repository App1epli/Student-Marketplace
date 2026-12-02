"""Flask entrypoint shared by local development and Vercel."""
from __future__ import annotations

import argparse
import os
import hashlib
import re
import secrets
import threading
import time as _time
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json
from uuid import uuid4

from flask import Flask, Response, g, redirect, render_template, request, send_from_directory, session, url_for
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from backend import admin, auth, bookings, cart, catalog_filters, coupons, i18n, loyalty, messaging, messenger, moderation, notifications, offers, orders, profiles, rbac, requests_board
from backend.loyalty_rules import LoyaltyError, quote as reward_quote
from backend.database import connect, initialize_database, migrate_database, psycopg2
from backend.payments import COMMISSION_RATE, CheckoutError, complete_purchase, demo_buyer_id
from backend.cards import add_card, get_card
from backend.media import prepare_photos
from backend.session_config import PersistentSessionInterface
from backend.catalog_images import sample_image
from backend.search import build_catalog_search

ROOT = Path(__file__).resolve().parents[1]
app = Flask(__name__, template_folder=str(ROOT / "frontend/templates"), static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 3 * 1048576 + 100_000
app.secret_key = os.environ.get("SECRET_KEY")
if not app.secret_key:
    app.session_interface = PersistentSessionInterface()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")))
csrf = CSRFProtect(app)
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
    strategy="moving-window",
    headers_enabled=True
)
app.register_blueprint(auth.bp)
app.view_functions["auth.login"] = limiter.limit(
    "5 per minute",
    methods=["POST"],
    deduct_when=lambda response: response.status_code == 401,
    error_message="Too many failed login attempts. Please try again in 60 seconds."
)(app.view_functions["auth.login"])
app.register_blueprint(messaging.bp)
app.register_blueprint(messenger.bp)
app.register_blueprint(moderation.bp)
app.register_blueprint(admin.bp)
from backend.security import init_security
init_security(app)
app.register_blueprint(i18n.bp)
app.register_blueprint(loyalty.bp)
app.register_blueprint(profiles.bp)


@app.context_processor
def inject_rbac_context():
    user = auth.current_student()
    if not user:
        return {"is_admin": False}
    if not hasattr(g, "is_admin"):
        g.is_admin = rbac.is_admin(user["student_id"])
    return {"is_admin": g.is_admin}
@app.context_processor
def inject_catalog_images():
    return {"sample_image": sample_image}


CONDITIONS = ("New", "Like New", "Good", "Fair")
STATUSES = ("Available", "Sold", "Removed", "All")
SORT_OPTIONS = (
    ("default", "Recommended"),
    ("newest", "Newest first"),
    ("price_asc", "Price: Low to High"),
    ("price_desc", "Price: High to Low"),
)

_CACHE_TTL = 60.0
_CACHE: dict[str, tuple[float, object]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_get(key: str):
    if app.testing or os.environ.get("TEST_DATABASE_URL"):
        return None
    entry = _CACHE.get(key)
    if entry and (_time.monotonic() - entry[0]) < _CACHE_TTL:
        return entry[1]
    return None


def _cache_set(key: str, value, ttl: float | None = None):
    if app.testing or os.environ.get("TEST_DATABASE_URL"):
        return value
    ts = _time.monotonic() if ttl is None else _time.monotonic() - (_CACHE_TTL - ttl)
    with _CACHE_LOCK:
        _CACHE[key] = (ts, value)
    return value


def _cache_invalidate(*keys: str) -> None:
    with _CACHE_LOCK:
        if not keys:
            _CACHE.clear()
        else:
            for k in keys:
                _CACHE.pop(k, None)


@app.context_processor
def inject_cart():
    user = auth.current_student()
    if not user:
        return {
            "cart_count": cart.get_cart_count(None),
            "pending_offers_count": 0,
            "unread_notification_count": 0,
        }
    sid = user["student_id"]
    try:
        with connect() as conn:
            row = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM cart_items WHERE student_id = ?) AS cart_count,
                    (SELECT COUNT(*) FROM price_offers po
                     JOIN products p ON p.product_id = po.product_id
                     WHERE p.seller_id = ? AND po.status = 'Pending') AS pending_offers,
                    (SELECT COUNT(*) FROM notifications
                     WHERE student_id = ? AND read_at IS NULL) AS unread_notifications
                """,
                (sid, sid, sid),
            ).fetchone()
            return {
                "cart_count": int(row["cart_count"]) if row else 0,
                "pending_offers_count": int(row["pending_offers"]) if row else 0,
                "unread_notification_count": int(row["unread_notifications"]) if row else 0,
            }
    except Exception:
        return {"cart_count": 0, "pending_offers_count": 0, "unread_notification_count": 0}


def notification_page(values):
    return min(max(values.get("page", 1, type=int), 1), 2147483647)


@app.get("/notifications")
@auth.login_required
def notifications_view():
    page = notification_page(request.args)
    page_size = 30
    student_id = auth.current_student()["student_id"]
    with connect() as conn:
        entries = notifications.list_for_student(
            conn, student_id, limit=page_size + 1, offset=(page - 1) * page_size,
        )
    return render_template("notifications.html", title="Notifications",
                           notifications=entries[:page_size], page=page, has_next=len(entries) > page_size)


@app.post("/notifications/<int:notification_id>/read")
@auth.login_required
def notification_read(notification_id):
    if not 0 < notification_id <= 9223372036854775807:
        return not_found(None)
    with connect() as conn:
        notifications.mark_read(conn, auth.current_student()["student_id"], notification_id)
    return redirect(url_for("notifications_view", page=notification_page(request.form)), code=303)

PROMOTION_PLANS = {
    1: Decimal("200.00"),
    3: Decimal("500.00"),
    7: Decimal("900.00")
}


def wallet_hash():
    """Opaque guest wallet cookie; no account, signing key or client storage needed."""
    if not hasattr(g, "wallet_token"):
        token = request.cookies.get("demo_wallet", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            token = secrets.token_urlsafe(32)
            g.new_wallet = True
        g.wallet_token = token
    return hashlib.sha256(g.wallet_token.encode()).hexdigest()


@app.template_filter("money")
def money(value):
    return f"{value:,.2f}".replace(",", " ") + " ₸"


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.endpoint != "static_asset" and response.mimetype not in ("text/css", "image/jpeg"):
        response.headers["Cache-Control"] = "no-store"
    if getattr(g, "new_wallet", False):
        response.set_cookie("demo_wallet", g.wallet_token, max_age=30 * 24 * 60 * 60,
                            httponly=True, secure=request.is_secure or bool(os.environ.get("VERCEL")), samesite="Lax")
    return response


@app.get("/static/<path:filename>")
def static_asset(filename):
    # Local fallback. Vercel serves build-copied public/static files from its CDN.
    return send_from_directory(ROOT / "frontend/static", filename)


@app.get("/photo-credits")
def photo_credits():
    credits_path = ROOT / "frontend/static/images/products/credits.json"
    credits = json.loads(credits_path.read_text(encoding="utf-8")) if credits_path.exists() else {}
    return render_template("photo_credits.html", title="Photo credits", credits=credits)


@app.get("/api/health")
def health():
    with connect() as conn:
        conn.execute("SELECT 1 FROM students LIMIT 1")
        applied = {row[0] for row in conn.execute('SELECT version FROM schema_migrations')}
        pending = sorted(file.name for file in (ROOT / 'backend/migrations').glob('*.sql') if file.name not in applied)
        if pending:
            return {'status': 'unavailable', 'database': 'connected', 'schema': 'migration_required'}, 503
    return {"status": "ok", "database": "ok"}


@app.get("/")
def catalog():
    user = auth.current_student()
    mine = request.args.get("scope") == "mine"
    liked = request.args.get("scope") == "liked"
    booked = request.args.get("scope") == "booked"
    if (mine or liked or booked) and not user:
        return redirect(url_for("auth.login", next=url_for('catalog', scope=request.args.get('scope'), status='All')))
    raw_search = request.args.get("q", "")
    search = raw_search.replace("\x00", "").strip()
    status = request.args.get("status", "All" if liked else "Available")
    if status not in STATUSES:
        status = "Available"
    category = request.args.get("category", "")
    try:
        category_id = int(category)
        if not 0 < category_id <= 2147483647:
            raise ValueError
        category = str(category_id)
    except ValueError:
        category = ""
    filters = catalog_filters.parse(request.args)
    clauses, args = filters.sql()
    if mine:
        clauses.append("p.seller_id = ?")
        args.append(user["student_id"])
    if liked:
        clauses.append('EXISTS (SELECT 1 FROM liked_products WHERE product_id=p.product_id AND student_id=?)')
        args.append(user['student_id'])
    if booked:
        clauses.append('EXISTS (SELECT 1 FROM product_bookings WHERE product_id=p.product_id AND student_id=? AND expires_at>CURRENT_TIMESTAMP)')
        args.append(user['student_id'])
    if status != "All":
        clauses.append("p.status = ?")
        args.append(status)
    if category:
        clauses.append("p.category_id = ?")
        args.append(int(category))
    search_clauses, search_args, order_by_sql, order_args = build_catalog_search(
        raw_search,
        sort=filters.sort,
        fallback_order_by=filters.order_by,
    )
    clauses.extend(search_clauses)
    args.extend(search_args)
    order_clause = "ORDER BY " + order_by_sql
    where = " WHERE " + " AND ".join(clauses) if clauses else ""

    is_default_guest_view = (
        not user and not mine and not liked and not booked and not raw_search.strip()
        and status == "Available" and not category
        and not filters.query() and not filters.errors
    )
    if is_default_guest_view:
        cached_rows = _cache_get("catalog_default")
        categories = _cache_get("categories")
        people = _cache_get("people")
        counts = _cache_get("counts")
        hot_offers = _cache_get("hot_offers")
    else:
        cached_rows = None
        categories = _cache_get("categories")
        people = _cache_get("people")
        counts = _cache_get("counts")
        hot_offers = _cache_get("hot_offers")

    if any(x is None for x in (categories, people, counts, hot_offers)) or cached_rows is None:
        with connect() as conn:
            if categories is None:
                categories = _cache_set("categories", [dict(r) for r in conn.execute("SELECT category_id, category_name FROM categories WHERE is_active ORDER BY category_name").fetchall()])
            if people is None:
                people = _cache_set("people", [dict(r) for r in conn.execute("SELECT student_id, full_name FROM students ORDER BY full_name").fetchall()])
            if cached_rows is None:
                uid = user["student_id"] if user else None
                rows = [dict(r) for r in conn.execute(f"""SELECT p.product_id, p.product_name, p.description, p.price,
                    p.item_condition, p.status, c.category_name, s.full_name AS seller, s.student_id AS seller_id,
                    ph.photo_id,
                    (lp.product_id IS NOT NULL) AS liked,
                    pb.student_id AS booked_by,
                    pb.expires_at AS booking_expires,
                    prat.product_rating,
                    COALESCE(prat.product_rating_count, 0) AS product_rating_count,
                    myr.stars AS my_stars,
                    sr.rating AS rating,
                    COALESCE(sr.review_count, 0) AS review_count
                    FROM products p
                    JOIN categories c ON c.category_id=p.category_id
                    JOIN students s ON s.student_id=p.seller_id
                    LEFT JOIN LATERAL (
                        SELECT photo_id FROM product_photos
                        WHERE product_id=p.product_id ORDER BY position, photo_id LIMIT 1
                    ) ph ON TRUE
                    LEFT JOIN liked_products lp ON lp.product_id=p.product_id AND lp.student_id=?
                    LEFT JOIN LATERAL (
                        SELECT student_id, expires_at FROM product_bookings
                        WHERE product_id=p.product_id AND expires_at>CURRENT_TIMESTAMP LIMIT 1
                    ) pb ON TRUE
                    LEFT JOIN (
                        SELECT product_id, ROUND(AVG(stars),1) AS product_rating, COUNT(*) AS product_rating_count
                        FROM product_ratings GROUP BY product_id
                    ) prat ON prat.product_id=p.product_id
                    LEFT JOIN product_ratings myr ON myr.product_id=p.product_id AND myr.student_id=?
                    LEFT JOIN (
                        SELECT pr.seller_id,
                               ROUND(AVG(rv.stars), 1) AS rating,
                               COUNT(*) AS review_count
                        FROM seller_reviews rv
                        JOIN purchases pu ON pu.purchase_id=rv.purchase_id
                        JOIN products pr ON pr.product_id=pu.product_id
                        WHERE {profiles.completed_sql(product='pr')}
                        GROUP BY pr.seller_id
                    ) sr ON sr.seller_id=s.student_id""" + where + " " + order_clause, [uid, uid] + args + order_args).fetchall()]
                if is_default_guest_view:
                    _cache_set("catalog_default", rows, ttl=20.0)
            else:
                rows = cached_rows
            if counts is None:
                counts = _cache_set("counts", {row["status"]: row["n"] for row in conn.execute("SELECT status, COUNT(*) AS n FROM products GROUP BY status")})
            if hot_offers is None:
                hot_offers = _cache_set("hot_offers", [dict(r) for r in conn.execute(
                    """
                    SELECT DISTINCT
                        p.product_id,
                        p.product_name,
                        p.price,
                        c.category_name,
                        ph.photo_id
                    FROM products p
                    JOIN categories c ON c.category_id=p.category_id
                    JOIN listing_promotions lp ON lp.product_id = p.product_id
                    LEFT JOIN LATERAL (
                        SELECT photo_id FROM product_photos WHERE product_id=p.product_id ORDER BY position, photo_id LIMIT 1
                    ) ph ON TRUE
                    WHERE p.status = 'Available'
                      AND lp.starts_at <= CURRENT_TIMESTAMP
                      AND lp.expires_at > CURRENT_TIMESTAMP
                    ORDER BY p.product_id DESC
                    LIMIT 6
                    """
                ).fetchall()])
    else:
        rows = cached_rows

    scope = request.args.get('scope') if mine or liked or booked else None
    query = dict(q=search, status=status, scope=scope, category=category, **filters.query())
    default_status = 'All' if liked else 'Available'
    chips = []
    def add_chip(key, label, value, default=''):
        removed = dict(query); removed[key] = default
        chips.append(dict(label=label,value=value,translate_value=key in ('category','condition','status','sort'),url=url_for('catalog',**removed)+'#catalog'))
    if search: add_chip('q','Search',search)
    if category:
        selected_category = next((c['category_name'] for c in categories if str(c['category_id'])==category),category)
        add_chip('category','Category',selected_category)
    if filters.minimum is not None: add_chip('min_price','Minimum price',money(filters.minimum))
    if filters.maximum is not None: add_chip('max_price','Maximum price',money(filters.maximum))
    if filters.condition in CONDITIONS: add_chip('condition','Condition',filters.condition)
    if status != default_status: add_chip('status','Listing status','All listings' if status=='All' else status,default_status)
    if filters.sort in catalog_filters.ORDER_BY and filters.sort != 'price_asc':
        add_chip('sort','Sort by',dict(catalog_filters.SORT_OPTIONS)[filters.sort],'price_asc')
    reset_url = url_for('catalog',scope=scope)+'#catalog'
    filters_active = bool(chips or filters.errors)
    title = "My listings" if mine else "Liked items" if liked else "Bookings" if booked else "Marketplace catalog"
    return render_template("catalog.html", title=title, rows=rows, hot_offers=hot_offers,
                           categories=categories, people=people, counts=counts,
                           search=search, status=status, category=category,
                           filters=filters, filter_query=filters.query(), filter_chips=chips,
                           sort_options=catalog_filters.SORT_OPTIONS, filters_active=filters_active, reset_filters_url=reset_url,
                           conditions=CONDITIONS, statuses=STATUSES,
                           cart_product_ids=cart.get_cart_product_ids(user["student_id"] if user else None),
                           mine=mine, liked=liked, booked=booked, notice=request.args.get("notice", "")), 400 if filters.errors else 200


@app.get("/sales")
def sales():
    search = request.args.get("q", "").strip()
    method = request.args.get("method", "").strip()
    status_filter = request.args.get("status", "").strip()
    clauses, args = [], []
    if search and len(search) >= 2:
        for word in search.split():
            term = f"%{word}%"
            clauses.append(
                "(LOWER(p.product_name) LIKE LOWER(?)"
                " OR LOWER(buyer.full_name) LIKE LOWER(?)"
                " OR LOWER(seller.full_name) LIKE LOWER(?)"
                " OR LOWER(COALESCE(pu.payment_reference::text,'')) LIKE LOWER(?))"
            )
            args.extend([term, term, term, term])
    if method:
        clauses.append("pu.payment_method = ?")
        args.append(method)
    if status_filter:
        clauses.append("pu.payment_status = ?")
        args.append(status_filter)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect() as conn:
        total_count = conn.execute("SELECT COUNT(*) FROM purchases").fetchone()[0]
        rows = conn.execute("""SELECT pu.purchase_id, pu.purchase_date, pu.agreed_price,
            pu.payment_method, pu.payment_status, pu.payment_reference, pu.buyer_id, pu.product_id, pu.loyalty_state,
            (SELECT stars FROM seller_reviews WHERE purchase_id=pu.purchase_id) AS review_stars,
            buyer.full_name AS buyer, p.product_name, seller.full_name AS seller
            FROM purchases pu JOIN students buyer ON buyer.student_id = pu.buyer_id
            JOIN products p ON p.product_id = pu.product_id
            JOIN students seller ON seller.student_id = p.seller_id""" + where +
            " ORDER BY pu.purchase_date DESC, pu.purchase_id DESC", args).fetchall()
        payment_methods = [r[0] for r in conn.execute(
            "SELECT DISTINCT payment_method FROM purchases ORDER BY payment_method")]
        payment_statuses = [r[0] for r in conn.execute(
            "SELECT DISTINCT payment_status FROM purchases ORDER BY payment_status")]
    return render_template("sales.html", title="Purchase history", rows=rows,
                           search=search, method=method, status_filter=status_filter,
                           payment_methods=payment_methods, payment_statuses=payment_statuses,
                           total_count=total_count)


def checkout_page(product_id, *, error="", status=200, form=None):
    form = form or {}
    wallet_hash()
    with connect() as conn:
        product = conn.execute("""SELECT p.*, s.full_name AS seller, c.category_name
            FROM products p JOIN students s ON s.student_id=p.seller_id
            JOIN categories c ON c.category_id=p.category_id WHERE product_id=?""", (product_id,)).fetchone()
        if not product:
            return not_found(None)
        booking = conn.execute('SELECT student_id, expires_at FROM product_bookings WHERE product_id=? AND expires_at>CURRENT_TIMESTAMP', (product_id,)).fetchone()
        people = conn.execute("SELECT student_id, full_name FROM students WHERE student_id<>? ORDER BY full_name", (product["seller_id"],)).fetchall()
        user = auth.current_student()
        rewards_demo = loyalty.demo_enabled(conn)
        reward_eligible = bool(rewards_demo and user and user['student_id'] != product['seller_id'] and product['status'] == 'Available')
        if user:
            g.rewards_summary = loyalty.summary(conn, user['student_id'])
        reward_balance = g.rewards_summary['balance'] if user else 0
        amounts = reward_quote(product['price'], reward_balance, eligible=reward_eligible)
    booking_allowed = not booking or (user and user['student_id'] == booking['student_id'])
    if booking and booking_allowed:
        people = [person for person in people if person['student_id'] == booking['student_id']]
    return render_template("checkout.html", title="Checkout", product=product, people=people,
                           reference=form.get("payment_reference") or str(uuid4()),
                           booking_allowed=booking_allowed, booking=booking,
                           checkout_rewards=amounts, reward_eligible=reward_eligible, rewards_demo=rewards_demo,
                           buyer_id=form.get("buyer_id", str(user['student_id']) if user and (booking or rewards_demo) else ""), method=form.get("payment_method", "Demo Card"),
                           outcome=form.get("demo_result", "approved"), error=error), status


@app.get("/checkout/<int:product_id>")
def checkout(product_id):
    if not 0 < product_id <= 2147483647:
        return not_found(None)
    return checkout_page(product_id)


@app.post("/checkout/<int:product_id>")
def checkout_submit(product_id):
    if not 0 < product_id <= 2147483647:
        return not_found(None)
    try:
        with connect() as conn:
            reference = complete_purchase(conn, product_id=product_id, buyer_id=demo_buyer_id(request.form),
                authenticated_buyer_id=auth.current_student()['student_id'] if auth.current_student() else None,
                method=request.form.get("payment_method", ""),
                card_id=request.form.get("card_id"), wallet_hash=wallet_hash(),
                reward_points=request.form.get("reward_points", "0"),
                reference=request.form.get("payment_reference", ""), outcome=request.form.get("demo_result", "approved"))
    except (CheckoutError, LoyaltyError) as exc:
        return checkout_page(product_id, error=str(exc), status=exc.status, form=request.form)
    except psycopg2.IntegrityError:
        return checkout_page(product_id, error="The purchase could not be completed. Please refresh and try again.", status=409, form=request.form)
    _cache_invalidate("counts", "catalog_default")
    return redirect(url_for("receipt", reference=reference), code=303)


@app.get("/api/demo-card")
def demo_card():
    try:
        with connect() as conn:
            return {"card": get_card(conn, request.args.get("buyer_id"), wallet_hash())}
    except CheckoutError as exc:
        return {"error": str(exc)}, exc.status


@app.post("/api/demo-card")
def demo_card_add():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"error": "Send demo card details as JSON."}, 400
    try:
        with connect() as conn:
            card = add_card(conn, data, wallet_hash())
        return {"card": card}, 201
    except CheckoutError as exc:
        return {"error": str(exc)}, exc.status


@app.post("/api/demo-card/remove")
def demo_card_remove():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"error": "Select a demo buyer."}, 400
    try:
        buyer_id = demo_buyer_id(data)
        with connect() as conn:
            conn.execute("DELETE FROM demo_cards WHERE buyer_id=? AND wallet_hash=?", (buyer_id, wallet_hash()))
        return {"card": None}
    except CheckoutError as exc:
        return {"error": str(exc)}, exc.status


@app.get("/payments/<uuid:reference>")
def receipt(reference):
    with connect() as conn:
        purchase = conn.execute("""SELECT pu.*, p.product_name, buyer.full_name AS buyer,
            seller.full_name AS seller FROM purchases pu
            JOIN products p ON p.product_id=pu.product_id
            JOIN students buyer ON buyer.student_id=pu.buyer_id
            JOIN students seller ON seller.student_id=p.seller_id
            WHERE pu.payment_reference=?""", (str(reference),)).fetchone()
    if not purchase:
        return not_found(None)
    # Preserve legacy demo receipts, but never expose account-linked rewards to
    # guests or another student, even if they possess the receipt UUID.
    user = auth.current_student()
    if purchase['loyalty_mode'] != 'none' and (not user or user['student_id'] != purchase['buyer_id']):
        return not_found(None)
    reward_entries = []
    if purchase['loyalty_mode'] != 'none':
        with connect() as conn:
            reward_entries = conn.execute("SELECT transaction_type, points FROM loyalty_transactions WHERE purchase_id=? ORDER BY transaction_id",
                                          (purchase['purchase_id'],)).fetchall()
    return render_template("receipt.html", title="Demo receipt", purchase=purchase, reward_entries=reward_entries)


@app.get("/sell")
def sell():
    user = auth.current_student()
    categories = []
    if user:
        with connect() as conn:
            categories = conn.execute("SELECT category_id, category_name FROM categories WHERE is_active ORDER BY category_name").fetchall()
    return render_template("sell.html", title="List an item", categories=categories,
                           conditions=CONDITIONS, commission_rate=COMMISSION_RATE)


@app.get("/listing")
def listing_form_redirect():
    # Supports the existing login_required redirect after a guest listing POST.
    return redirect(url_for("sell"), code=303)


@app.post("/listing")
@auth.login_required
def listing():
    form = request.form
    try:
        name, description = form.get("product_name", "").strip(), form.get("description", "").strip()
        user = auth.current_student()
        seller_id = user["student_id"]
        category_id = int(form["category_id"])
        photos = prepare_photos(request.files.getlist("photos"))
        price = Decimal(form["price"]).quantize(Decimal("0.01"))
        condition = form.get("item_condition", "")
        if (not name or len(name) > 120 or not description or not price.is_finite()
                or not 0 < price <= Decimal("99999999.99") or condition not in CONDITIONS
                or not 0 < category_id <= 2147483647):
            raise ValueError
        with connect() as conn:
            product = conn.execute("""INSERT INTO products
                (seller_id, category_id, product_name, description, price, item_condition)
                VALUES (?, ?, ?, ?, ?, ?) RETURNING product_id""", (seller_id, category_id, name, description, price, condition)).fetchone()
            for position, photo in enumerate(photos):
                conn.execute("INSERT INTO product_photos (photo_id, product_id, image_data, position) VALUES (?, ?, ?, ?)",
                             (str(uuid4()), product["product_id"], psycopg2.Binary(photo), position))
    except (KeyError, ValueError, InvalidOperation, psycopg2.IntegrityError):
        return render_template("error.html", title="Invalid listing",
                               message="Check required fields, price and photos (up to 3 JPG/PNG/WebP files, 1 MB each)."), 400
    _cache_invalidate("counts", "catalog_default")
    return redirect(url_for("catalog", notice="Listing published"), code=303)


@app.get("/photos/<uuid:photo_id>")
def product_photo(photo_id):
    with connect() as conn:
        row = conn.execute("SELECT image_data FROM product_photos WHERE photo_id=?", (str(photo_id),)).fetchone()
    if not row:
        return not_found(None)
    response = Response(bytes(row[0]), mimetype="image/jpeg")
    response.headers["Cache-Control"] = "public, max-age=86400, immutable"
    return response


@app.get("/items/<int:product_id>")
def item_detail(product_id):
    if product_id > 2147483647:
        return not_found(None)
    with connect() as conn:
        product = conn.execute("""SELECT p.*, s.full_name AS seller, c.category_name FROM products p
            JOIN students s ON s.student_id=p.seller_id JOIN categories c ON c.category_id=p.category_id
            WHERE p.product_id=?""", (product_id,)).fetchone()
        if not product:
            return not_found(None)
        photos = conn.execute("SELECT photo_id FROM product_photos WHERE product_id=? ORDER BY position", (product_id,)).fetchall()
        reviews = conn.execute(f"""SELECT rv.stars, rv.comment, buyer.full_name AS buyer FROM seller_reviews rv
            JOIN purchases pu ON pu.purchase_id=rv.purchase_id JOIN products p ON p.product_id=pu.product_id
            JOIN students buyer ON buyer.student_id=pu.buyer_id WHERE p.seller_id=? AND {profiles.completed_sql()}
            ORDER BY rv.created_at DESC LIMIT 50""", (product["seller_id"],)).fetchall()
        rating = conn.execute(f"""SELECT ROUND(AVG(rv.stars),1), COUNT(*) FROM seller_reviews rv
            JOIN purchases pu ON pu.purchase_id=rv.purchase_id JOIN products p ON p.product_id=pu.product_id
            WHERE p.seller_id=? AND {profiles.completed_sql()}""", (product["seller_id"],)).fetchone()
        product_rating = conn.execute("SELECT ROUND(AVG(stars),1), COUNT(*) FROM product_ratings WHERE product_id=?", (product_id,)).fetchone()
        user = auth.current_student()
        my_rating = conn.execute("SELECT stars FROM product_ratings WHERE product_id=? AND student_id=?",
                                 (product_id, user["student_id"] if user else None)).fetchone()
        product = dict(product)
        product['liked'] = bool(conn.execute('SELECT 1 FROM liked_products WHERE product_id=? AND student_id=?', (product_id, user['student_id'] if user else None)).fetchone())
        booking = conn.execute('SELECT student_id, expires_at FROM product_bookings WHERE product_id=? AND expires_at>CURRENT_TIMESTAMP', (product_id,)).fetchone()
        product['booked_by'] = booking['student_id'] if booking else None
        product['booking_expires'] = booking['expires_at'] if booking else None
        my_offers = []
        if user:
            my_offers = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT offer_id, offered_price, status, message, created_at
                    FROM price_offers
                    WHERE product_id = ? AND buyer_id = ?
                    ORDER BY created_at DESC LIMIT 5
                    """,
                    (product_id, user["student_id"]),
                ).fetchall()
            ]
    return render_template("item.html", title=product["product_name"], product=product, photos=photos, reviews=reviews,
                           rating=rating, product_rating=product_rating, my_stars=my_rating[0] if my_rating else None,
                           my_offers=my_offers,
                           is_in_cart=product_id in cart.get_cart_product_ids(user["student_id"] if user else None),
                           notice=request.args.get("notice", ""))


@app.post("/items/<int:product_id>/rating")
@auth.login_required
def rate_product(product_id):
    if not 0 < product_id <= 2147483647:
        return not_found(None)
    try:
        stars = int(request.form.get("stars", ""))
        if not 1 <= stars <= 5:
            raise ValueError
    except ValueError:
        return render_template("error.html", title="Invalid rating", message="Choose between 1 and 5 stars."), 400
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM products WHERE product_id=?", (product_id,)).fetchone():
            return not_found(None)
        conn.execute("""INSERT INTO product_ratings (product_id, student_id, stars) VALUES (?, ?, ?)
            ON CONFLICT (product_id, student_id) DO UPDATE SET stars=EXCLUDED.stars, updated_at=CURRENT_TIMESTAMP""",
            (product_id, auth.current_student()["student_id"], stars))
    if request.form.get("return_view") == "catalog":
        return redirect(url_for('catalog',q=request.form.get('return_q',''),
            category=request.form.get('return_category',''),status=request.form.get('return_status','All'),
            scope=request.form.get('return_scope',''),notice='Your product rating was saved',
            **catalog_filters.return_values(request.form)) + f'#item-{product_id}',code=303)
    return redirect(url_for("item_detail", product_id=product_id, notice="Your product rating was saved"), code=303)


@app.post("/listing/<int:product_id>/<action>")
@auth.login_required
def listing_availability(product_id, action):
    if not 0 < product_id <= 2147483647 or action not in ("cancel", "restore"):
        return not_found(None)
    with connect() as conn:
        product = conn.execute("SELECT seller_id, status FROM products WHERE product_id=? FOR UPDATE", (product_id,)).fetchone()
        if not product:
            return not_found(None)
        if product["seller_id"] != auth.current_student()["student_id"]:
            return render_template("error.html", title="Access denied", message="Only the seller can change this listing."), 403
        if product["status"] == "Sold" or conn.execute("SELECT 1 FROM purchases WHERE product_id=?", (product_id,)).fetchone():
            return render_template("error.html", title="Sale already completed", message="This item has already been purchased. Its completed order cannot be cancelled from the listing."), 409
        status = "Removed" if action == "cancel" else "Available"
        conn.execute("UPDATE products SET status=? WHERE product_id=?", (status, product_id))
        if action == 'cancel':
            conn.execute('DELETE FROM product_bookings WHERE product_id=?', (product_id,))
    _cache_invalidate("counts", "catalog_default")
    notice = "Listing withdrawn. It can no longer be purchased." if action == "cancel" else "Your item is available for sale again."
    return redirect(url_for("catalog", scope="mine", status="All", notice=notice), code=303)


@app.post("/reviews/<int:purchase_id>")
@auth.login_required
def review_purchase(purchase_id):
    if purchase_id > 2147483647:
        return not_found(None)
    try:
        stars = int(request.form.get("stars", ""))
        comment = request.form.get("comment", "").strip()
        if not 1 <= stars <= 5 or len(comment) > 500:
            raise ValueError
        with connect() as conn:
            purchase = conn.execute(f"""SELECT pu.buyer_id, p.seller_id, {profiles.completed_sql()} AS eligible
                FROM purchases pu JOIN products p ON p.product_id=pu.product_id
                WHERE pu.purchase_id=? FOR UPDATE OF pu""", (purchase_id,)).fetchone()
            if not purchase or purchase["buyer_id"] != auth.current_student()["student_id"]:
                return render_template("error.html", title="Review unavailable", message="Only the buyer can review this purchase."), 403
            if purchase['buyer_id'] == purchase['seller_id'] or not purchase['eligible']:
                return render_template('error.html', title='Review unavailable',
                    message='Only completed purchases from another seller can be reviewed.'), 409
            conn.execute("""INSERT INTO seller_reviews (purchase_id, stars, comment) VALUES (?, ?, ?)
                ON CONFLICT (purchase_id) DO UPDATE SET stars=EXCLUDED.stars, comment=EXCLUDED.comment""", (purchase_id, stars, comment))
    except ValueError:
        return render_template("error.html", title="Invalid review", message="Choose 1–5 stars and keep your review under 500 characters."), 400
    return redirect(url_for('profiles.dashboard', section='purchases', notice='Review saved')
                    if request.form.get('return_view') == 'profile' else url_for("sales", notice="Review saved"), code=303)


@app.get("/cart")
def cart_view():
    user = auth.current_student()
    student_id = user["student_id"] if user else None
    items, total_price = cart.get_cart_details(student_id)
    available_total = total_price
    applied_coupon = session.get("cart_coupon", "")
    coupon_discount = Decimal("0.00")
    coupon_error = ""
    card = None
    buyers = []
    active_buyer_id = student_id
    with connect() as conn:
        if not student_id:
            buyers = [dict(r) for r in conn.execute("SELECT student_id, full_name FROM students ORDER BY full_name").fetchall()]
            if buyers:
                try:
                    req_buyer = int(request.args.get("buyer_id") or session.get("guest_buyer_id") or 0)
                except ValueError:
                    req_buyer = 0
                if any(b["student_id"] == req_buyer for b in buyers):
                    active_buyer_id = req_buyer
                else:
                    active_buyer_id = buyers[0]["student_id"]
                session["guest_buyer_id"] = active_buyer_id
        if active_buyer_id:
            card = get_card(conn, active_buyer_id, wallet_hash())
        if applied_coupon and available_total > 0:
            try:
                coupon_row = coupons.validate_coupon(conn, applied_coupon, available_total)
                coupon_discount = coupons.calculate_discount(coupon_row, available_total)
            except coupons.CouponError as exc:
                coupon_error = str(exc)
                session.pop("cart_coupon", None)
                applied_coupon = ""
    final_total = max(Decimal("0.00"), available_total - coupon_discount)
    return render_template(
        "cart.html",
        title="Cart",
        items=items,
        total_price=available_total,
        applied_coupon=applied_coupon,
        coupon_discount=coupon_discount,
        coupon_error=coupon_error,
        final_total=final_total,
        available_coupons=("STUDENT10", "CAMPUS500", "WELCOME15"),
        card=card,
        buyers=buyers,
        active_buyer_id=active_buyer_id,
        pickup_locations=orders.PICKUP_LOCATIONS,
        checkout_reference=str(uuid4()),
        notice=request.args.get("notice", ""),
        error=request.args.get("error", ""),
    )


@app.post("/cart/coupon")
def cart_coupon():
    action = request.form.get("action", "apply")
    if action == "remove":
        session.pop("cart_coupon", None)
        return redirect(url_for("cart_view", notice="Promo code removed"), code=303)
    code = coupons.normalize_code(request.form.get("coupon_code") or request.form.get("code", ""))
    user = auth.current_student()
    _, subtotal = cart.get_cart_details(user["student_id"] if user else None)
    try:
        with connect() as conn:
            coupons.validate_coupon(conn, code, subtotal)
    except coupons.CouponError as exc:
        session.pop("cart_coupon", None)
        return redirect(url_for("cart_view", error=str(exc)), code=303)
    session["cart_coupon"] = code
    return redirect(url_for("cart_view", notice=f"Promo code {code} applied!"), code=303)


@app.post("/cart/checkout")
def cart_checkout():
    user = auth.current_student()
    try:
        buyer_id = user["student_id"] if user else demo_buyer_id(request.form)
    except CheckoutError as exc:
        return redirect(url_for("cart_view", error=str(exc)), code=303)

    guest_ids = None
    if not user:
        guest_ids = list(session.get("guest_cart", []))
        if not guest_ids:
            return redirect(url_for("cart_view", error="Your cart is empty."), code=303)
        session["guest_buyer_id"] = buyer_id

    pickup_location = request.form.get("pickup_location", "").strip()
    card_id = request.form.get("card_id", "").strip()
    outcome = request.form.get("outcome") or request.form.get("demo_result", "approved")
    reference = (request.form.get("reference") or request.form.get("payment_reference", "")).strip()
    coupon_code = coupons.normalize_code(request.form.get("coupon_code", "") or session.get("cart_coupon", ""))

    try:
        with connect() as conn:
            order_id = orders.checkout_cart(
                conn,
                buyer_id=buyer_id,
                pickup_location=pickup_location,
                card_id=card_id,
                wallet_hash=wallet_hash(),
                coupon_code=coupon_code,
                reference=reference,
                outcome=outcome,
                product_ids=guest_ids,
            )
    except CheckoutError as exc:
        return redirect(url_for("cart_view", error=str(exc)), code=303)

    if not user:
        session["guest_cart"] = []
        guest_orders = list(session.get("guest_orders", []))
        if order_id not in guest_orders:
            guest_orders.append(order_id)
        session["guest_orders"] = guest_orders
        session.modified = True

    session.pop("cart_coupon", None)
    _cache_invalidate("counts", "catalog_default")
    return redirect(url_for("orders_view", notice=f"Order #{order_id} placed successfully!"), code=303)


@app.get("/orders")
def orders_view():
    user = auth.current_student()
    guest_order_ids = list(session.get("guest_orders", []))
    with connect() as conn:
        if user:
            my_orders = orders.get_buyer_orders(conn, user["student_id"])
            seller_items = orders.get_seller_order_items(conn, user["student_id"])
        else:
            my_orders = orders.get_buyer_orders(conn, order_ids=guest_order_ids) if guest_order_ids else []
            seller_items = []
    return render_template(
        "orders.html",
        title="Orders",
        my_orders=my_orders,
        seller_items=seller_items,
        item_statuses=orders.ITEM_STATUSES,
        notice=request.args.get("notice", ""),
        error=request.args.get("error", ""),
    )


@app.get("/orders/<int:order_id>")
def order_detail(order_id):
    if not 0 < order_id <= 2147483647:
        return not_found(None)
    user = auth.current_student()
    if not user and order_id not in session.get("guest_orders", []):
        return not_found(None)
    with connect() as conn:
        matching = orders.get_buyer_orders(
            conn, user["student_id"] if user else None, order_ids=[order_id],
        )
    if not matching:
        return not_found(None)
    return render_template("order_detail.html", title="Order details", order=matching[0])


@app.post("/orders/<int:order_id>/cancel")
def order_cancel(order_id):
    user = auth.current_student()
    guest_orders = list(session.get("guest_orders", []))
    buyer_id = user["student_id"] if user else session.get("guest_buyer_id")
    if not user and order_id not in guest_orders:
        return render_template("error.html", title="Access denied", message="You cannot cancel this order."), 403
    try:
        with connect() as conn:
            if not buyer_id:
                row = conn.execute("SELECT buyer_id FROM orders WHERE order_id = ?", (order_id,)).fetchone()
                buyer_id = row["buyer_id"] if row else None
            if not buyer_id:
                raise CheckoutError("Order not found.", 404)
            orders.cancel_order(conn, order_id=order_id, buyer_id=int(buyer_id))
    except CheckoutError as exc:
        return redirect(url_for("orders_view", error=str(exc)), code=303)
    _cache_invalidate("counts", "catalog_default")
    return redirect(url_for("orders_view", notice=f"Order #{order_id} cancelled and items restored to catalog."), code=303)


@app.post("/orders/items/<int:order_item_id>/status")
@auth.login_required
def order_item_status(order_item_id):
    new_status = request.form.get("item_status", "").strip()
    try:
        with connect() as conn:
            orders.update_order_item_status(
                conn,
                order_item_id=order_item_id,
                seller_id=auth.current_student()["student_id"],
                new_status=new_status,
            )
    except CheckoutError as exc:
        return redirect(url_for("orders_view", error=str(exc)), code=303)
    return redirect(url_for("orders_view", notice=f"Item status updated to {new_status}"), code=303)


@app.post("/items/<int:product_id>/offer")
@auth.login_required
def make_product_offer(product_id):
    try:
        with connect() as conn:
            offers.make_offer(
                conn,
                product_id=product_id,
                buyer_id=auth.current_student()["student_id"],
                raw_price=request.form.get("offered_price", ""),
                message=request.form.get("message", ""),
            )
    except offers.OfferError as exc:
        return render_template("error.html", title="Offer error", message=str(exc)), exc.status
    return redirect(url_for("item_detail", product_id=product_id, notice="Price offer sent to seller!"), code=303)


@app.get("/offers")
@auth.login_required
def offers_view():
    user = auth.current_student()
    with connect() as conn:
        incoming, outgoing = offers.get_student_offers(conn, user["student_id"])
    return render_template(
        "offers.html",
        title="Price Offers",
        incoming=incoming,
        outgoing=outgoing,
        notice=request.args.get("notice", ""),
        error=request.args.get("error", ""),
    )


@app.post("/offers/<int:offer_id>/respond")
@auth.login_required
def respond_offer(offer_id):
    decision = request.form.get("decision", "").strip()
    try:
        with connect() as conn:
            offers.respond_to_offer(
                conn,
                offer_id=offer_id,
                seller_id=auth.current_student()["student_id"],
                decision=decision,
            )
    except offers.OfferError as exc:
        return redirect(url_for("offers_view", error=str(exc)), code=303)
    return redirect(url_for("offers_view", notice=f"Offer {decision.lower()}."), code=303)


@app.get("/requests")
def requests_view():
    user = auth.current_student()
    search = request.args.get("q", "").strip()
    category_id = request.args.get("category", "").strip()
    status = request.args.get("status", "Open")
    if status not in ("Open", "Fulfilled", "Closed", "All"):
        status = "Open"
    with connect() as conn:
        categories = _cache_get("categories")
        if categories is None:
            categories = _cache_set("categories", [dict(r) for r in conn.execute("SELECT category_id, category_name FROM categories WHERE is_active ORDER BY category_name").fetchall()])
        items = requests_board.list_requests(conn, search=search, category_id=category_id, status=status)
        my_listings = []
        if user:
            my_listings = [
                dict(r)
                for r in conn.execute(
                    "SELECT product_id, product_name, price FROM products WHERE seller_id = ? AND status = 'Available' ORDER BY listed_at DESC",
                    (user["student_id"],),
                ).fetchall()
            ]
    return render_template(
        "requests.html",
        title="Looking For Board",
        items=items,
        categories=categories,
        my_listings=my_listings,
        search=search,
        category_id=category_id,
        status=status,
        notice=request.args.get("notice", ""),
        error=request.args.get("error", ""),
    )


@app.post("/requests")
@auth.login_required
def create_student_request():
    try:
        with connect() as conn:
            requests_board.create_request(
                conn,
                student_id=auth.current_student()["student_id"],
                category_id=request.form.get("category_id", ""),
                title=request.form.get("title", ""),
                description=request.form.get("description", ""),
                raw_budget=request.form.get("max_budget", ""),
            )
    except requests_board.RequestBoardError as exc:
        return redirect(url_for("requests_view", error=str(exc)), code=303)
    return redirect(url_for("requests_view", notice="Your request was posted!"), code=303)


@app.post("/requests/<int:request_id>/respond")
@auth.login_required
def respond_student_request(request_id):
    try:
        with connect() as conn:
            requests_board.add_response(
                conn,
                request_id=request_id,
                responder_id=auth.current_student()["student_id"],
                message=request.form.get("message", ""),
                product_id=request.form.get("product_id") or None,
            )
    except requests_board.RequestBoardError as exc:
        return redirect(url_for("requests_view", error=str(exc)), code=303)
    return redirect(url_for("requests_view", notice="Response posted!"), code=303)


@app.post("/requests/<int:request_id>/status")
@auth.login_required
def update_student_request_status(request_id):
    new_status = request.form.get("status", "").strip()
    try:
        with connect() as conn:
            requests_board.update_request_status(
                conn,
                request_id=request_id,
                student_id=auth.current_student()["student_id"],
                new_status=new_status,
            )
    except requests_board.RequestBoardError as exc:
        return redirect(url_for("requests_view", error=str(exc)), code=303)
    return redirect(url_for("requests_view", notice=f"Request marked as {new_status}."), code=303)


@app.post("/cart/toggle/<int:product_id>")
def cart_toggle(product_id):
    user = auth.current_student()
    student_id = user["student_id"] if user else None
    if product_id in cart.get_cart_product_ids(student_id):
        cart.remove_from_cart(product_id, student_id)
    else:
        cart.add_to_cart(product_id, student_id)
    return redirect(request.referrer or url_for("catalog"))


@app.get('/liked')
@auth.login_required
def liked_view():
    return redirect(url_for('catalog', scope='liked', status='All'))


@app.get('/bookings')
@auth.login_required
def bookings_view():
    return redirect(url_for('catalog', scope='booked'))


@app.post('/items/<int:product_id>/like')
@auth.login_required
def like_product(product_id):
    if not 0 < product_id <= 2147483647:
        return not_found(None)
    desired = request.form.get('liked')
    if desired not in ('0','1'):
        return render_template('error.html', title='Invalid request', message='Choose whether to save the item.'), 400
    with connect() as conn:
        if not conn.execute('SELECT 1 FROM products WHERE product_id=?', (product_id,)).fetchone():
            return not_found(None)
        user_id = auth.current_student()['student_id']
        if desired == '1':
            conn.execute('INSERT INTO liked_products (student_id, product_id) VALUES (?, ?) ON CONFLICT DO NOTHING', (user_id, product_id))
        else:
            conn.execute('DELETE FROM liked_products WHERE student_id=? AND product_id=?', (user_id, product_id))
    if request.form.get('return_view') == 'catalog':
        return redirect(url_for('catalog', q=request.form.get('return_q', ''),
                                category=request.form.get('return_category', ''),
                                status=request.form.get('return_status', 'Available'),
                                scope=request.form.get('return_scope', ''), **catalog_filters.return_values(request.form)) + f'#item-{product_id}', code=303)
    if request.form.get('return_view') == 'liked':
        return redirect(url_for('liked_view'), code=303)
    return redirect(url_for('item_detail', product_id=product_id, notice='Saved to Liked' if desired == '1' else 'Removed from Liked'), code=303)


@app.post('/items/<int:product_id>/booking/<action>')
@auth.login_required
def booking_action(product_id, action):
    if action not in ('reserve', 'cancel'):
        return not_found(None)
    try:
        with connect() as conn:
            operation = bookings.reserve if action == 'reserve' else bookings.cancel
            operation(conn, product_id, auth.current_student()['student_id'])
    except CheckoutError as exc:
        return render_template('error.html', title='Booking unavailable', message=str(exc)), exc.status
    notice = 'Reserved for you for 24 hours. No payment has been taken.' if action == 'reserve' else 'Booking cancelled. The item is available again.'
    return redirect(url_for('item_detail', product_id=product_id, notice=notice), code=303)


@app.post("/cart/remove/<int:product_id>")
def cart_remove(product_id):
    user = auth.current_student()
    cart.remove_from_cart(product_id, user["student_id"] if user else None)
    return redirect(url_for("cart_view", notice="Item removed from cart"))


@app.errorhandler(413)
def too_large(error):
    return render_template("error.html", title="Upload too large", message="Upload up to 3 photos, no larger than 1 MB each."), 413

@app.errorhandler(429)
def rate_limit_exceeded(error):
    return render_template(
        "login.html",
        title="Log in",
        error="Too many failed login attempts. Please try again in 60 seconds.",
        notice=""
    ), 429


@app.get("/listings/<int:product_id>/promote")
@auth.login_required
def promote_listing(product_id):
    user = auth.current_student()

    with connect() as conn:
        product = conn.execute(
            """
            SELECT product_id, product_name, price
            FROM products
            WHERE product_id = ?
              AND seller_id = ?
              AND status = 'Available'
            """,
            (product_id, user["student_id"])
        ).fetchone()

    if product is None:
        return render_template(
            "error.html",
            title="Not found",
            message="This listing cannot be promoted."
        ), 404

    return render_template(
        "promote_listing.html",
        title="Promote Listing",
        product=product,
        plans=PROMOTION_PLANS
    )


@app.post("/listings/<int:product_id>/promote")
@auth.login_required
def confirm_promotion(product_id):
    user = auth.current_student()

    try:
        days = int(request.form["duration_days"])
    except (KeyError, ValueError):
        return render_template("error.html", title="Promotion unavailable", message="Invalid promotion plan"), 400

    if days not in PROMOTION_PLANS:
        return render_template("error.html", title="Promotion unavailable", message="Invalid promotion plan"), 400

    with connect() as conn:
        product = conn.execute(
            """
            SELECT product_id
            FROM products
            WHERE product_id = ?
              AND seller_id = ?
              AND status = 'Available'
            FOR UPDATE
            """,
            (product_id, user["student_id"])
        ).fetchone()

        if product is None:
            return render_template("error.html", title="Promotion unavailable", message="Listing not available"), 404

        active = conn.execute(
            """
            SELECT 1
            FROM listing_promotions
            WHERE product_id = ?
              AND expires_at > CURRENT_TIMESTAMP
            LIMIT 1
            """,
            (product_id,)
        ).fetchone()

        if active:
            return render_template("error.html", title="Promotion unavailable", message="This listing is already promoted"), 409

        conn.execute(
            """
            INSERT INTO listing_promotions (
                product_id,
                student_id,
                duration_days,
                demo_price,
                expires_at
            )
            VALUES (
                ?, ?, ?, ?,
                CURRENT_TIMESTAMP + (? * INTERVAL '1 day')
            )
            """,
            (
                product_id,
                user["student_id"],
                days,
                PROMOTION_PLANS[days],
                days
            )
        )

    return redirect(
        url_for("my_listings", notice="Promotion activated"),
        code=303
    )


@app.get("/my-listings")
@auth.login_required
def my_listings():
    user = auth.current_student()

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT p.product_id, p.seller_id, p.listed_at, p.product_name,
                   p.description, p.price,
                   p.item_condition, p.status,
                   c.category_name,
                   (SELECT student_id FROM product_bookings b WHERE b.product_id=p.product_id AND b.expires_at>CURRENT_TIMESTAMP) AS booked_by,
                   (SELECT photo_id FROM product_photos ph WHERE ph.product_id=p.product_id ORDER BY position LIMIT 1) AS photo_id
            FROM products p
            JOIN categories c
                ON c.category_id = p.category_id
            WHERE p.seller_id = ?
            ORDER BY p.product_id DESC
            """,
            (user["student_id"],)
        ).fetchall()

    return render_template(
        "my_listings.html",
        title="My listings",
        rows=rows,
        notice=request.args.get("notice", "")
    )

@app.get("/listings/<int:product_id>/edit")
@auth.login_required
def edit_listing(product_id):
    user = auth.current_student()

    with connect() as conn:
        product = conn.execute(
            """
            SELECT *
            FROM products
            WHERE product_id = ?
              AND seller_id = ?
              AND status = 'Available'
              AND NOT EXISTS (SELECT 1 FROM purchases pu WHERE pu.product_id=products.product_id)
            """,
            (product_id, user["student_id"])
        ).fetchone()

        categories = conn.execute(
            """
            SELECT category_id, category_name
            FROM categories
            WHERE is_active = TRUE
            ORDER BY category_name
            """
        ).fetchall()

    if product is None:
        return render_template(
            "error.html",
            title="Listing not found",
            message="You cannot edit this listing."
        ), 404

    return render_template(
        "edit_listing.html",
        title="Edit Listing",
        product=product,
        categories=categories,
        conditions=CONDITIONS
    )


@app.post("/listings/<int:product_id>/edit")
@auth.login_required
def update_listing(product_id):
    user = auth.current_student()
    form = request.form

    try:
        name = form.get("product_name", "").strip()
        description = form.get("description", "").strip()
        category_id = int(form["category_id"])
        price = Decimal(form["price"])

        if not price.is_finite():
            raise ValueError

        price = price.quantize(Decimal("0.01"))
        condition = form.get("item_condition", "")

        if (
            not name
            or len(name) > 120
            or not description
            or not 0 < price <= Decimal("99999999.99")
            or condition not in CONDITIONS
            or not 0 < category_id <= 2147483647
        ):
            raise ValueError

        with connect() as conn:
            result = conn.execute(
                """
                UPDATE products
                SET product_name = ?,
                    description = ?,
                    category_id = ?,
                    price = ?,
                    item_condition = ?
                WHERE product_id = ?
                  AND seller_id = ?
                  AND status = 'Available'
                  AND NOT EXISTS (SELECT 1 FROM purchases pu WHERE pu.product_id=products.product_id)
                """,
                (
                    name, description, category_id,
                    price, condition, product_id,
                    user["student_id"]
                )
            )

            if result.rowcount == 0:
                return render_template(
                    "error.html",
                    title="Not found",
                    message="You cannot edit this listing."
                ), 404

    except (
        KeyError, ValueError, InvalidOperation,
        psycopg2.IntegrityError
    ):
        return render_template(
            "error.html",
            title="Invalid listing",
            message="Please check your item information."
        ), 400

    _cache_invalidate("counts", "catalog_default")
    return redirect(
        url_for("my_listings", notice="Listing updated"),
        code=303
    )


@app.post("/listings/<int:product_id>/delete")
@auth.login_required
def delete_listing(product_id):
    user = auth.current_student()

    with connect() as conn:
        result = conn.execute(
            """
            UPDATE products
            SET status = 'Removed'
            WHERE product_id = ?
              AND seller_id = ?
              AND status = 'Available'
              AND NOT EXISTS (SELECT 1 FROM purchases pu WHERE pu.product_id=products.product_id)
            """,
            (product_id, user["student_id"])
        )

        if result.rowcount == 1:
            conn.execute('DELETE FROM product_bookings WHERE product_id=?', (product_id,))
        if result.rowcount == 0:
            return render_template(
                "error.html",
                title="Listing not found",
                message="You cannot remove this listing."
            ), 404

    _cache_invalidate("counts", "catalog_default")
    return redirect(
        url_for("my_listings", notice="Listing removed"),
        code=303
    )


@app.post("/purchase")
def purchase():
    """Old forms must go through the card-required checkout too."""
    try:
        product_id = int(request.form.get("product_id", ""))
        if not 0 < product_id <= 2147483647:
            raise ValueError
    except ValueError:
        return render_template("error.html", title="Invalid item", message="Choose an item from the catalog."), 400
    return redirect(url_for("checkout", product_id=product_id), code=303)


@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", title="Page not found", message="Return to the catalog to keep browsing."), 404


@app.errorhandler(RuntimeError)
@app.errorhandler(psycopg2.Error)
def database_unavailable(error):
    # Do not expose connection strings, SQL, hostnames, or credentials in responses/logs.
    cause = error.__cause__ or error
    app.logger.error("Database request failed (%s, SQLSTATE=%s)", type(cause).__name__, getattr(cause, 'pgcode', None))
    if request.path == "/api/health":
        return {"status": "unavailable", "database": "unavailable"}, 503
    if request.path.startswith("/api/"):
        return {"error": "The database is unavailable. Please try again later."}, 503
    return render_template("error.html", title="Database unavailable",
                           message="The database is unavailable. Please try again later."), 503


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--init-db", action="store_true", help="Create tables and load demo records, then exit")
    parser.add_argument("--migrate-db", action="store_true", help="Upgrade the database schema without seeding records")
    args = parser.parse_args()
    if args.migrate_db:
        migrate_database()
        print("Database schema upgraded. Existing marketplace records preserved.")
        return
    if args.init_db:
        initialize_database()
        print("Database ready: PostgreSQL. Tables and demo records initialized.")
        return
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()

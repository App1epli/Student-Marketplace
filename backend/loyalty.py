"""Reward service. Callers own transactions; mutations lock purchase then account.

No HTTP endpoint can verify payments or grant points. A future real payment
adapter must authenticate provider evidence and persist verification atomically
before invoking award_cashback. Demo enrollment is restricted to local databases.
"""
import os
from datetime import timezone

from flask import Blueprint, g, redirect, render_template, request, url_for

from backend import auth, database
from backend.loyalty_rules import POLICY, LoyaltyError, points, quote

bp = Blueprint("loyalty", __name__, url_prefix="/rewards")
TRANSACTION_LABELS = {"EARN": "Cashback earned", "REDEEM": "Points redeemed",
                      "REDEEM_REFUND": "Points restored", "CASHBACK_REVERSAL": "Cashback reversed"}
STATE_LABELS = {"pending": "Pending", "completed": "Completed", "failed": "Failed",
                "cancelled": "Cancelled", "refunded": "Refunded"}


def demo_enabled(conn):
    if os.environ.get("LOYALTY_DEMO_MODE") != "1":
        return False
    # Check both connection configuration AND the actual server: a local tunnel
    # to a remote database must not bypass this guard. No credentials are logged.
    host = conn.raw.info.host
    identity = conn.execute("SELECT inet_server_addr()::text AS address, current_database() AS name").fetchone()
    local_host = host in ("localhost", "127.0.0.1", "::1") or host.startswith("/")
    if (os.environ.get("VERCEL") or not local_host
            or identity["address"] not in (None, "127.0.0.1/32", "127.0.0.1", "::1/128", "::1")
            or not identity["name"].startswith("loyalty_")):
        raise LoyaltyError("Demo rewards require an isolated local loyalty database.", 503)
    return True


def summary(conn, student_id):
    row = conn.execute("SELECT * FROM loyalty_accounts WHERE student_id=?", (student_id,)).fetchone()
    result = dict(row) if row else {}
    for name in ("balance", "total_earned", "total_redeemed", "total_refunded", "total_reversed"):
        result.setdefault(name, 0)
    result["available"] = max(0, result["balance"])
    result["debt"] = max(0, -result["balance"])
    return result


def _purchase(conn, purchase_id, buyer_id=None):
    purchase = conn.execute("SELECT * FROM purchases WHERE purchase_id=? FOR UPDATE", (purchase_id,)).fetchone()
    if not purchase or (buyer_id is not None and purchase["buyer_id"] != buyer_id):
        raise LoyaltyError("Reward purchase not found.", 404)
    return purchase


def _eligible_mode(conn, purchase):
    if purchase["loyalty_mode"] == "demo":
        return demo_enabled(conn)
    return purchase["loyalty_mode"] == "verified" and purchase["payment_method"] != "Demo Card"


def _record(conn, purchase, kind, amount):
    # Purchase lock serializes replays, refunds and completion. Return the
    # original entry on a replay; database uniqueness is the final backstop.
    existing = conn.execute("SELECT points FROM loyalty_transactions WHERE purchase_id=? AND transaction_type=?",
                            (purchase["purchase_id"], kind)).fetchone()
    if existing:
        return existing["points"]
    account = conn.execute("SELECT account_id FROM loyalty_accounts WHERE student_id=? FOR UPDATE",
                           (purchase["buyer_id"],)).fetchone()
    reason = "purchase_completed" if kind == "EARN" else "checkout_redemption" if kind == "REDEEM" else "purchase_refunded"
    conn.execute("""INSERT INTO loyalty_transactions
        (account_id, purchase_id, transaction_type, points, reason_code, idempotency_key, mode)
        VALUES (?, ?, ?, ?, ?, ?, ?)""", (account["account_id"], purchase["purchase_id"], kind, amount,
            reason, f"purchase:{purchase['purchase_id']}:{kind}", purchase["loyalty_mode"]))
    return amount


def reserve_redemption(conn, purchase_id, buyer_id, requested, *, policy=POLICY):
    """Internal checkout integration for a persisted, pending eligible purchase."""
    requested = points(requested)
    purchase = _purchase(conn, purchase_id, buyer_id)
    if not _eligible_mode(conn, purchase):
        raise LoyaltyError("Rewards are unavailable for this purchase.", 409)
    existing = conn.execute("SELECT points FROM loyalty_transactions WHERE purchase_id=? AND transaction_type='REDEEM'",
                            (purchase_id,)).fetchone()
    if existing:
        if -existing["points"] != requested:
            raise LoyaltyError("This checkout already has a different reward redemption.", 409)
        return -existing["points"]
    if purchase["loyalty_state"] != "pending":
        raise LoyaltyError("This reward purchase is no longer pending.", 409)
    conn.execute("SELECT account_id FROM loyalty_accounts WHERE student_id=? FOR UPDATE", (buyer_id,))
    balance = summary(conn, buyer_id)["balance"]
    amounts = quote(purchase["agreed_price"], balance, requested, policy=policy)
    conn.execute("""UPDATE purchases SET reward_points_redeemed=?, reward_cashback=?, reward_redemption_limit=?,
        reward_money_paid=?, reward_platform_subsidy=? WHERE purchase_id=?""",
        (requested, amounts["cashback"], amounts["limit"], amounts["payable"], amounts["discount"], purchase_id))
    purchase = _purchase(conn, purchase_id, buyer_id)
    if requested:
        _record(conn, purchase, "REDEEM", -requested)
    return requested


def award_cashback(conn, purchase_id):
    """Read completion evidence from storage, never from a request payload."""
    purchase = _purchase(conn, purchase_id)
    if not _eligible_mode(conn, purchase) or purchase["loyalty_state"] != "completed":
        return 0
    if purchase["loyalty_mode"] == "demo" and purchase["payment_status"] != "Demo paid":
        return 0
    if purchase["loyalty_mode"] == "verified" and (not purchase["reward_verified_at"]
            or not (purchase["reward_verification_reference"] or "").strip()):
        return 0
    product = conn.execute("SELECT seller_id FROM products WHERE product_id=?", (purchase["product_id"],)).fetchone()
    if product["seller_id"] == purchase["buyer_id"]:
        return 0
    if purchase["reward_cashback"]:
        return _record(conn, purchase, "EARN", purchase["reward_cashback"])
    return 0


def enroll_demo_purchase(conn, purchase_id, buyer_id, requested):
    if not demo_enabled(conn):
        raise LoyaltyError("Rewards are unavailable for this purchase.", 409)
    purchase = _purchase(conn, purchase_id, buyer_id)
    if purchase["payment_status"] != "Demo paid" or purchase["loyalty_mode"] != "none":
        raise LoyaltyError("Rewards are unavailable for this purchase.", 409)
    conn.execute("UPDATE purchases SET loyalty_mode='demo' WHERE purchase_id=?", (purchase_id,))
    reserve_redemption(conn, purchase_id, buyer_id, requested)
    conn.execute("UPDATE purchases SET loyalty_state='completed' WHERE purchase_id=?", (purchase_id,))
    return award_cashback(conn, purchase_id)


def reverse_rewards(conn, purchase_id, buyer_id, *, state="refunded", demo_only=True):
    """Refund ledger entries atomically. Real refunds need a future trusted adapter.

    A spent cashback reversal may create debt. Available points are then zero;
    subsequent earnings/restorations repay debt before more spending is possible.
    """
    purchase = _purchase(conn, purchase_id, buyer_id)
    if (not _eligible_mode(conn, purchase) or (demo_only and purchase["loyalty_mode"] != "demo")
            or state not in ("refunded", "cancelled", "failed")):
        raise LoyaltyError("Rewards are unavailable for this purchase.", 409)
    # A terminal outcome cannot be reopened, but duplicate refund events are safe.
    if purchase["loyalty_state"] not in ("pending", "completed", state):
        raise LoyaltyError("This reward purchase has already been closed.", 409)
    conn.execute("UPDATE purchases SET loyalty_state=? WHERE purchase_id=?", (state, purchase_id))
    purchase = _purchase(conn, purchase_id, buyer_id)
    for original, reversal in (("REDEEM", "REDEEM_REFUND"), ("EARN", "CASHBACK_REVERSAL")):
        entry = conn.execute("SELECT points FROM loyalty_transactions WHERE purchase_id=? AND transaction_type=?",
                             (purchase_id, original)).fetchone()
        if entry:
            _record(conn, purchase, reversal, -entry["points"])


def history(conn, student_id, page=1):
    return conn.execute("""SELECT t.*, p.loyalty_state, p.payment_reference, pr.product_name
        FROM loyalty_transactions t JOIN loyalty_accounts a ON a.account_id=t.account_id
        JOIN purchases p ON p.purchase_id=t.purchase_id JOIN products pr ON pr.product_id=p.product_id
        WHERE a.student_id=? ORDER BY t.transaction_id DESC LIMIT 21 OFFSET ?""",
        (student_id, (page - 1) * 20)).fetchall()


@bp.app_context_processor
def navigation_context():
    # Use the identity already resolved by the shared auth context. Error and
    # authentication pages must not initiate a second identity/database lookup.
    user = getattr(g, "student", None)
    if user and not hasattr(g, "rewards_summary"):
        try:
            with database.connect() as conn:
                g.rewards_summary = summary(conn, user["student_id"])
        except (database.psycopg2.Error, RuntimeError):
            # An unavailable balance must not prevent the shared error page
            # from rendering, or be represented as an authoritative zero.
            g.rewards_summary = None
    return {"reward_summary": getattr(g, "rewards_summary", None), "reward_policy": POLICY,
            "estimate_cashback": POLICY.cashback,
            "reward_datetime": lambda value: value.astimezone(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
            "reward_transaction_labels": TRANSACTION_LABELS, "reward_state_labels": STATE_LABELS}


@bp.get("")
@auth.login_required
def dashboard():
    try:
        page = int(request.args.get("page", "1"))
        if not 1 <= page <= 10000:
            raise ValueError
    except ValueError:
        raise LoyaltyError("Invalid reward history page.") from None
    user_id = auth.current_student()["student_id"]
    with database.connect() as conn:
        demo = demo_enabled(conn)
        account = summary(conn, user_id)
        g.rewards_summary = account
        entries = history(conn, user_id, page)
        orders = conn.execute("""SELECT pu.purchase_id, pu.payment_reference, pr.product_name FROM purchases pu
            JOIN products pr ON pr.product_id=pu.product_id WHERE pu.buyer_id=?
            AND pu.loyalty_mode='demo' AND pu.loyalty_state='completed' ORDER BY pu.purchase_id DESC LIMIT 20""",
            (user_id,)).fetchall() if demo else []
    return render_template("rewards.html", title="Rewards", account=account, entries=entries[:20],
                           has_next=len(entries) > 20, page=page, demo=demo, reward_orders=orders,
                           notice=request.args.get("notice", ""))


@bp.post("/quote/<int:product_id>")
@auth.login_required
def purchase_quote(product_id):
    if not 0 < product_id <= 2147483647:
        raise LoyaltyError("Reward purchase not found.", 404)
    user_id = auth.current_student()["student_id"]
    with database.connect() as conn:
        product = conn.execute("SELECT * FROM products WHERE product_id=?", (product_id,)).fetchone()
        if not product:
            raise LoyaltyError("Reward purchase not found.", 404)
        eligible = demo_enabled(conn) and product["seller_id"] != user_id and product["status"] == "Available"
        amounts = quote(product["price"], summary(conn, user_id)["balance"], request.form.get("points", "0"), eligible=eligible)
    result = {key: str(value) if key in ("original", "discount", "payable") else value for key, value in amounts.items()}
    result.update({key + "_display": f"{amounts[key]:,.2f}".replace(",", " ") + " ₸"
                   for key in ("discount", "payable")})
    return result


@bp.post("/purchases/<int:purchase_id>/refund")
@auth.login_required
def demo_refund(purchase_id):
    if not 0 < purchase_id <= 2147483647:
        raise LoyaltyError("Reward purchase not found.", 404)
    with database.connect() as conn:
        reverse_rewards(conn, purchase_id, auth.current_student()["student_id"])
    return redirect(url_for("loyalty.dashboard", notice="Demo refund completed. Reward points have been adjusted."), code=303)


@bp.app_errorhandler(LoyaltyError)
def loyalty_error(error):
    from backend.i18n import translate
    if request.endpoint == "loyalty.purchase_quote":
        return {"error": translate(str(error))}, error.status
    return render_template("error.html", title="Rewards unavailable", message=str(error)), error.status

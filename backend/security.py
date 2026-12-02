
from collections import Counter, deque
from datetime import datetime, timezone
from threading import Lock

from flask import Blueprint, request, render_template
from backend.rbac import admin_required

bp = Blueprint("security", __name__, url_prefix="/admin")

stats = Counter()
events = deque(maxlen=100)
security_lock = Lock()


def track_security(response):
    if request.endpoint != "auth.login" or request.method != "POST":
        return response

    status = response.status_code

    if status == 401:
        category = "failed"
        event = "Failed login"

    elif status == 429:
        category = "blocked"
        event = "Login blocked by rate limiter"

    elif status in (302, 303):
        category = "success"
        event = "Successful login"

    elif status >= 500:
        category = "errors"
        event = "Server error"

    else:
        category = "other"
        event = "Other login response"

    with security_lock:
        stats["total"] += 1
        stats[category] += 1

        events.appendleft({
            "time": datetime.now(timezone.utc).strftime("%H:%M:%S UTC"),
            "event": event,
            "category": category,
            "status": status
        })

    return response


@bp.get("/security")
@admin_required
def dashboard():
    with security_lock:
        current_stats = dict(stats)
        recent_events = list(events)

    return render_template(
        "security_dashboard.html",
        title="Security Dashboard",
        stats=current_stats,
        events=recent_events
    )


def init_security(app):
    app.register_blueprint(bp)
    app.after_request(track_security)

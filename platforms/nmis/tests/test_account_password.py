"""The signed-in user changes their own password (owner request, 2026-12-30)."""

from app_fixtures import csrf_of, password_for, post, query
from werkzeug.security import check_password_hash

NEW = "a-new-long-passphrase-2026"  # noqa: S105 - synthetic test value
WRONG = "wrong"  # noqa: S105 - synthetic test value
SHORT = "short"  # noqa: S105 - synthetic test value


def _hash(nmis_app, user_id):
    return query(nmis_app, "SELECT password_hash FROM users WHERE user_id = ?", (user_id,))[0][0]


def test_form_needs_login(client_for):
    response = client_for(None).get("/account/password")
    assert response.status_code == 302 and "/login" in response.location


def test_change_needs_the_current_password(nmis_app, client_for):
    client = client_for("pm")
    before = _hash(nmis_app, "pm")
    response = post(client, "/account/password", current_password=WRONG,
                    new_password=NEW, confirm_password=NEW)
    assert response.status_code == 302
    assert _hash(nmis_app, "pm") == before


def test_short_or_mismatched_passwords_are_refused(nmis_app, client_for):
    client = client_for("pm")
    current = password_for(nmis_app, "pm")
    before = _hash(nmis_app, "pm")
    post(client, "/account/password", current_password=current,
         new_password=SHORT, confirm_password=SHORT)
    post(client, "/account/password", current_password=current,
         new_password=NEW, confirm_password=NEW + "x")
    assert _hash(nmis_app, "pm") == before


def test_change_works_and_ends_other_sessions(nmis_app, client_for):
    first = client_for("pm")
    second = client_for("pm")
    response = post(first, "/account/password", current_password=password_for(nmis_app, "pm"),
                    new_password=NEW, confirm_password=NEW)
    assert response.status_code == 302 and response.location.endswith("/")
    assert check_password_hash(_hash(nmis_app, "pm"), NEW)
    assert first.get("/").status_code == 200
    assert second.get("/").status_code == 302  # its session was ended

    fresh = nmis_app.app.test_client()
    ok = fresh.post("/login", data={"csrf_token": csrf_of(fresh), "user_id": "pm", "password": NEW},
                    headers={"Origin": "http://noor.localhost:5310"})
    assert ok.status_code == 302 and ok.location.endswith("/")


def test_viewer_cannot_change_a_password(nmis_app, client_for):
    client = client_for("view")
    before = _hash(nmis_app, "view")
    response = post(client, "/account/password", current_password=password_for(nmis_app, "view"),
                    new_password=NEW, confirm_password=NEW)
    assert response.status_code == 403
    assert _hash(nmis_app, "view") == before

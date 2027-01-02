"""Owner setup inside the platform (constitution 3.1.0, clause 5)."""

from app_fixtures import password_for, post, query

NEW = "approver-long-passphrase-2026"  # noqa: S105 - synthetic test value
WRONG = "wrong"  # noqa: S105 - synthetic test value
SHORT = "short"  # noqa: S105 - synthetic test value


def _grants(nmis_app, user_id):
    return query(nmis_app, "SELECT COUNT(*) FROM creation_grants WHERE user_id = ?", (user_id,))[0][0]


def test_only_the_proposal_manager_opens_setup(client_for):
    assert client_for("pm").get("/owner/setup").status_code == 200
    assert client_for("view").get("/owner/setup").status_code == 403
    response = client_for(None).get("/owner/setup")
    assert response.status_code == 302 and "/login" in response.location


def test_creation_grant_needs_the_owner_password(nmis_app, client_for):
    client = client_for("pm")
    before = _grants(nmis_app, "pm")
    post(client, "/owner/creation", owner_password=WRONG)
    assert _grants(nmis_app, "pm") == before
    post(client, "/owner/creation", owner_password=password_for(nmis_app, "pm"))
    post(client, "/owner/creation", owner_password=password_for(nmis_app, "pm"))
    assert _grants(nmis_app, "pm") == 1


def test_review_approver_is_enabled_with_its_own_password(nmis_app, client_for):
    client = client_for("pm")
    owner = password_for(nmis_app, "pm")
    post(client, "/owner/review-approver", operator_label="م. سارة", new_password=SHORT,
         confirm_password=SHORT, owner_password=owner)
    assert query(nmis_app, "SELECT enabled FROM users WHERE user_id = 'ra'", ())[0][0] == 0
    post(client, "/owner/review-approver", operator_label="م. سارة", new_password=NEW,
         confirm_password=NEW, owner_password=owner)
    enabled, label = query(nmis_app, "SELECT enabled, operator_label FROM users WHERE user_id = 'ra'", ())[0]
    assert enabled == 1 and label == "م. سارة"

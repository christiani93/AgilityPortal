"""Newsletter Double-Opt-in (koordiniert mit AdminPortal/Brevo):
Opt-in an Profil/Anmeldung setzt consent (nicht vorangekreuzt), DOI-Link
bestätigt, Opt-out widerruft. Spalten gehören der geteilten DB (AdminPortal)."""
from app.extensions import db
from app import models as M
from app.services.newsletter import make_doi_token


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _user(email="nl@test.ch"):
    u = M.User(email=email, role="handler", first_name="Nina", last_name="Letter")
    db.session.add(u)
    db.session.commit()
    return u.id


def test_profile_optin_sets_consent_doi_pending(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        uid = _user()
        client = app.test_client()
        _login(client, uid)
        resp = client.post("/club/profile", data={
            "first_name": "Nina", "last_name": "Letter", "phone": "",
            "newsletter": "y",
        })
        assert resp.status_code == 302
        p = db.session.get(M.User, uid).person
        assert p.newsletter_consent is True
        assert p.newsletter_consent_at is not None
        assert p.newsletter_doi_confirmed is False  # erst nach Klick im DOI-Mail


def test_checkbox_not_prechecked_by_default(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        uid = _user("fresh@test.ch")
        client = app.test_client()
        _login(client, uid)
        html = client.get("/club/profile").get_data(as_text=True)
        # Das Newsletter-Checkbox-Input darf NICHT vorangekreuzt sein.
        import re
        m = re.search(r'<input[^>]*name="newsletter"[^>]*>', html)
        assert m is not None
        assert "checked" not in m.group(0)


def test_doi_confirm_valid_token(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        p = M.Person(first_name="Nina", last_name="Letter", email="nl@test.ch",
                     newsletter_consent=True, newsletter_doi_confirmed=False)
        db.session.add(p)
        db.session.commit()
        token = make_doi_token(p.id)
        pid = p.id

        resp = app.test_client().get(f"/newsletter/confirm/{token}")
        assert resp.status_code == 200
        assert db.session.get(M.Person, pid).newsletter_doi_confirmed is True


def test_doi_confirm_invalid_token(app):
    with app.app_context():
        resp = app.test_client().get("/newsletter/confirm/not-a-valid-token")
        assert resp.status_code == 400


def test_doi_confirm_rejected_when_consent_revoked(app):
    with app.app_context():
        p = M.Person(first_name="Nina", last_name="Letter", email="nl@test.ch",
                     newsletter_consent=False, newsletter_doi_confirmed=False)
        db.session.add(p)
        db.session.commit()
        token = make_doi_token(p.id)
        pid = p.id
        resp = app.test_client().get(f"/newsletter/confirm/{token}")
        assert resp.status_code == 409
        assert db.session.get(M.Person, pid).newsletter_doi_confirmed is False


def test_profile_optout_clears_consent(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        uid = _user("out@test.ch")
        client = app.test_client()
        _login(client, uid)
        # erst abonnieren (consent=1), dann abmelden (Häkchen weg)
        client.post("/club/profile", data={
            "first_name": "Nina", "last_name": "Letter", "newsletter": "y"})
        p = db.session.get(M.User, uid).person
        assert p.newsletter_consent is True
        client.post("/club/profile", data={
            "first_name": "Nina", "last_name": "Letter"})  # kein newsletter → Opt-out
        p = db.session.get(M.User, uid).person
        assert p.newsletter_consent is False

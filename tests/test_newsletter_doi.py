"""Newsletter: themenbezogene Abos (pro Veranstalter/Ort) + Double-Opt-in.

Seit dem Umbau ist das Abo feingranular (NewsletterSubscription); die E-Mail-
Bestätigung (DOI) bleibt personenweit. consent wird vom Service gepflegt =
"hat mindestens ein Abo". Neue Abos entstehen bei der Event-Anmeldung, die
Verwaltung/Abmeldung im Profil."""
from app.extensions import db
from app import models as M
from app.services.newsletter import (make_doi_token, subscribe, unsubscribe,
                                      active_subscriptions, is_subscribed)


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _account(email="nl@test.ch"):
    """User + eigene Person (wie beim echten Konto)."""
    person = M.Person(first_name="Nina", last_name="Letter", email=email)
    u = M.User(email=email, role="handler", first_name="Nina", last_name="Letter")
    db.session.add_all([person, u])
    db.session.flush()
    u.person_id = person.id
    person.account_user_id = u.id
    db.session.commit()
    return u, person


# ── Service: Abo / Abmelden / consent ────────────────────────────────────────

def test_subscribe_sets_consent_and_doi_pending(app):
    with app.app_context():
        u, person = _account()
        need_doi = subscribe(person, "organiser", 5)
        db.session.commit()
        assert need_doi is True  # E-Mail noch nicht bestätigt → DOI-Mail nötig
        assert person.newsletter_consent is True
        assert person.newsletter_consent_at is not None
        assert person.newsletter_doi_confirmed is False
        assert is_subscribed(person, "organiser", 5) is True
        assert len(active_subscriptions(person)) == 1


def test_subscribe_idempotent_and_confirmed_needs_no_new_doi(app):
    with app.app_context():
        u, person = _account("multi@test.ch")
        subscribe(person, "organiser", 5)
        person.newsletter_doi_confirmed = True  # E-Mail bereits bestätigt
        db.session.commit()
        # gleiches Thema erneut → kein Duplikat
        subscribe(person, "organiser", 5)
        db.session.commit()
        assert len(active_subscriptions(person)) == 1
        # zweites Thema → kein neues DOI (gleiche E-Mail)
        need_doi = subscribe(person, "location", "Bern")
        db.session.commit()
        assert need_doi is False
        assert len(active_subscriptions(person)) == 2


def test_unsubscribe_last_clears_consent(app):
    with app.app_context():
        u, person = _account("out@test.ch")
        subscribe(person, "organiser", 5)
        person.newsletter_doi_confirmed = True
        db.session.commit()
        unsubscribe(person, "organiser", 5)
        db.session.commit()
        assert active_subscriptions(person) == []
        assert person.newsletter_consent is False
        assert person.newsletter_doi_confirmed is False


# ── DOI-Bestätigungs-Route ───────────────────────────────────────────────────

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


# ── Anmeldung erzeugt Veranstalter-Abo ───────────────────────────────────────

def test_registration_creates_organiser_subscription(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        u, person = _account("reg@test.ch")
        club = M.Club(vereinsnummer="C9", name="Club Newsletter")
        db.session.add(club)
        db.session.flush()
        org = M.Organiser(club_id=club.id, name="Swiss Dog Arena", slug="sda")
        db.session.add(org)
        db.session.flush()
        ev = M.Event(name="NL-Turnier", status="open", is_test=True,
                     organiser_id=org.id, location="Bern")
        db.session.add(ev)
        db.session.flush()
        db.session.add(M.EventRun(event_id=ev.id, run_type="agility",
                                  category="L", class_level=1))
        dog = M.Dog(name="Rex", license_no="777001", license_kind=M.LicenseKind.CH,
                    category="L", class_level=1)
        db.session.add(dog)
        db.session.flush()
        db.session.add(M.DogOwner(dog_id=dog.id, person_id=person.id,
                                  role=M.DogOwnerRole.OWNER))
        db.session.commit()
        eid, did, uid, pid, oid = ev.id, dog.id, u.id, person.id, org.id

        client = app.test_client()
        _login(client, uid)
        resp = client.post(f"/club/events/{eid}/view", data={
            "dog_id": str(did), "class_level": "1", "wko_accepted": "y",
            "nl_organiser": "1",  # Veranstalter-Newsletter abonnieren
        })
        assert resp.status_code == 302
        person = db.session.get(M.Person, pid)
        assert is_subscribed(person, "organiser", oid) is True
        assert person.newsletter_consent is True
        # Ort war NICHT angekreuzt → kein Ort-Abo
        assert is_subscribed(person, "location", "Bern") is False


def test_profile_unsubscribe_removes_subscription(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        u, person = _account("prof@test.ch")
        subscribe(person, "organiser", 5)
        person.newsletter_doi_confirmed = True
        db.session.commit()
        uid, pid = u.id, person.id

        client = app.test_client()
        _login(client, uid)
        # Profil speichern OHNE das nl_sub_<id>-Häkchen → Abmeldung
        resp = client.post("/club/profile", data={
            "first_name": "Nina", "last_name": "Letter"})
        assert resp.status_code == 302
        person = db.session.get(M.Person, pid)
        assert active_subscriptions(person) == []
        assert person.newsletter_consent is False

"""Eröffnungs-Flow: ein Turnier, das aus einer freigeschalteten AdminPortal-
Reservation eröffnet wird, trägt die Reservation-ID durch den Form-POST und
verknüpft sich danach zurück (link_existing_reservation).

Ohne konfigurierte WEBSITE_API_URL (Testumgebung) schlägt die AdminPortal-
Meldung sauber fehl: das Turnier wird trotzdem erstellt (nur ohne Link), kein
500. Siehe Memory project_adminportal_software_integration_gate.
"""
from app.extensions import db
from app import models as M


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_new_event_form_carries_reservation_hidden_field(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        admin = M.User(email="super@test.ch", role="superadmin")
        db.session.add(admin)
        db.session.commit()
        client = app.test_client()
        _login(client, admin.id)

        resp = client.get("/club/events/new?ais=12345&reservation=77")
        assert resp.status_code == 200
        # Reservation-ID wird als Hidden-Feld in das Formular gelegt.
        assert b'name="reservation" value="77"' in resp.data


def test_new_event_with_reservation_is_created_even_if_link_push_fails(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        # Kein WEBSITE_API_URL/-TOKEN → link_existing_reservation liefert sauber False.
        app.config["WEBSITE_API_URL"] = ""
        admin = M.User(email="super2@test.ch", role="superadmin")
        db.session.add(admin)
        db.session.commit()
        client = app.test_client()
        _login(client, admin.id)

        resp = client.post(
            "/club/events/new",
            data={
                "name": "TEST aus Reservation",
                "starts_at": "2027-03-15",
                "club_id": "0",
                "special_ruleset": "",
                "reservation": "77",
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        event = db.session.execute(
            db.select(M.Event).filter_by(name="TEST aus Reservation")
        ).scalar_one_or_none()
        assert event is not None
        # Push fehlgeschlagen → kein Reservation-Link persistiert (Turnier bleibt).
        assert event.reservation_id is None

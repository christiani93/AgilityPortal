"""Freischaltungs-Liste: AdminPortal-Reservationen, die zum Eröffnen eines
Portal-Turniers freigeschaltet sind.

Scope: superadmin-only (Self-Service aktuell superadmin-only). Der Reader liest
cross-schema aus dem shared MySQL (Tabelle `reservation`); in der Test-SQLite
ohne AdminPortal-Schema muss er resilient leer liefern (kein 500).
Siehe Memory project_adminportal_software_integration_gate.
"""
from app.extensions import db
from app import models as M


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_ready_list_superadmin_renders_resilient_without_reservation_table(app):
    with app.app_context():
        admin = M.User(email="super@test.ch", role="superadmin")
        db.session.add(admin)
        db.session.commit()
        client = app.test_client()
        _login(client, admin.id)

        resp = client.get("/club/reservations/ready")
        # Kein Crash, obwohl die SQLite-Test-DB keine `reservation`-Tabelle hat.
        assert resp.status_code == 200
        assert "keine Reservationen".encode() in resp.data


def test_ready_list_forbidden_for_non_superadmin(app):
    with app.app_context():
        club = M.Club(vereinsnummer="V1", name="Club")
        db.session.add(club)
        db.session.flush()
        user = M.User(email="member@test.ch", role="handler", club_id=club.id)
        db.session.add(user)
        db.session.commit()
        client = app.test_client()
        _login(client, user.id)

        resp = client.get("/club/reservations/ready")
        assert resp.status_code == 403

"""Test für den Zeitplan-Öffentlich-Schalter (club.schedule_set_visibility).

Deckt die zuvor fehlende Mechanik ab: ohne gesetztes ``schedule_public``-Flag
blieb der öffentliche Zeitplan dauerhaft auf 403 und der Link auf der
Event-Übersicht ausgeblendet — es gab gar keinen Weg, das Flag zu setzen.
"""
from app.extensions import db
from app import models as M


def _seed_published_event():
    club = M.Club(vereinsnummer="VS1", name="Club")
    admin = M.User(email="sched-admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(
        name="Zeitplan-Test-Turnier",
        organiser_club_id=club.id,
        is_published=True,
        status="open",
    )
    db.session.add(event)
    db.session.commit()
    return event.id, admin.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_toggle_makes_schedule_public_and_back(app):
    with app.app_context():
        event_id, admin_id = _seed_published_event()
        client = app.test_client()
        _login(client, admin_id)

        # Default: privat → öffentliche Zeitplan-Seite 403, kein Link auf Übersicht.
        assert db.session.get(M.Event, event_id).schedule_public is False
        assert client.get(f"/events/{event_id}/schedule").status_code == 403
        overview = client.get(f"/events/{event_id}").get_data(as_text=True)
        assert f"/events/{event_id}/schedule" not in overview

        # Öffentlich schalten.
        resp = client.post(
            f"/club/events/{event_id}/schedule/visibility",
            data={"schedule_public": "1"},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert db.session.get(M.Event, event_id).schedule_public is True

        # Jetzt rendert die öffentliche Seite (200) und der Link erscheint.
        assert client.get(f"/events/{event_id}/schedule").status_code == 200
        overview = client.get(f"/events/{event_id}").get_data(as_text=True)
        assert f"/events/{event_id}/schedule" in overview

        # Wieder privat schalten (kein Hidden-Feld = aus).
        client.post(
            f"/club/events/{event_id}/schedule/visibility",
            data={},
            follow_redirects=False,
        )
        assert db.session.get(M.Event, event_id).schedule_public is False
        assert client.get(f"/events/{event_id}/schedule").status_code == 403

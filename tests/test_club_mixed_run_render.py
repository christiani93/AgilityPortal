"""Smoke-Test: ein gemischter Lauf (EventRun category/class_level NULL,
"Open Best of Day") darf keine der Lauf-Listen crashen.

Die vier Lauf-Sortierungen (detail/info/view/schedule) sortieren u.a. nach
class_level — vor dem nullable-Umbau crashten sie an NoneType<int. Dieser Test
nagelt fest, dass alle vier Routen mit einem Mixed-Run durchrendern und kein
"None" als Kategorie/Klasse durchrutscht.
"""
from app.extensions import db
from app import models as M


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _seed_event_with_mixed_and_regular_run():
    club = M.Club(vereinsnummer="V1", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(name="Mixed-Render-Test", organiser_club_id=club.id, status="open")
    db.session.add(event)
    db.session.flush()
    # Ein normaler + voll gemischter + "Best of Day pro Kategorie" (Kategorie
    # gesetzt, Klasse NULL, mit Zusatztext) — alle drei dürfen kein "None"
    # durchrutschen lassen.
    db.session.add_all([
        M.EventRun(event_id=event.id, run_type="agility", category="L", class_level=3),
        M.EventRun(event_id=event.id, run_type="open", category=None, class_level=None),
        M.EventRun(event_id=event.id, run_type="open", category="M", class_level=None,
                   label_suffix="Best of Day"),
    ])
    db.session.commit()
    return event.id, admin.id


def test_mixed_run_renders_on_all_run_lists(app):
    with app.app_context():
        event_id, admin_id = _seed_event_with_mixed_and_regular_run()
        client = app.test_client()
        _login(client, admin_id)

        # "" = detail (737), /info (1817), /view (2093), /schedule (3505)
        for path in ("", "/info", "/view", "/schedule"):
            resp = client.get(f"/club/events/{event_id}{path}")
            assert resp.status_code == 200, f"Route {path!r} crasht mit Mixed-Run"
            # "None" darf nicht als Kategorie/Klasse durchrutschen.
            assert b"Kl. None" not in resp.data
            assert b"Klasse None" not in resp.data
            assert b"None" not in resp.data

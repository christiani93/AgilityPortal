"""Gemischte Läufe (Open/Spiel, Kategorie und/oder Klasse NULL) im Zeitplan:
erscheinen in der Planungsliste, lassen sich als Block einfügen, werden
dedupliziert und zählen Teilnehmer über die offene(n) Achse(n)."""
from types import SimpleNamespace

from app.extensions import db
from app import models as M
from app.blueprints.club.routes import _effective_participant_count


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _seed():
    club = M.Club(vereinsnummer="V1", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(name="Sched-Mixed", organiser_club_id=club.id, status="open")
    db.session.add(event)
    db.session.flush()
    db.session.add_all([
        # Open Best of Day pro Kategorie: Kategorie gesetzt, Klasse NULL
        M.EventRun(event_id=event.id, run_type="open", category="L",
                   class_level=None, label_suffix="Januarloch"),
        # Voll gemischt
        M.EventRun(event_id=event.id, run_type="open", category=None,
                   class_level=None),
    ])
    db.session.commit()
    return event.id, admin.id


def test_mixed_runs_show_in_schedule_planning_list(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.get(f"/club/events/{event_id}/schedule")
        assert resp.status_code == 200
        assert b"Januarloch" in resp.data            # Zusatztext sichtbar
        assert b"Kl. None" not in resp.data
        assert b"Klasse None" not in resp.data
        assert b"value=\"None\"" not in resp.data     # keine "None"-Hidden-Inputs


def test_insert_per_category_open_block_and_dedup(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)

        payload = {
            "block_type": "run", "run_type": "open", "category": "L",
            "class_level": "", "ring": "Ring 1",
            "title": "Open – Large – alle Klassen (Januarloch)",
        }
        resp = client.post(f"/club/events/{event_id}/schedule/add",
                           data=payload, follow_redirects=True)
        assert resp.status_code == 200
        blocks = db.session.execute(
            db.select(M.ScheduleBlock).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(blocks) == 1
        assert blocks[0].category_code == "Large"
        assert blocks[0].class_level is None
        assert blocks[0].discipline == "open"
        assert "Januarloch" in blocks[0].title

        # Zweiter identischer Insert → Duplikat übersprungen (NULL-Klasse-Dedup).
        client.post(f"/club/events/{event_id}/schedule/add",
                    data=payload, follow_redirects=True)
        blocks2 = db.session.execute(
            db.select(M.ScheduleBlock).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(blocks2) == 1


def test_insert_fully_mixed_block(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/events/{event_id}/schedule/add", data={
            "block_type": "run", "run_type": "open", "category": "",
            "class_level": "", "ring": "Ring 1", "title": "Open – Gemischt",
        }, follow_redirects=True)
        assert resp.status_code == 200
        block = db.session.execute(
            db.select(M.ScheduleBlock).filter_by(event_id=event_id)
        ).scalars().first()
        assert block.category_code is None
        assert block.class_level is None


def test_effective_participant_count_sums_over_null_axes():
    counts = {("Large", 1): 3, ("Large", 2): 2, ("Small", 1): 4}
    # voll gemischt → alles
    full = SimpleNamespace(participant_count_override=None,
                           category_code=None, class_level=None)
    assert _effective_participant_count(full, counts) == 9
    # pro Kategorie (Large), alle Klassen → 3+2
    per_cat = SimpleNamespace(participant_count_override=None,
                              category_code="Large", class_level=None)
    assert _effective_participant_count(per_cat, counts) == 5
    # nur Klasse 1, alle Kategorien → 3+4
    per_cls = SimpleNamespace(participant_count_override=None,
                              category_code=None, class_level=1)
    assert _effective_participant_count(per_cls, counts) == 7
    # klassisch (beides gesetzt)
    exact = SimpleNamespace(participant_count_override=None,
                            category_code="Large", class_level=2)
    assert _effective_participant_count(exact, counts) == 2

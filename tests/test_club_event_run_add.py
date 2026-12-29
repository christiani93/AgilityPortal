"""Tests für club.event_run_add: Lauf-Hinzufügen mit Mehrfachauswahl der Klasse(n).

Ein Formular-Submit mit mehreren angekreuzten Klassen legt pro Klasse einen
eigenen EventRun an (kein eigenes "Kombi"-Datenmodell, s. Memory
project_portal_mixed_class_open_runs / Gespräch 2026-12-10).
"""
from app.extensions import db
from app import models as M


def _seed_event():
    club = M.Club(vereinsnummer="V1", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(name="Run-Add-Test", organiser_club_id=club.id, status="open")
    db.session.add(event)
    db.session.commit()
    return event.id, admin.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_run_add_single_class_creates_one_run(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "agility", "category": "L", "class_level": ["2"]},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 1
        assert runs[0].class_level == 2


def test_run_add_multiple_classes_creates_one_run_each(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "jumping", "category": "M", "class_level": ["1", "2"]},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert {r.class_level for r in runs} == {1, 2}
        assert all(r.run_type == "jumping" and r.category == "M" for r in runs)


def test_run_add_skips_already_existing_class(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        db.session.add(M.EventRun(event_id=event_id, run_type="agility", category="S", class_level=1))
        db.session.commit()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "agility", "category": "S", "class_level": ["1", "3"]},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert {r.class_level for r in runs} == {1, 3}
        assert len(runs) == 2


def test_run_add_no_class_selected_is_rejected(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "agility", "category": "L", "class_level": []},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 0


def test_run_add_fully_mixed_run_via_class_mixed(app):
    """Vollständig gemischt ("Open Best of Day"): leere Kategorie + Klassen
    gemischt → EIN Lauf mit category=NULL / class_level=NULL."""
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "open", "category": "", "class_mixed": "y"},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 1
        assert runs[0].run_type == "open"
        assert runs[0].category is None
        assert runs[0].class_level is None


def test_run_add_best_of_day_per_category(app):
    """Open Best of Day pro Kategorie: echte Kategorie + Klassen gemischt →
    EIN Lauf mit category gesetzt, class_level=NULL; Zusatztext im Label."""
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "open", "category": "L", "class_mixed": "y",
                  "label_suffix": "Best of Day"},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 1
        assert runs[0].category == "L"
        assert runs[0].class_level is None
        assert runs[0].label_suffix == "Best of Day"
        assert "Best of Day" in runs[0].label
        assert "None" not in runs[0].label


def test_run_add_mixed_category_specific_class(app):
    """Nur Klasse bestimmt: leere Kategorie + konkrete Klassen → je ein Lauf
    mit category=NULL, class_level gesetzt (klassenübergreifend über Grössen)."""
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "open", "category": "", "class_level": ["1", "2"]},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert {r.class_level for r in runs} == {1, 2}
        assert all(r.category is None for r in runs)


def test_run_add_mixed_run_is_deduplicated(app):
    """Ein zweiter Gemischt-Lauf gleichen Typs wird als Duplikat übersprungen."""
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        db.session.add(M.EventRun(event_id=event_id, run_type="open",
                                  category=None, class_level=None))
        db.session.commit()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "open", "category": "", "class_mixed": "y"},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 1


def test_run_add_final_flag_creates_final_run_alongside_regular(app):
    """Final-Lauf (Spezialturnier, z.B. SKBS-SM) ist vom regulären Lauf gleicher
    Kategorie/Klasse unabhängig (is_final gehört zum Unique-Key)."""
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        db.session.add(M.EventRun(event_id=event_id, run_type="agility", category="L", class_level=3))
        db.session.commit()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(
            f"/club/events/{event_id}/runs/add",
            data={"run_type": "agility", "category": "L", "class_level": ["3"], "is_final": "y"},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 2
        final_runs = [r for r in runs if r.is_final]
        assert len(final_runs) == 1
        assert final_runs[0].class_level == 3

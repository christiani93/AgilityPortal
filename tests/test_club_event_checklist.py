"""Turnier-vorbereiten-Checkliste: abgeleiteter Status, hartes Export-Gate
(event_export_zip), ?force=1-Override und Skip-Toggle optionaler Schritte.
Siehe Memory project_portal_event_prepare_wizard.
"""
import json
from datetime import datetime

from app.extensions import db
from app import models as M
from app.services.event_checklist import (
    event_checklist, event_export_blockers, set_step_skipped,
)


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _superadmin():
    admin = M.User(email="super@test.ch", role="superadmin")
    db.session.add(admin)
    db.session.commit()
    return admin.id


def _bare_event():
    club = M.Club(vereinsnummer="V1", name="Club")
    db.session.add(club)
    db.session.flush()
    event = M.Event(name="Bare", organiser_club_id=club.id, status="draft")
    db.session.add(event)
    db.session.commit()
    return event


def _complete_event():
    """Event, das alle 4 PFLICHT-Punkte erfüllt."""
    club = M.Club(vereinsnummer="V2", name="Club2")
    db.session.add(club)
    db.session.flush()
    event = M.Event(name="Komplett", organiser_club_id=club.id, status="draft",
                    starts_at=datetime(2027, 3, 15), ais_turniernummer=99999)
    db.session.add(event)
    db.session.flush()
    db.session.add(M.EventRun(event_id=event.id, run_type="agility",
                              category="L", class_level=3))
    judge = M.Judge(first_name="Max", last_name="Richter")
    db.session.add(judge)
    db.session.flush()
    db.session.add(M.EventJudge(event_id=event.id, judge_id=judge.id))
    db.session.add(M.ScheduleBlock(event_id=event.id, ring="Ring 1"))
    db.session.commit()
    return event


def test_blockers_bare_event_lists_all_required(app):
    with app.app_context():
        event = _bare_event()
        assert set(event_export_blockers(event)) == {"grunddaten", "laeufe", "richter", "zeitplan"}


def test_blockers_complete_event_empty(app):
    with app.app_context():
        event = _complete_event()
        assert event_export_blockers(event) == []


def test_export_gate_blocks_incomplete(app):
    with app.app_context():
        event = _bare_event()
        client = app.test_client()
        _login(client, _superadmin())
        resp = client.get(f"/club/events/{event.id}/export.zip")
        # Blockiert → Redirect auf die Detailseite, kein ZIP.
        assert resp.status_code == 302
        assert f"/club/events/{event.id}" in resp.headers["Location"]


def test_export_force_override_bypasses_gate(app):
    with app.app_context():
        event = _bare_event()
        client = app.test_client()
        _login(client, _superadmin())
        resp = client.get(f"/club/events/{event.id}/export.zip?force=1")
        # Override → Export läuft (ZIP), kein Redirect.
        assert resp.status_code == 200
        assert resp.mimetype == "application/zip"


def test_export_complete_event_passes(app):
    with app.app_context():
        event = _complete_event()
        client = app.test_client()
        _login(client, _superadmin())
        resp = client.get(f"/club/events/{event.id}/export.zip")
        assert resp.status_code == 200
        assert resp.mimetype == "application/zip"


def test_skip_toggle_optional_step(app):
    with app.app_context():
        event = _bare_event()
        # tkamo ist optional → überspringbar.
        assert set_step_skipped(event, "tkamo", True) is True
        db.session.commit()
        skipped = json.loads(event.checklist_skipped)
        assert "tkamo" in skipped
        statuses = {s["key"]: s["status"] for s in event_checklist(event)}
        assert statuses["tkamo"] == "skipped"
        # PFLICHT-Schritt ist NICHT überspringbar.
        assert set_step_skipped(event, "zeitplan", True) is False


def test_detail_page_renders_checklist(app):
    with app.app_context():
        event = _complete_event()
        client = app.test_client()
        _login(client, _superadmin())
        resp = client.get(f"/club/events/{event.id}")
        assert resp.status_code == 200
        assert "Turnier vorbereiten".encode() in resp.data

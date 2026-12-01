"""Regression: Die einzelne SMQ-Spalte des AOA/SportyDog-Imports wird je nach
Event-Typ auf die richtigen Registration-Flags gemappt.

- bccs_sm-Event   -> bccs_sm
- skbs_sm-Event   -> skbs_sm UND is_fmbb (SKBS-SM-Tag enthaelt FMBB-Quali)
- fmbb_quali-Event-> is_fmbb

Vorher wurde SMQ hart auf bccs_sm gemappt → fuer SKBS-/FMBB-Events blieben die
Flags leer (Bug 2026-12-01, Event 37).
"""
import base64
import json

from app.extensions import db
from app import models as M

# Kopfzeile MIT SMQ-Spalte (Spaltenerkennung sucht "smq" im Namen).
HEADERS = ["Lizenz", "Hundename", "Kategorie", "Klasse",
           "Vorname", "Nachname", "Email", "Vereinnr", "S SMQ AOA"]


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _payload(rows):
    return base64.b64encode(json.dumps({
        "headers": HEADERS,
        "rows": [dict(zip(HEADERS, r)) for r in rows],
    }).encode("utf-8")).decode("ascii")


def _seed_event(event_type):
    club = M.Club(vereinsnummer="294", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(name=f"{event_type}-Test", organiser_club_id=club.id, type=event_type)
    db.session.add(event)
    db.session.commit()
    return event, admin


def _import(client, event_id, rows):
    resp = client.post("/admin/aoa-import/execute", data={
        "event_id": event_id, "csv_b64": _payload(rows),
    })
    assert resp.status_code in (302, 200)


def _reg(event_id, lic):
    dog = db.session.execute(db.select(M.Dog).filter_by(license_no=lic)).scalars().first()
    return db.session.execute(
        db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog.id)
    ).scalars().first()


# 100 = SMQ 1 (SM-angemeldet), 200 = SMQ 0
_ROWS = [
    ["100", "Alpha", "Large", "3", "Anna", "A", "a@t.ch", "294", "1"],
    ["200", "Bravo", "Large", "2", "Bea", "B", "b@t.ch", "294", "0"],
]


def _run(app, event_type):
    with app.app_context():
        event, admin = _seed_event(event_type)
        eid, aid = event.id, admin.id
        client = app.test_client()
        _login(client, aid)
        _import(client, eid, _ROWS)
        return (
            {"skbs_sm": _reg(eid, "100").skbs_sm, "is_fmbb": _reg(eid, "100").is_fmbb,
             "bccs_sm": _reg(eid, "100").bccs_sm},
            {"skbs_sm": _reg(eid, "200").skbs_sm, "is_fmbb": _reg(eid, "200").is_fmbb,
             "bccs_sm": _reg(eid, "200").bccs_sm},
        )


def test_skbs_sm_event_sets_skbs_and_fmbb(app):
    marked, unmarked = _run(app, "skbs_sm")
    assert marked == {"skbs_sm": True, "is_fmbb": True, "bccs_sm": False}
    assert unmarked == {"skbs_sm": False, "is_fmbb": False, "bccs_sm": False}


def test_fmbb_event_sets_only_fmbb(app):
    marked, unmarked = _run(app, "fmbb_quali")
    assert marked == {"skbs_sm": False, "is_fmbb": True, "bccs_sm": False}
    assert unmarked["is_fmbb"] is False


def test_bccs_sm_event_sets_only_bccs(app):
    marked, unmarked = _run(app, "bccs_sm")
    assert marked == {"skbs_sm": False, "is_fmbb": False, "bccs_sm": True}
    assert unmarked["bccs_sm"] is False


def test_regular_event_sets_no_sm_flag(app):
    marked, _ = _run(app, "regular")
    assert marked == {"skbs_sm": False, "is_fmbb": False, "bccs_sm": False}

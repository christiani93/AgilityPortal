"""Regression: Die einzelne SMQ-Spalte des AOA/SportyDog-Imports wird je nach
Event-Typ auf die richtigen Registration-Flags gemappt.

- bccs_sm-Event   -> bccs_sm
- skbs_sm-Event   -> skbs_sm UND is_fmbb (SKBS-SM-Tag enthaelt FMBB-Quali)
- fmbb_quali-Event-> is_fmbb
- is_fmbb NUR fuer FMBB-Klassen 2/3 (Klasse-1-Hunde werden nicht FMBB-markiert)
- nicht zutreffende Flags werden auf False ZURUECKGESETZT (kein Altwert aus
  frueherem Import, z.B. bccs_sm auf einem SKBS-Event)

Vorher wurde SMQ hart auf bccs_sm gemappt (Bug 2026-12-01, Event 37).
"""
import base64
import json

from app.extensions import db
from app import models as M

HEADERS = ["Lizenz", "Hundename", "Kategorie", "Klasse",
           "Vorname", "Nachname", "Email", "Vereinnr", "S SMQ AOA"]

# 100 = SMQ 1 / Large 3, 200 = SMQ 0 / Large 2, 300 = SMQ 1 / Large 1 (nicht FMBB)
_ROWS = [
    ["100", "Alpha", "Large", "3", "Anna", "A", "a@t.ch", "294", "1"],
    ["200", "Bravo", "Large", "2", "Bea", "B", "b@t.ch", "294", "0"],
    ["300", "Gamma", "Large", "1", "Cem", "C", "c@t.ch", "294", "1"],
]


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


def _import(client, event_id, rows=None):
    resp = client.post("/admin/aoa-import/execute", data={
        "event_id": event_id, "csv_b64": _payload(rows or _ROWS),
    })
    assert resp.status_code in (302, 200)


def _reg(event_id, lic):
    dog = db.session.execute(db.select(M.Dog).filter_by(license_no=lic)).scalars().first()
    return db.session.execute(
        db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog.id)
    ).scalars().first()


def _flags(event_id, lic):
    r = _reg(event_id, lic)
    return {"skbs_sm": r.skbs_sm, "is_fmbb": r.is_fmbb, "bccs_sm": r.bccs_sm}


def test_skbs_event_sets_skbs_plus_fmbb_but_not_class1_fmbb(app):
    with app.app_context():
        event, admin = _seed_event("skbs_sm")
        eid, aid = event.id, admin.id
        client = app.test_client(); _login(client, aid)
        _import(client, eid)
        assert _flags(eid, "100") == {"skbs_sm": True, "is_fmbb": True, "bccs_sm": False}
        assert _flags(eid, "200") == {"skbs_sm": False, "is_fmbb": False, "bccs_sm": False}
        # Klasse-1-Hund: SKBS ja, FMBB NEIN
        assert _flags(eid, "300") == {"skbs_sm": True, "is_fmbb": False, "bccs_sm": False}


def test_fmbb_event_sets_only_fmbb_class23(app):
    with app.app_context():
        event, admin = _seed_event("fmbb_quali")
        eid, aid = event.id, admin.id
        client = app.test_client(); _login(client, aid)
        _import(client, eid)
        assert _flags(eid, "100") == {"skbs_sm": False, "is_fmbb": True, "bccs_sm": False}
        assert _flags(eid, "300")["is_fmbb"] is False   # Klasse 1 nicht FMBB


def test_bccs_event_sets_only_bccs(app):
    with app.app_context():
        event, admin = _seed_event("bccs_sm")
        eid, aid = event.id, admin.id
        client = app.test_client(); _login(client, aid)
        _import(client, eid)
        assert _flags(eid, "100") == {"skbs_sm": False, "is_fmbb": False, "bccs_sm": True}


def test_regular_event_sets_no_sm_flag(app):
    with app.app_context():
        event, admin = _seed_event("regular")
        eid, aid = event.id, admin.id
        client = app.test_client(); _login(client, aid)
        _import(client, eid)
        assert _flags(eid, "100") == {"skbs_sm": False, "is_fmbb": False, "bccs_sm": False}


def test_reimport_resets_stale_bccs_sm(app):
    """Event 37-Szenario: ein frueherer Import hatte bccs_sm gesetzt; der neue
    Import auf einem SKBS-Event muss das stale bccs_sm auf False zuruecksetzen."""
    with app.app_context():
        event, admin = _seed_event("skbs_sm")
        eid, aid = event.id, admin.id
        client = app.test_client(); _login(client, aid)
        _import(client, eid)
        # kuenstlich ein Altwert setzen (wie aus Pre-Fix-Import)
        _reg(eid, "100").bccs_sm = True
        db.session.commit()
        # erneut importieren
        _import(client, eid)
        assert _flags(eid, "100") == {"skbs_sm": True, "is_fmbb": True, "bccs_sm": False}

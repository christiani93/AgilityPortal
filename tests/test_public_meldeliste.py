"""Öffentliche SM-/FMBB-Meldeliste (zum Verlinken): filtert korrekt nach Flag.

Importiert eine SportyDog-Datei in ein publiziertes SKBS-SM-Event und prüft, dass
/events/<id>/meldeliste/sm die skbs_sm-Hunde und /meldeliste/fmbb die is_fmbb-Hunde
(ohne Klasse-1) listet.
"""
import base64
import json

from app.extensions import db
from app import models as M

HEADERS = ["Lizenz", "Hundename", "Kategorie", "Klasse",
           "Vorname", "Nachname", "Email", "Vereinnr", "S SMQ AOA"]
_ROWS = [
    ["100", "Alpha", "Large", "3", "Anna", "A", "a@t.ch", "294", "1"],
    ["200", "Bravo", "Large", "2", "Bea", "B", "b@t.ch", "294", "0"],
    ["300", "Gamma", "Large", "1", "Cem", "C", "c@t.ch", "294", "1"],
]


def _login(client, uid):
    with client.session_transaction() as s:
        s["_user_id"] = str(uid); s["_fresh"] = True


def _payload(rows):
    return base64.b64encode(json.dumps({
        "headers": HEADERS, "rows": [dict(zip(HEADERS, r)) for r in rows],
    }).encode("utf-8")).decode("ascii")


def _seed():
    club = M.Club(vereinsnummer="294", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin]); db.session.flush()
    ev = M.Event(name="SKBS-SM + FMBB 05.12.", organiser_club_id=club.id,
                 type="skbs_sm", is_published=True)
    db.session.add(ev); db.session.commit()
    return ev, admin


def test_public_meldeliste_sm_and_fmbb(app):
    with app.app_context():
        ev, admin = _seed()
        eid, aid = ev.id, admin.id
        client = app.test_client(); _login(client, aid)
        client.post("/admin/aoa-import/execute",
                    data={"event_id": eid, "csv_b64": _payload(_ROWS)})

        # SM-Meldeliste: 100 (L3) + 300 (L1) sind skbs_sm, 200 nicht
        sm = client.get(f"/events/{eid}/meldeliste/sm")
        assert sm.status_code == 200
        body = sm.get_data(as_text=True)
        assert "Alpha" in body and "Gamma" in body
        assert "Bravo" not in body

        # FMBB-Meldeliste: nur 100 (L3), NICHT 300 (L1 nicht FMBB), NICHT 200
        fmbb = client.get(f"/events/{eid}/meldeliste/fmbb")
        assert fmbb.status_code == 200
        body = fmbb.get_data(as_text=True)
        assert "Alpha" in body
        assert "Gamma" not in body and "Bravo" not in body


def test_public_meldeliste_unpublished_404_without_key(app):
    with app.app_context():
        ev, admin = _seed()
        ev.is_published = False
        db.session.commit()
        eid = ev.id
        client = app.test_client()
        assert client.get(f"/events/{eid}/meldeliste/sm").status_code == 404


def test_public_meldeliste_unknown_kind_404(app):
    with app.app_context():
        ev, _ = _seed()
        eid = ev.id
        client = app.test_client()
        assert client.get(f"/events/{eid}/meldeliste/xyz").status_code == 404

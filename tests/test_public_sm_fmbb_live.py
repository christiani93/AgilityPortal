"""Live-Seite: SKBS-SM-Rangliste (Finalisten-Filter, analog BCCS) + FMBB-WM-Quali.

Prüft, dass event_live_json für einen SKBS-SM-Tag die Finalisten-gefilterte
Rangliste liefert und für FMBB-fähige Events die aus dem Import-Paket gelesene
FMBB-Tagesrangliste (fmbb.json) zurückgibt.
"""
import json
import os

from app.extensions import db
from app.models import Event, EventFinalist, Result, ResultImport


def _mk_import_with_rows(ev, tmp_path, fmbb_payload=None):
    """ResultImport + ein paar Result-Zeilen anlegen; optional fmbb.json ablegen."""
    base_dir = tmp_path / "imp1"
    base_dir.mkdir()
    ri = ResultImport(
        event_id=ev.id,
        schema="agility.exchange.resultexport.v1",
        final=False,
        zip_path=str(base_dir / "result_export.zip"),
        sha256="deadbeef",
    )
    db.session.add(ri)
    db.session.flush()

    # 3 Teams im selben Lauf (Large Agility Kl.3): 2 davon Finalisten.
    teams = [
        ("Fay",   "Anna Muster",   1, 31.30),
        ("Loca",  "Bea Beispiel",  2, 32.60),
        ("Rex",   "Chris NichtFinal", 3, 35.00),
    ]
    for i, (dog, hf, rank, t) in enumerate(teams, start=1):
        db.session.add(Result(
            result_import_id=ri.id, event_id=ev.id,
            ring="Ring 1", discipline="Agility", category_code="Large", class_level=3,
            run_no=1, registration_external_id=f"R{i}", start_no=i,
            rank=rank, time_s=t, faults=0, refusals=0, total_faults=0.0,
            eliminated=False, status="V", dog_name=dog, handler_name=hf,
        ))

    if fmbb_payload is not None:
        with open(base_dir / "fmbb.json", "w", encoding="utf-8") as fh:
            json.dump(fmbb_payload, fh, ensure_ascii=False)

    db.session.commit()
    return ri


_FMBB_PAYLOAD = {
    "event_external_id": "sm-fmbb-test",
    "veranstaltungsart": "FMBB-Quali",
    "total_fmbb_teams": 2,
    "runs": [{
        "kategorie": "Large", "klasse": "2+3", "laufart": "Agility",
        "sct": 36, "mct": 60,
        "rankings": [
            {"license": "L1", "dog_name": "Fay", "handler_name": "Anna Muster",
             "klasse": "3", "rang": 1, "points": 20.0, "zeit": 31.30,
             "zeitfehler": 0.0, "fehler_parcours": 0, "fehler_total": 0.0, "dis": False},
            {"license": "L9", "dog_name": "Pat", "handler_name": "Dis Team",
             "klasse": "2", "rang": None, "points": 0.0, "zeit": 999.99,
             "zeitfehler": None, "fehler_parcours": 5, "fehler_total": 999.0, "dis": True},
        ],
    }],
}


def test_skbs_live_filters_to_finalists(app, tmp_path):
    client = app.test_client()
    ev = Event(name="SKBS-SM Tag", type="skbs_sm", status="open",
               is_published=True, external_id="skbs-live")
    db.session.add(ev)
    db.session.flush()

    _mk_import_with_rows(ev, tmp_path, fmbb_payload=_FMBB_PAYLOAD)
    # Nur Fay + Loca sind Finalisten; Rex nicht.
    for pos, (dog, hf) in enumerate([("Fay", "Anna Muster"), ("Loca", "Bea Beispiel")], start=1):
        db.session.add(EventFinalist(event_id=ev.id, license=f"F{pos}", dog_name=dog,
                                     handler_name=hf, source="agility", position=pos))
    db.session.commit()

    data = client.get(f"/club/api/events/{ev.id}/live.json").get_json()

    # Haupt-Resultate: alle 3 Teams
    all_dogs = [r["dog_name"] for c in data["result_classes"] for r in c["results"]]
    assert set(all_dogs) == {"Fay", "Loca", "Rex"}

    # SKBS-Rangliste: nur Finalisten (Fay, Loca), Rex gefiltert
    skbs_dogs = [r["dog_name"] for c in data["skbs_result_classes"] for r in c["results"]]
    assert set(skbs_dogs) == {"Fay", "Loca"}
    assert "Rex" not in skbs_dogs

    # Kein BCCS-Block für einen SKBS-Tag
    assert data["bccs_result_classes"] == []

    # FMBB-Rangliste aus fmbb.json
    assert len(data["fmbb_runs"]) == 1
    fr = data["fmbb_runs"][0]
    assert fr["laufart"] == "Agility" and fr["sct"] == 36
    assert fr["rankings"][0]["points"] == 20.0
    assert fr["rankings"][1]["dis"] is True


def test_fmbb_quali_event_shows_fmbb_not_skbs(app, tmp_path):
    client = app.test_client()
    ev = Event(name="FMBB Sonntag", type="fmbb_quali", status="open",
               is_published=True, external_id="fmbb-live")
    db.session.add(ev)
    db.session.flush()
    _mk_import_with_rows(ev, tmp_path, fmbb_payload=_FMBB_PAYLOAD)
    db.session.commit()

    data = client.get(f"/club/api/events/{ev.id}/live.json").get_json()
    # fmbb_quali ist allows_fmbb → FMBB-Rangliste da
    assert len(data["fmbb_runs"]) == 1
    # Aber kein SKBS-Block (anderer Typ)
    assert data["skbs_result_classes"] == []


def test_no_fmbb_file_yields_empty(app, tmp_path):
    client = app.test_client()
    ev = Event(name="SKBS ohne FMBB-Datei", type="skbs_sm", status="open",
               is_published=True, external_id="skbs-nofmbb")
    db.session.add(ev)
    db.session.flush()
    _mk_import_with_rows(ev, tmp_path, fmbb_payload=None)  # keine fmbb.json
    db.session.commit()

    data = client.get(f"/club/api/events/{ev.id}/live.json").get_json()
    assert data["fmbb_runs"] == []
    # Ohne Finalisten auch keine SKBS-Rangliste
    assert data["skbs_result_classes"] == []


def test_live_page_renders_for_skbs(app, tmp_path):
    client = app.test_client()
    ev = Event(name="SKBS Render", type="skbs_sm", status="open",
               is_published=True, external_id="skbs-render")
    db.session.add(ev)
    db.session.commit()
    resp = client.get(f"/club/events/{ev.id}/live")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "live.json" in body
    assert "appendFmbbSection" in body  # neues JS ist drin


def test_results_print_page_shows_skbs_and_fmbb(app, tmp_path):
    """Die dauerhafte, login-freie Ranglisten-Seite (`club.event_results_print`)
    zeigt SKBS-SM- (nur Finalisten) und FMBB-WM-Quali-Ranglisten genauso wie die
    transiente Live-Seite — Wunsch Chris 05.12.2026 (bisher nur auf /live)."""
    client = app.test_client()
    ev = Event(name="SKBS-SM Druckseite", type="skbs_sm", status="closed",
               is_published=True, external_id="skbs-print")
    db.session.add(ev)
    db.session.flush()
    _mk_import_with_rows(ev, tmp_path, fmbb_payload=_FMBB_PAYLOAD)
    for pos, (dog, hf) in enumerate([("Fay", "Anna Muster"), ("Loca", "Bea Beispiel")], start=1):
        db.session.add(EventFinalist(event_id=ev.id, license=f"F{pos}", dog_name=dog,
                                     handler_name=hf, source="agility", position=pos))
    db.session.commit()

    resp = client.get(f"/club/events/{ev.id}/results/print")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)

    # Haupt-Rangliste: alle 3, SKBS-Block: nur Finalisten.
    assert "Rex" in body
    skbs_section = body[body.index("SKBS-SM Rangliste"):]
    assert "Fay" in skbs_section and "Loca" in skbs_section
    assert "Rex" not in skbs_section

    # FMBB-Rangliste aus fmbb.json.
    assert "FMBB-WM-Quali Rangliste" in body
    fmbb_section = body[body.index("FMBB-WM-Quali Rangliste"):]
    assert "Fay" in fmbb_section
    assert "Pat" in fmbb_section  # DIS-Team wird trotzdem gelistet

    # Quali-Rangliste: ALLE Large-Starter (auch Rex, der kein Finalist ist).
    assert "SKBS-SM Qualifikation" in body
    quali_section = body[body.index("SKBS-SM Qualifikation"):body.index("SKBS-SM Rangliste")]
    assert "Fay" in quali_section and "Loca" in quali_section and "Rex" in quali_section


def test_skbs_quali_classes_only_large_category(app, tmp_path):
    """`skbs_quali_classes` (live.json) zeigt NUR Kategorie Large — SKBS-SM ist
    Large-only, der Tag läuft meist kombiniert mit anderen Kategorien, die nicht
    in die SKBS-Quali-Anzeige gehören."""
    client = app.test_client()
    ev = Event(name="SKBS mit anderen Kategorien", type="skbs_sm", status="open",
               is_published=True, external_id="skbs-mixed")
    db.session.add(ev)
    db.session.flush()
    ri = _mk_import_with_rows(ev, tmp_path, fmbb_payload=None)
    db.session.add(Result(
        result_import_id=ri.id, event_id=ev.id,
        ring="Ring 1", discipline="Agility", category_code="Medium", class_level=2,
        run_no=1, registration_external_id="RMed1", start_no=10,
        rank=1, time_s=20.0, faults=0, refusals=0, total_faults=0.0,
        eliminated=False, status="V", dog_name="MedDog", handler_name="Medium Handler",
    ))
    db.session.commit()

    data = client.get(f"/club/api/events/{ev.id}/live.json").get_json()
    cats = {c["category_code"] for c in data["skbs_quali_classes"]}
    assert cats == {"Large"}
    assert "Medium" not in cats


def test_import_extracts_fmbb_json(app):
    """import_result_export_zip legt fmbb.json neben dem ZIP ab (base_dir)."""
    import io, zipfile, os
    from app.services.exchange_service import import_result_export_zip, RESULT_EXPORT_SCHEMA

    ev = Event(name="SKBS Import", type="skbs_sm", status="open",
               is_published=True, external_id="skbs-imp")
    db.session.add(ev)
    db.session.commit()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"schema": RESULT_EXPORT_SCHEMA}))
        zf.writestr("results.json", json.dumps({
            "event_external_id": "skbs-imp", "final": False, "classes": [],
        }))
        zf.writestr("fmbb.json", json.dumps(_FMBB_PAYLOAD, ensure_ascii=False))
    ri = import_result_export_zip(buf.getvalue())

    fmbb_path = os.path.join(os.path.dirname(ri.zip_path), "fmbb.json")
    assert os.path.exists(fmbb_path)
    with open(fmbb_path, encoding="utf-8") as fh:
        payload = json.load(fh)
    assert payload["veranstaltungsart"] == "FMBB-Quali"
    assert payload["runs"][0]["sct"] == 36

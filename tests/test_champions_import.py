"""Test: Champions-Import (BCCS-SM/SKBS-SM-Final-Sieger → EventFinalist source='champion').

Pendant zu test_finalists_import; speist die Titelverteidiger-Automatik im Folgejahr
(carry_over_title_defenders_from_previous).
"""
import io
import json
import zipfile

from app.extensions import db
from app.models import Event, EventFinalist
from app.services.exchange_service import _import_champions


def _zip_with_champions(payload):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("champions.json", json.dumps(payload))
    buf.seek(0)
    return zipfile.ZipFile(buf)


def test_import_bccs_champions_mit_category_division(app):
    with app.app_context():
        ev = Event(name="BCCS-SM Champions")
        db.session.add(ev)
        db.session.flush()

        zf = _zip_with_champions({"veranstaltungsart": "BCCS-SM", "champions": [
            {"license": "14848", "dog_name": "Hope", "handler_name": "Petra",
             "category": "Intermediate", "division": "sm", "final_rank": 1},
            {"license": "16443", "dog_name": "Dash", "handler_name": "Sandra",
             "category": "Large", "division": "sm", "final_rank": 1},
        ]})
        _import_champions(zf, ev)
        db.session.commit()

        champs = {c.license: c for c in
                  EventFinalist.query.filter_by(event_id=ev.id, source="champion")}
        assert set(champs) == {"14848", "16443"}
        assert champs["14848"].category == "Intermediate" and champs["14848"].division == "sm"
        assert champs["14848"].quali_rank == 1 and champs["14848"].from_class is None


def test_import_skbs_champions_ohne_category_division(app):
    with app.app_context():
        ev = Event(name="SKBS-SM Champions")
        db.session.add(ev)
        db.session.flush()
        zf = _zip_with_champions({"veranstaltungsart": "SKBS-SM", "champions": [
            {"license": "14219", "dog_name": "Fitch", "handler_name": "Andrea",
             "final_rank": 1},
        ]})
        _import_champions(zf, ev)
        db.session.commit()
        c = EventFinalist.query.filter_by(event_id=ev.id, source="champion").one()
        assert c.category is None and c.division is None and c.quali_rank == 1


def test_import_champions_idempotent(app):
    with app.app_context():
        ev = Event(name="Re-Import Champions")
        db.session.add(ev)
        db.session.flush()
        payload = {"champions": [{"license": "X", "dog_name": "D", "handler_name": "H",
                                  "category": "Large", "division": "sm", "final_rank": 1}]}
        _import_champions(_zip_with_champions(payload), ev)
        db.session.commit()
        _import_champions(_zip_with_champions(payload), ev)
        db.session.commit()
        assert EventFinalist.query.filter_by(event_id=ev.id, source="champion").count() == 1


def test_import_champions_preserves_finalists_and_title_defenders(app):
    """Champion-Import ersetzt NUR champion-Zeilen; Quali-Finalisten und
    Titelverteidiger des Events bleiben unberührt."""
    with app.app_context():
        ev = Event(name="Mixed Finalists")
        db.session.add(ev)
        db.session.flush()
        db.session.add(EventFinalist(event_id=ev.id, license="Q1", dog_name="Quali",
                                     handler_name="H", source="agility", position=1))
        db.session.add(EventFinalist(event_id=ev.id, license="T1", dog_name="TV",
                                     handler_name="H", source="title_defender", position=2))
        db.session.commit()

        _import_champions(_zip_with_champions(
            {"champions": [{"license": "C1", "dog_name": "Champ", "handler_name": "H",
                            "category": "Large", "division": "sm", "final_rank": 1}]}), ev)
        db.session.commit()

        by_src = {}
        for f in EventFinalist.query.filter_by(event_id=ev.id):
            by_src.setdefault(f.source, []).append(f.license)
        assert by_src["agility"] == ["Q1"]
        assert by_src["title_defender"] == ["T1"]
        assert by_src["champion"] == ["C1"]

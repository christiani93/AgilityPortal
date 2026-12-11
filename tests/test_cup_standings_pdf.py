"""Tests für die Cup-Gesamtwertung als PDF (build_cup_standings_pdf).

Prüft nur das Rendering – die Punkteberechnung selbst deckt
test_cup_standings.py ab. Fokus: gültiges PDF, mehrere Gruppen/Meetings,
Sonderzeichen in Namen, leere Eingabe.
"""
from datetime import datetime

from app.extensions import db
from app.models import Cup, CupEvent, Event, ResultImport, Result
from app.services.cup_standings import compute_standings
from app.services.cup_standings_pdf import build_cup_standings_pdf


def _result(ri, ev, **kw):
    base = dict(result_import_id=ri.id, event_id=ev.id, eliminated=False,
                category_code="Small", class_level=1, discipline="Open")
    base.update(kw)
    return Result(**base)


def _seed_cup(split_by_class=False):
    cup = Cup(name="WiMeSma Cup 2026", season=2026,
              points_table='{"1": 20, "2": 17, "3": 15}',
              standings_disciplines='["open", "jumping"]',
              count_best_meetings=2, split_by_class=split_by_class)
    db.session.add(cup)
    db.session.flush()
    for mno in (1, 2):
        ev = Event(name=f"Meeting {mno} Zürich", starts_at=datetime(2026, 11, mno + 14))
        db.session.add(ev)
        db.session.flush()
        db.session.add(CupEvent(cup_id=cup.id, event_id=ev.id, meeting_no=mno))
        ri = ResultImport(event_id=ev.id, schema="test")
        db.session.add(ri)
        db.session.flush()
        # Zwei Hunde, Sonderzeichen + Gedankenstrich im Namen (Latin-1-Stolperfalle)
        db.session.add_all([
            _result(ri, ev, dog_name="Shy’m", handler_name="Küng – Zoé", rank=1),
            _result(ri, ev, dog_name="Benni", handler_name="Ali", rank=2),
        ])
    db.session.commit()
    return cup


def test_build_cup_standings_pdf_valid(app):
    cup = _seed_cup()
    # gettext im Builder braucht einen Request-Kontext (Locale-Selector).
    with app.test_request_context():
        standings = compute_standings(cup)
        pdf_bytes, filename = build_cup_standings_pdf(cup, standings)

    assert pdf_bytes[:4] == b"%PDF"
    assert len(pdf_bytes) > 1000
    assert filename.endswith(".pdf")
    assert "2026" in filename
    # keine Sonderzeichen/Leerzeichen im Dateinamen (slug)
    assert " " not in filename and "’" not in filename


def test_build_cup_standings_pdf_split_classes_multiple_groups(app):
    cup = _seed_cup(split_by_class=True)
    with app.test_request_context():
        standings = compute_standings(cup)
        # mindestens eine Gruppe (Small – Klasse 1)
        assert standings
        pdf_bytes, _fn = build_cup_standings_pdf(cup, standings)
    assert pdf_bytes[:4] == b"%PDF"


def test_build_cup_standings_pdf_empty_standings(app):
    cup = Cup(name="Leer", season=2026, points_table='{"1": 20}')
    db.session.add(cup)
    db.session.commit()
    with app.test_request_context():
        pdf_bytes, _fn = build_cup_standings_pdf(cup, {})
    # Leeres Standings -> Platzhalterseite, trotzdem gültiges PDF
    assert pdf_bytes[:4] == b"%PDF"


# --------------------------------------------------------------------------
# Routen (Blueprint-Registrierung + url_for der Buttons)
# --------------------------------------------------------------------------

def test_admin_standings_pdf_route(app, client, admin_key):
    cup = _seed_cup()
    cup.is_active = True
    db.session.commit()
    r = client.get(f"/admin/cups/{cup.id}/standings.pdf?key={admin_key}")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"
    assert r.data[:4] == b"%PDF"


def test_admin_standings_pdf_route_redirects_without_results(app, client, admin_key):
    cup = Cup(name="Ohne Resultate", season=2026, points_table='{"1": 20}')
    db.session.add(cup)
    db.session.commit()
    r = client.get(f"/admin/cups/{cup.id}/standings.pdf?key={admin_key}")
    assert r.status_code == 302  # zurück zur Detailseite mit flash


def test_admin_cup_detail_renders_with_button(app, client, admin_key):
    """Detailseite muss rendern – fängt kaputtes url_for des neuen Buttons ab."""
    cup = _seed_cup()
    db.session.commit()
    r = client.get(f"/admin/cups/{cup.id}?key={admin_key}")
    assert r.status_code == 200
    assert b"standings.pdf" in r.data


def test_public_standings_pdf_route(app, client):
    cup = _seed_cup()
    cup.is_active = True
    db.session.commit()
    r = client.get(f"/cups/{cup.id}/standings.pdf")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"

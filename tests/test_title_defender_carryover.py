"""Generisches Titelverteidiger-System (Chris-Auftrag 27.11.2026, "rundum"):
beim Anlegen eines wiederkehrenden Turniers aus einer Vorlage werden die
Vorjahres-Sieger (EventFinalist source='champion') des letzten früheren Turniers
derselben Vorlage automatisch als source='title_defender' ins neue Event
übernommen — Pendant zum HCS-Cup-Mechanismus fürs EventFinalist-Register.
"""
from datetime import datetime

from app.extensions import db
from app import models as M
from app.services.bccs_qualification_service import (
    carry_over_title_defenders_from_previous,
)
from app.services.template_service import create_event_from_template


def _template():
    tpl = M.EventTemplate(name="BCCS-SM Vorlage", type="bccs_sm")
    db.session.add(tpl)
    db.session.flush()
    return tpl


def _event(template_id, starts_at, typ="bccs_sm"):
    ev = M.Event(name="BCCS", type=typ, status="open",
                 starts_at=starts_at, source_template_id=template_id)
    db.session.add(ev)
    db.session.flush()
    return ev


def _champion(event_id, lic, dog, handler, category=None, division=None, pos=1):
    db.session.add(M.EventFinalist(
        event_id=event_id, license=lic, dog_name=dog, handler_name=handler,
        source="champion", quali_rank=1, category=category, division=division,
        position=pos,
    ))


def _title_defenders(event_id):
    return M.EventFinalist.query.filter_by(
        event_id=event_id, source="title_defender").all()


def test_carries_previous_year_champions_as_title_defenders(app):
    with app.app_context():
        tpl = _template()
        prev = _event(tpl.id, datetime(2025, 11, 21))
        _champion(prev.id, "14848", "Hope", "Petra", category="Intermediate", division="sm")
        _champion(prev.id, "16443", "Dash", "Sandra", category="Large", division="sm", pos=2)
        new = _event(tpl.id, datetime(2026, 11, 21))
        db.session.commit()

        added = carry_over_title_defenders_from_previous(new)
        assert added == 2
        tvs = _title_defenders(new.id)
        assert {(t.license, t.category, t.division) for t in tvs} == {
            ("14848", "Intermediate", "sm"), ("16443", "Large", "sm")}
        # TV haben keine Quali-Rank/Klasse
        assert all(t.from_class is None and t.quali_rank is None for t in tvs)


def test_noop_without_source_template(app):
    with app.app_context():
        ev = M.Event(name="Standalone", type="bccs_sm", status="open",
                     starts_at=datetime(2026, 11, 21), source_template_id=None)
        db.session.add(ev)
        db.session.commit()
        assert carry_over_title_defenders_from_previous(ev) == 0


def test_noop_when_prior_has_no_champions(app):
    with app.app_context():
        tpl = _template()
        prev = _event(tpl.id, datetime(2025, 11, 21))  # keine champions
        new = _event(tpl.id, datetime(2026, 11, 21))
        db.session.commit()
        assert carry_over_title_defenders_from_previous(new) == 0
        assert _title_defenders(new.id) == []


def test_ignores_later_events_only_takes_earlier(app):
    with app.app_context():
        tpl = _template()
        # Ein SPÄTERES Turnier derselben Vorlage darf nicht als Quelle dienen
        later = _event(tpl.id, datetime(2027, 11, 21))
        _champion(later.id, "99999", "Future", "Nobody", category="Large", division="sm")
        new = _event(tpl.id, datetime(2026, 11, 21))
        db.session.commit()
        assert carry_over_title_defenders_from_previous(new) == 0


def test_picks_most_recent_prior_event(app):
    with app.app_context():
        tpl = _template()
        old = _event(tpl.id, datetime(2024, 11, 21))
        _champion(old.id, "11111", "Alt", "Alt", category="Large", division="sm")
        recent = _event(tpl.id, datetime(2025, 11, 21))
        _champion(recent.id, "22222", "Neu", "Neu", category="Large", division="sm")
        new = _event(tpl.id, datetime(2026, 11, 21))
        db.session.commit()
        carry_over_title_defenders_from_previous(new)
        tvs = _title_defenders(new.id)
        assert {t.license for t in tvs} == {"22222"}  # nur das jüngste Vorjahr


def test_idempotent_no_duplicates(app):
    with app.app_context():
        tpl = _template()
        prev = _event(tpl.id, datetime(2025, 11, 21))
        _champion(prev.id, "14848", "Hope", "Petra", category="Intermediate", division="sm")
        new = _event(tpl.id, datetime(2026, 11, 21))
        db.session.commit()
        assert carry_over_title_defenders_from_previous(new) == 1
        assert carry_over_title_defenders_from_previous(new) == 0  # zweiter Lauf: nichts neu
        assert len(_title_defenders(new.id)) == 1


def test_create_event_from_template_triggers_carryover(app):
    """Integration: der gemeinsame Erzeugungspfad hängt den Carryover ein."""
    with app.app_context():
        tpl = _template()
        prev = _event(tpl.id, datetime(2025, 11, 21))
        _champion(prev.id, "14848", "Hope", "Petra", category="Intermediate", division="sm")
        db.session.commit()

        new_event, messages = create_event_from_template(
            tpl, {"name": "BCCS 2026", "starts_at": "2026-11-21"})
        assert new_event is not None
        tvs = _title_defenders(new_event.id)
        assert {t.license for t in tvs} == {"14848"}
        assert any("Titelverteidiger" in m[0] for m in messages)

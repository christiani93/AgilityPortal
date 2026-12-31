"""live.json-Zusatzfelder für die AgilityEvents-Integration (agilityevents.ch
spiegelt uns read-only): registration_url/-label + startlist_classes.

Siehe Anfrage code-9e (AgilityEvents) 2026-12-10: beide Felder ersetzen ein
bisher nötiges HTML-Scraping von /events/<id>.
"""
from app.extensions import db
from app import models as M


def _event(**kw):
    ev = M.Event(name="Live-Fields-Event", status="open", **kw)
    db.session.add(ev)
    db.session.commit()
    return ev


_lic_counter = [0]


def _add_reg(event_id, category_code, class_level, start_number=None,
             status=M.RegistrationStatus.CONFIRMED):
    _lic_counter[0] += 1
    dog = M.Dog(name=f"Hund-{category_code}{class_level}",
                license_no=str(900000 + _lic_counter[0]),
                license_kind=M.LicenseKind.CH)
    db.session.add(dog)
    db.session.flush()
    db.session.add(M.Registration(
        event_id=event_id, dog_id=dog.id, status=status,
        category_code=category_code, class_level=class_level,
        start_number=start_number,
    ))
    db.session.commit()


def test_registration_url_mirrors_external_link(app):
    with app.app_context():
        ev = _event(registration_external=True,
                    registration_url="https://agilitysports.ch/x?editid1=12373")
        resp = app.test_client().get(f"/club/api/events/{ev.id}/live.json")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["registration_url"] == "https://agilitysports.ch/x?editid1=12373"
        assert data["registration_label"]  # nicht leer


def test_registration_url_none_without_external_link(app):
    with app.app_context():
        ev = _event()  # keine externe Anmeldung
        data = app.test_client().get(f"/club/api/events/{ev.id}/live.json").get_json()
        assert data["registration_url"] is None
        assert data["registration_label"] is None


def test_registration_url_none_when_external_flag_but_no_url(app):
    with app.app_context():
        ev = _event(registration_external=True, registration_url=None)
        data = app.test_client().get(f"/club/api/events/{ev.id}/live.json").get_json()
        assert data["registration_url"] is None


def test_startlist_classes_before_draw_without_startnumbers(app):
    with app.app_context():
        ev = _event()
        # bewusst verwürfelt + Duplikat (zweite Large-1-Anmeldung)
        _add_reg(ev.id, "Large", 2)
        _add_reg(ev.id, "Small", 1)
        _add_reg(ev.id, "Large", 1)
        _add_reg(ev.id, "Large", 1)
        data = app.test_client().get(f"/club/api/events/{ev.id}/live.json").get_json()
        classes = data["startlist_classes"]
        # Jede (Kategorie, Klasse) nur einmal, sortiert S→M→I→L, dann Klasse
        assert [(c["category_code"], c["class_level"]) for c in classes] == [
            ("Small", 1), ("Large", 1), ("Large", 2),
        ]
        assert all(c["has_startnumbers"] is False for c in classes)


def test_startlist_classes_has_startnumbers_flag(app):
    with app.app_context():
        ev = _event()
        _add_reg(ev.id, "Medium", 3, start_number=1301)
        data = app.test_client().get(f"/club/api/events/{ev.id}/live.json").get_json()
        classes = data["startlist_classes"]
        assert len(classes) == 1
        assert classes[0]["has_startnumbers"] is True


def test_startlist_classes_excludes_cancelled(app):
    with app.app_context():
        ev = _event()
        _add_reg(ev.id, "Small", 1, status=M.RegistrationStatus.CANCELLED)
        _add_reg(ev.id, "Large", 3)
        data = app.test_client().get(f"/club/api/events/{ev.id}/live.json").get_json()
        pairs = [(c["category_code"], c["class_level"]) for c in data["startlist_classes"]]
        assert pairs == [("Large", 3)]


def test_schedule_block_exposes_judge_fields(app):
    """live.json-Zeitplanblöcke tragen den Richter (judge_ais_id/judge_name),
    damit agilityevents.ch ihn pro Lauf-Block anzeigen kann — gespiegelt vom
    export.zip. Null-sicher: Nicht-Lauf-Segmente/Blöcke ohne Richter → None.
    Anfrage code-8f (AgilityEvents) 2026-12-31."""
    with app.app_context():
        ev = _event()
        judge = M.Judge(first_name="Ismael", last_name="Elpida", ais_judge_id=4711)
        db.session.add(judge)
        db.session.flush()
        # Lauf-Block mit direktem Richter (ohne EventRun → judge-Property fällt
        # auf direct_judge zurück) + ein Block ganz ohne Richter.
        db.session.add_all([
            M.ScheduleBlock(event_id=ev.id, ring="Ring 1", block_type="run",
                            discipline="jumping", category_code="Large",
                            class_level=1, judge_id=judge.id, sort_index=0),
            M.ScheduleBlock(event_id=ev.id, ring="Ring 1", block_type="run",
                            discipline="agility", category_code="Small",
                            class_level=1, sort_index=1),
        ])
        db.session.commit()

        data = app.test_client().get(f"/club/api/events/{ev.id}/live.json").get_json()
        items = data["schedule"]["Ring 1"]
        with_judge = [b for b in items if b.get("judge_name")]
        assert any(
            b["judge_name"] == "Ismael Elpida" and b["judge_ais_id"] == 4711
            for b in with_judge
        )
        # Block ohne Richter liefert die Felder als None (nicht fehlend/Crash).
        no_judge = [b for b in items
                    if b.get("category_code") == "Small" and b["block_type"] == "run"]
        assert no_judge and all(
            b["judge_name"] is None and b["judge_ais_id"] is None for b in no_judge)

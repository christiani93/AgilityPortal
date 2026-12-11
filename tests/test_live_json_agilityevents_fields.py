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

"""SW-Guide M-10 / TSchV Art. 30a: Teilnehmerliste nach Tierschutzverordnung.

Per-Event-CSV-Export, der pro teilnehmende Person (Hundeführer) Name, Adresse
und Nationalität plus Anzahl/Mikrochip der mitgeführten Hunde enthält. Anders als
der Lizenzcheck: ausländische Hunde UND Oldies sind enthalten (tierschutzrelevant),
keine Lizenz-Dedup, aber pro Hund nur eine Zeile (nicht pro Lauf).
"""
import csv
import io

from app.extensions import db
from app.models import (Club, Dog, Event, LicenseKind, Person, Registration,
                        RegistrationStatus, User)


def _seed(app):
    club = Club(vereinsnummer="100", name="Veranstalter-Verein")
    other_club = Club(vereinsnummer="200", name="Fremd-Verein")
    db.session.add_all([club, other_club])
    db.session.flush()

    event = Event(name="Tierschutz-Testevent", organiser_club_id=club.id)
    db.session.add(event)
    db.session.flush()

    admin = User(email="admin@verein.ch", role="club_admin", club_id=club.id)
    admin.set_password("pw")
    foreign_admin = User(email="fremd@verein.ch", role="club_admin", club_id=other_club.id)
    foreign_admin.set_password("pw")
    superadmin = User(email="super@portal.ch", role="superadmin")
    superadmin.set_password("pw")
    db.session.add_all([admin, foreign_admin, superadmin])

    # Person A: volle Adresse + Nationalität GER, zwei Hunde (einer Oldie).
    pa = Person(first_name="Anna", last_name="Zumstein", email="a@z.ch",
                street="Dorfstrasse 1", postal_code="3000", city="Bern",
                nationality="GER")
    # Person B: keine Nationalität gesetzt, ein ausländischer Hund.
    pb = Person(first_name="Bruno", last_name="Alder", email="b@a.ch",
                street="Weg 2", postal_code="8000", city="Zürich")
    db.session.add_all([pa, pb])
    db.session.flush()

    dog_a1 = Dog(name="Fido", license_no="50001", license_kind=LicenseKind.CH,
                 microchip="111111111111111")
    dog_a2 = Dog(name="Oldie-Rex", license_no="50002", license_kind=LicenseKind.CH,
                 microchip="222222222222222", is_oldie=True)
    dog_b = Dog(name="Gaston", license_no="FRA-99", license_kind=LicenseKind.FOREIGN,
                microchip="333333333333333")
    db.session.add_all([dog_a1, dog_a2, dog_b])
    db.session.flush()

    def reg(dog, person, cls, cat="Large", status=RegistrationStatus.CONFIRMED):
        return Registration(event_id=event.id, dog_id=dog.id, handler_id=person.id,
                            status=status, class_level=cls, category_code=cat)

    db.session.add_all([
        reg(dog_a1, pa, 1),            # Fido, Lauf 1
        reg(dog_a1, pa, 2),            # Fido nochmal (anderer Lauf) → Dedup auf 1 Zeile
        reg(dog_a2, pa, 3),            # Oldie-Rex → MUSS enthalten sein
        reg(dog_b, pb, 1),            # ausländischer Hund → MUSS enthalten sein
        reg(dog_a1, pa, 1, status=RegistrationStatus.CANCELLED),  # storniert → raus
    ])
    db.session.commit()
    return {"event_id": event.id, "admin": admin.id,
            "foreign_admin": foreign_admin.id, "superadmin": superadmin.id}


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _get_rows(client, event_id):
    resp = client.get(f"/club/events/{event_id}/tierschutzliste/csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.content_type
    assert f"teilnehmerliste_tierschutz_{event_id}.csv" in resp.headers["Content-Disposition"]
    raw = resp.data
    assert raw[:3] == b"\xef\xbb\xbf"   # utf-8-sig BOM (Excel-freundlich)
    text = raw.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    all_rows = list(reader)
    return all_rows[0], [dict(zip(all_rows[0], r)) for r in all_rows[1:]]


def test_tierschutzliste_content(app):
    ids = _seed(app)
    client = app.test_client()
    _login(client, ids["admin"])
    header, rows = _get_rows(client, ids["event_id"])

    assert header[:6] == ["Nachname", "Vorname", "Adresse", "PLZ", "Ort", "Nationalität"]
    # 3 Hunde-Zeilen: Fido (dedup trotz 2 Läufen), Oldie-Rex, Gaston. Storniert raus.
    assert len(rows) == 3

    by_chip = {r["Mikrochipnummer"]: r for r in rows}
    assert set(by_chip) == {"111111111111111", "222222222222222", "333333333333333"}

    # Person A: Adresse + Nationalität als Klarname, Anzahl Hunde = 2.
    fido = by_chip["111111111111111"]
    assert fido["Nachname"] == "Zumstein" and fido["Vorname"] == "Anna"
    assert fido["Adresse"] == "Dorfstrasse 1" and fido["PLZ"] == "3000" and fido["Ort"] == "Bern"
    assert fido["Nationalität"] == "Deutschland"   # GER → Klarname
    assert fido["Anzahl Hunde"] == "2"
    assert by_chip["222222222222222"]["Anzahl Hunde"] == "2"   # Oldie zählt mit

    # Oldie IST enthalten (anders als Lizenzcheck).
    assert by_chip["222222222222222"]["Hundename"] == "Oldie-Rex"
    # Ausländischer Hund IST enthalten; Nationalität leer wenn nicht gesetzt.
    gaston = by_chip["333333333333333"]
    assert gaston["Nachname"] == "Alder" and gaston["Anzahl Hunde"] == "1"
    assert gaston["Nationalität"] == ""
    assert gaston["Lizenznummer"] == "FRA-99"


def test_superadmin_may_access(app):
    ids = _seed(app)
    client = app.test_client()
    _login(client, ids["superadmin"])
    resp = client.get(f"/club/events/{ids['event_id']}/tierschutzliste/csv")
    assert resp.status_code == 200


def test_foreign_club_admin_forbidden(app):
    ids = _seed(app)
    client = app.test_client()
    _login(client, ids["foreign_admin"])
    resp = client.get(f"/club/events/{ids['event_id']}/tierschutzliste/csv")
    assert resp.status_code == 403


def test_requires_login(app):
    ids = _seed(app)
    client = app.test_client()
    resp = client.get(f"/club/events/{ids['event_id']}/tierschutzliste/csv")
    assert resp.status_code in (302, 401)   # login_required → redirect/deny

"""
Tests für die Veranstalter-Teilnehmererfassung:
  - LIZ-Abfrage (registration_lookup)
  - Teilnehmer hinzufügen (registration_add) — Hund finden oder neu anlegen,
    Hundeführer anlegen, Registrierung bestätigt erstellen.
"""
from datetime import datetime

from app.extensions import db
from app import models as M


def _seed():
    club = M.Club(vereinsnummer="V1", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(name="Event", organiser_club_id=club.id,
                    allows_bitches_in_season=True)
    db.session.add(event)
    db.session.commit()
    return event.id, admin.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_add_new_participant_creates_dog_person_registration(app):
    with app.app_context():
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "123456",
            "dog_name": "Rex",
            "category": "L",
            "class_level": "3",
            "handler_first_name": "Max",
            "handler_last_name": "Muster",
            "club_name": "AC Muster",
            "is_in_season": "on",
            "microchip": "756000000000010",
        })
        assert resp.status_code == 302

        dog = db.session.execute(
            db.select(M.Dog).filter_by(license_no="123456")
        ).scalar_one()
        assert dog.name == "Rex"
        assert dog.license_kind == M.LicenseKind.CH
        assert dog.category == "L"

        reg = db.session.execute(
            db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog.id)
        ).scalar_one()
        assert reg.status == M.RegistrationStatus.CONFIRMED
        assert reg.category_code == "Large"
        assert reg.class_level == 3
        assert reg.club_name == "AC Muster"
        assert reg.is_in_season is True
        assert reg.handler is not None
        assert reg.handler.last_name == "Muster"


def test_add_existing_dog_reuses_and_lookup_prefills(app):
    with app.app_context():
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)

        dog = M.Dog(name="Bella", license_no="777", license_kind=M.LicenseKind.CH,
                    category="M", class_level=2, microchip="756000000000777")
        person = M.Person(first_name="Hans", last_name="Meier")
        db.session.add_all([dog, person])
        db.session.flush()
        db.session.add(M.DogOwner(dog_id=dog.id, person_id=person.id, role=M.DogOwnerRole.HANDLER))
        db.session.commit()
        dog_id = dog.id

        # Lookup findet den Hund und liefert Prefill-Daten (inkl. HF-Name getrennt)
        resp = client.get(f"/club/events/{event_id}/registrations/lookup?license_no=777")
        data = resp.get_json()
        assert data["found"] is True
        assert data["dog_name"] == "Bella"
        assert data["category"] == "M"
        assert data["class_level"] == 2
        assert data["handler_first_name"] == "Hans"
        assert data["handler_last_name"] == "Meier"
        assert data["already_registered"] is False

        # Hinzufügen verwendet den bestehenden Hund (kein zweiter Hund)
        client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "777", "category": "M", "class_level": "2",
        })
        dogs = db.session.execute(
            db.select(M.Dog).filter_by(license_no="777")
        ).scalars().all()
        assert len(dogs) == 1
        reg = db.session.execute(
            db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog_id)
        ).scalar_one()
        assert reg.status == M.RegistrationStatus.CONFIRMED

        # Lookup meldet jetzt "bereits angemeldet"
        resp = client.get(f"/club/events/{event_id}/registrations/lookup?license_no=777")
        assert resp.get_json()["already_registered"] is True


def test_add_duplicate_does_not_create_second_registration(app):
    with app.app_context():
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)

        payload = {"license_no": "555", "dog_name": "Fido",
                   "category": "S", "class_level": "1", "microchip": "756000000000555"}
        client.post(f"/club/events/{event_id}/registrations/add", data=payload)
        client.post(f"/club/events/{event_id}/registrations/add", data=payload)

        regs = db.session.execute(
            db.select(M.Registration).join(M.Dog)
            .filter(M.Dog.license_no == "555")
        ).scalars().all()
        assert len(regs) == 1


# --- Auto-Startnummer beim Nachmelden (Wunsch Chris 2026-11-27) --------------

def test_add_assigns_next_start_number_when_already_generated(app):
    """Hat das Event schon Startnummern, bekommt der Nachzügler die erste freie
    im Kategorie-Band (hier: 3301 belegt → 3302)."""
    with app.app_context():
        event_id, admin_id = _seed()
        event = db.session.get(M.Event, event_id)
        event.start_numbers_generated_at = datetime.utcnow()
        event.startnumber_schema = '{"Large-3": 3301}'
        dog0 = M.Dog(name="Alt", license_no="3001", license_kind=M.LicenseKind.CH,
                     category="L", class_level=3)
        db.session.add(dog0)
        db.session.flush()
        db.session.add(M.Registration(
            event_id=event_id, dog_id=dog0.id, category_code="Large",
            class_level=3, status=M.RegistrationStatus.CONFIRMED, start_number=3301))
        db.session.commit()

        client = app.test_client()
        _login(client, admin_id)
        client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "3002", "dog_name": "Neu", "category": "L", "class_level": "3",
            "microchip": "756000000003002",
        })
        dog = db.session.execute(
            db.select(M.Dog).filter_by(license_no="3002")
        ).scalar_one()
        reg = db.session.execute(
            db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog.id)
        ).scalar_one()
        assert reg.start_number == 3302


def test_add_leaves_start_number_none_when_not_generated(app):
    """Ohne vorherige Startnummern-Vergabe bleibt start_number None (die reguläre
    Bulk-Vergabe erzeugt sie später mit)."""
    with app.app_context():
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)
        client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "4001", "dog_name": "Ohne", "category": "S", "class_level": "1",
            "microchip": "756000000004001",
        })
        reg = db.session.execute(
            db.select(M.Registration).join(M.Dog).filter(M.Dog.license_no == "4001")
        ).scalar_one()
        assert reg.start_number is None


# --- Auto-Verein: zuletzt gemeldeter Verein zur Lizenznummer -----------------

def test_lookup_and_add_adopt_last_club(app):
    """Lookup schlägt den zuletzt gemeldeten Verein vor (Nummer + Name); ein Add
    ohne Vereinsangabe übernimmt ihn."""
    with app.app_context():
        event_id, admin_id = _seed()
        home_club = M.Club(vereinsnummer="999", name="Heimverein")
        dog = M.Dog(name="Kira", license_no="8080", license_kind=M.LicenseKind.CH,
                    category="L", class_level=3, microchip="756000000008080")
        prior_event = M.Event(name="Vorjahr", organiser_club_id=None)
        db.session.add_all([home_club, dog, prior_event])
        db.session.flush()
        db.session.add(M.Registration(
            event_id=prior_event.id, dog_id=dog.id, category_code="Large",
            class_level=3, status=M.RegistrationStatus.CONFIRMED, club_name="999"))
        db.session.commit()
        dog_id = dog.id

        client = app.test_client()
        _login(client, admin_id)
        data = client.get(
            f"/club/events/{event_id}/registrations/lookup?license_no=8080"
        ).get_json()
        assert data["club_name"] == "999"
        assert data["club_display"] == "Heimverein"

        client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "8080", "category": "L", "class_level": "3",
        })
        reg = db.session.execute(
            db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog_id)
        ).scalar_one()
        assert reg.club_name == "999"


def test_add_keeps_explicit_club_over_history(app):
    """Gibt der Veranstalter einen Verein an, gewinnt dieser gegen die Historie."""
    with app.app_context():
        event_id, admin_id = _seed()
        dog = M.Dog(name="Rex", license_no="8081", license_kind=M.LicenseKind.CH,
                    category="M", class_level=2, microchip="756000000008081")
        prior_event = M.Event(name="Vorjahr2", organiser_club_id=None)
        db.session.add_all([dog, prior_event])
        db.session.flush()
        db.session.add(M.Registration(
            event_id=prior_event.id, dog_id=dog.id, category_code="Medium",
            class_level=2, status=M.RegistrationStatus.CONFIRMED, club_name="111"))
        db.session.commit()
        dog_id = dog.id

        client = app.test_client()
        _login(client, admin_id)
        client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "8081", "category": "M", "class_level": "2", "club_name": "222",
        })
        reg = db.session.execute(
            db.select(M.Registration).filter_by(event_id=event_id, dog_id=dog_id)
        ).scalar_one()
        assert reg.club_name == "222"


def test_lookup_unknown_license_returns_not_found(app):
    with app.app_context():
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)
        resp = client.get(f"/club/events/{event_id}/registrations/lookup?license_no=999999")
        assert resp.get_json()["found"] is False


def test_add_rejects_invalid_category(app):
    with app.app_context():
        event_id, admin_id = _seed()
        client = app.test_client()
        _login(client, admin_id)
        client.post(f"/club/events/{event_id}/registrations/add", data={
            "license_no": "222", "dog_name": "X", "category": "Z", "class_level": "1",
        })
        count = db.session.execute(
            db.select(db.func.count()).select_from(M.Registration)
        ).scalar()
        assert count == 0


def _seed_registration(event_id, category="M", class_level=2):
    dog = M.Dog(name="Bello", license_no="4242", license_kind=M.LicenseKind.CH,
                category=category, class_level=class_level)
    db.session.add(dog)
    db.session.flush()
    reg = M.Registration(event_id=event_id, dog_id=dog.id,
                         category_code="Medium", class_level=class_level,
                         status=M.RegistrationStatus.CONFIRMED)
    db.session.add(reg)
    db.session.commit()
    return reg.id, dog.id


def test_organiser_set_class_updates_only_registration(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id, dog_id = _seed_registration(event_id)
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/registrations/{reg_id}/class", data={
            "category": "L", "class_level": "3",
        })
        assert resp.status_code == 302

        reg = db.session.get(M.Registration, reg_id)
        assert reg.category_code == "Large"
        assert reg.class_level == 3
        # Stammdaten des Hundes bleiben unberührt, solange update_dog fehlt
        dog = db.session.get(M.Dog, dog_id)
        assert dog.category == "M"
        assert dog.class_level == 2


def test_organiser_set_class_can_update_dog_master(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id, dog_id = _seed_registration(event_id)
        client = app.test_client()
        _login(client, admin_id)

        client.post(f"/club/registrations/{reg_id}/class", data={
            "category": "S", "class_level": "1", "update_dog": "on",
        })
        reg = db.session.get(M.Registration, reg_id)
        dog = db.session.get(M.Dog, dog_id)
        assert reg.category_code == "Small" and reg.class_level == 1
        assert dog.category == "S" and dog.class_level == 1


def test_organiser_set_class_rejects_invalid(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id, _ = _seed_registration(event_id)
        client = app.test_client()
        _login(client, admin_id)

        client.post(f"/club/registrations/{reg_id}/class", data={
            "category": "Z", "class_level": "9",
        })
        reg = db.session.get(M.Registration, reg_id)
        assert reg.category_code == "Medium" and reg.class_level == 2


def _seed_registration_with_handler(event_id):
    person = M.Person(first_name="Hans", last_name="Meier")
    dog = M.Dog(name="Rocky", license_no="5151", license_kind=M.LicenseKind.CH,
                category="L", class_level=3)
    db.session.add_all([person, dog])
    db.session.flush()
    reg = M.Registration(event_id=event_id, dog_id=dog.id, handler_id=person.id,
                         category_code="Large", class_level=3,
                         status=M.RegistrationStatus.CONFIRMED)
    db.session.add(reg)
    db.session.commit()
    return reg.id, dog.id, person.id


def test_rename_updates_dog_and_handler(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id, dog_id, person_id = _seed_registration_with_handler(event_id)
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/registrations/{reg_id}/rename", data={
            "dog_name": "Rocky II",
            "handler_first_name": "Johann",
            "handler_last_name": "Meyer",
        })
        assert resp.status_code == 302
        assert db.session.get(M.Dog, dog_id).name == "Rocky II"
        person = db.session.get(M.Person, person_id)
        assert person.first_name == "Johann"
        assert person.last_name == "Meyer"
        # Startnummer/Anmeldung unberührt
        reg = db.session.get(M.Registration, reg_id)
        assert reg.status == M.RegistrationStatus.CONFIRMED


def test_rename_without_handler_only_dog(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id, dog_id = _seed_registration(event_id)  # ohne handler
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/registrations/{reg_id}/rename", data={
            "dog_name": "Bello II",
            "handler_first_name": "Egal",
            "handler_last_name": "Egal",
        })
        assert resp.status_code == 302
        assert db.session.get(M.Dog, dog_id).name == "Bello II"


def test_rename_denied_for_foreign_club(app):
    with app.app_context():
        event_id, _ = _seed()
        reg_id, dog_id, _p = _seed_registration_with_handler(event_id)
        other_club = M.Club(vereinsnummer="V2", name="Other")
        db.session.add(other_club)
        db.session.flush()
        other = M.User(email="other2@test.ch", role="club_admin", club_id=other_club.id)
        db.session.add(other)
        db.session.commit()
        client = app.test_client()
        _login(client, other.id)

        resp = client.post(f"/club/registrations/{reg_id}/rename", data={
            "dog_name": "Hacked",
        })
        assert resp.status_code == 403
        assert db.session.get(M.Dog, dog_id).name == "Rocky"


def test_change_handler_to_existing_person_does_not_touch_other_registrations(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg1_id, _dog1_id, corinne_id = _seed_registration_with_handler(event_id)
        # Corinnes zweiter Hund (gleicher Handler)
        dog2 = M.Dog(name="Fiona", license_no="5152", license_kind=M.LicenseKind.CH,
                     category="L", class_level=3)
        db.session.add(dog2)
        db.session.flush()
        reg2 = M.Registration(event_id=event_id, dog_id=dog2.id, handler_id=corinne_id,
                              category_code="Large", class_level=3,
                              status=M.RegistrationStatus.CONFIRMED)
        db.session.add(reg2)
        # Chloé mit eigenem Hund im selben Event
        chloe = M.Person(first_name="Chloe", last_name="Boeuf")
        dog3 = M.Dog(name="Luna", license_no="5153", license_kind=M.LicenseKind.CH,
                     category="L", class_level=3)
        db.session.add_all([chloe, dog3])
        db.session.flush()
        reg3 = M.Registration(event_id=event_id, dog_id=dog3.id, handler_id=chloe.id,
                              category_code="Large", class_level=3,
                              status=M.RegistrationStatus.CONFIRMED)
        db.session.add(reg3)
        db.session.commit()
        reg2_id = reg2.id

        client = app.test_client()
        _login(client, admin_id)

        # Einen der 2 Hunde von Corinne (reg2) an Chloe umhängen
        resp = client.post(f"/club/registrations/{reg2_id}/change_handler", data={
            "existing_handler_id": str(chloe.id),
        })
        assert resp.status_code == 302

        reg1 = db.session.get(M.Registration, reg1_id)
        reg2_after = db.session.get(M.Registration, reg2_id)
        assert reg1.handler_id == corinne_id        # Corinnes anderer Hund unberührt
        assert reg2_after.handler_id == chloe.id     # nur dieser Hund gewechselt
        # Stammdaten unberührt
        assert db.session.get(M.Person, corinne_id).first_name == "Hans"


def test_change_handler_creates_new_person_when_not_found(app):
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id, dog_id, person_id = _seed_registration_with_handler(event_id)
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/registrations/{reg_id}/change_handler", data={
            "new_handler_first_name": "Neu",
            "new_handler_last_name": "Person",
        })
        assert resp.status_code == 302

        reg = db.session.get(M.Registration, reg_id)
        new_person = db.session.get(M.Person, reg.handler_id)
        assert new_person.id != person_id
        assert new_person.first_name == "Neu"
        assert new_person.last_name == "Person"


def test_change_handler_denied_for_foreign_club(app):
    with app.app_context():
        event_id, _ = _seed()
        reg_id, _dog_id, person_id = _seed_registration_with_handler(event_id)
        other_club = M.Club(vereinsnummer="V3", name="Other2")
        db.session.add(other_club)
        db.session.flush()
        other = M.User(email="other3@test.ch", role="club_admin", club_id=other_club.id)
        db.session.add(other)
        db.session.commit()
        client = app.test_client()
        _login(client, other.id)

        resp = client.post(f"/club/registrations/{reg_id}/change_handler", data={
            "new_handler_first_name": "Hacked",
            "new_handler_last_name": "Person",
        })
        assert resp.status_code == 403
        assert db.session.get(M.Registration, reg_id).handler_id == person_id


def test_organiser_set_class_denied_for_foreign_club(app):
    with app.app_context():
        event_id, _ = _seed()
        reg_id, _dog = _seed_registration(event_id)
        # Veranstalter eines anderen Vereins darf nicht ändern
        other_club = M.Club(vereinsnummer="V2", name="Other")
        db.session.add(other_club)
        db.session.flush()
        other = M.User(email="other@test.ch", role="club_admin", club_id=other_club.id)
        db.session.add(other)
        db.session.commit()
        client = app.test_client()
        _login(client, other.id)

        resp = client.post(f"/club/registrations/{reg_id}/class", data={
            "category": "L", "class_level": "3",
        })
        assert resp.status_code == 403
        reg = db.session.get(M.Registration, reg_id)
        assert reg.category_code == "Medium"


# --- Stornierte Anmeldung wieder einfügen (Wunsch Chris 2026-11-27) -----------

def _make_reg(event_id, license_no, start_number=None,
              status=M.RegistrationStatus.CANCELLED, category_code="Large", class_level=3):
    dog = M.Dog(name="D" + license_no, license_no=license_no,
                license_kind=M.LicenseKind.CH, category="L", class_level=class_level)
    db.session.add(dog)
    db.session.flush()
    reg = M.Registration(event_id=event_id, dog_id=dog.id, category_code=category_code,
                         class_level=class_level, status=status, start_number=start_number)
    db.session.add(reg)
    db.session.commit()
    return reg.id


def test_reactivate_restores_stored_start_number(app):
    """Wieder einfügen → CONFIRMED und die beim Stornieren erhaltene Startnummer
    kommt zurück."""
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id = _make_reg(event_id, "6001", start_number=1305)
        client = app.test_client()
        _login(client, admin_id)
        resp = client.post(f"/club/registrations/{reg_id}/reactivate")
        assert resp.status_code == 302
        reg = db.session.get(M.Registration, reg_id)
        assert reg.status == M.RegistrationStatus.CONFIRMED
        assert reg.start_number == 1305


def test_reactivate_reassigns_when_number_taken(app):
    """Ist die alte Nummer inzwischen von einer aktiven Anmeldung belegt, gibt es
    die erste freie nach Schema statt eines Duplikats."""
    with app.app_context():
        event_id, admin_id = _seed()
        event = db.session.get(M.Event, event_id)
        event.start_numbers_generated_at = datetime.utcnow()
        event.startnumber_schema = '{"Large-3": 1301}'
        _make_reg(event_id, "6002", start_number=1301, status=M.RegistrationStatus.CONFIRMED)
        reg_id = _make_reg(event_id, "6003", start_number=1301)
        client = app.test_client()
        _login(client, admin_id)
        client.post(f"/club/registrations/{reg_id}/reactivate")
        reg = db.session.get(M.Registration, reg_id)
        assert reg.status == M.RegistrationStatus.CONFIRMED
        assert reg.start_number == 1302  # erste freie, kein Duplikat 1301


def test_reactivate_rejects_non_cancelled(app):
    """Nur stornierte Anmeldungen lassen sich wieder einfügen — sonst keine Änderung."""
    with app.app_context():
        event_id, admin_id = _seed()
        reg_id = _make_reg(event_id, "6004", start_number=1307,
                           status=M.RegistrationStatus.CONFIRMED)
        client = app.test_client()
        _login(client, admin_id)
        resp = client.post(f"/club/registrations/{reg_id}/reactivate")
        assert resp.status_code == 302
        reg = db.session.get(M.Registration, reg_id)
        assert reg.status == M.RegistrationStatus.CONFIRMED
        assert reg.start_number == 1307

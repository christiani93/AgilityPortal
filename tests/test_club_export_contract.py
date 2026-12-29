"""
Kontrakt-Test für den PRODUKTIV genutzten Event-Export Portal→AgilitySoftware:
die im Veranstalter-UI verlinkte Route ``club.event_export_zip``
(/club/events/<id>/export.zip).

Hintergrund: Es gibt im Portal ZWEI eventexport.v1-Erzeuger mit bewusst
unterschiedlichen Schemata für zwei verschiedene Konsumenten —
``exchange_service.build_event_export_zip`` (external_id-basiert, Portal↔Portal-
Round-Trip, bereits von test_exchange_endpoints.py abgedeckt) und diese
club-Route (license_no-basiert, der echte Weg in die AgilitySoftware).

Felder, die die AgilitySoftware liest, aber nur im exchange_service-Pfad ergänzt
wurden, sind schon einmal still durchgerutscht (breed 0/104, Vereinsnummer 0/84
beim echten Jump-Into-Fall-Import). Dieser Test nagelt den Portal→Software-
Kontrakt auf der echten Route fest, damit genau das nicht wieder passiert.
"""
import io
import json
import zipfile

from app.extensions import db
from app import models as M


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _seed_event():
    club = M.Club(vereinsnummer="1234", name="Hundesportverein Musterhausen")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()

    event = M.Event(name="Kontrakt-Test", organiser_club_id=club.id)
    db.session.add(event)
    db.session.flush()

    dog = M.Dog(
        name="Rex",
        license_no="20001",
        license_kind=M.LicenseKind.CH,
        breed="Border Collie",
    )
    person = M.Person(first_name="Max", last_name="Muster")
    # Franz. Zusatzfelder (CNEAC-Formular) — pro Teilnehmer gesetzt.
    dog.fapac_no = "D-12345"
    dog.sex = "M"
    dog.microchip = "276098100123456"
    person.fr_license_no = "L-98765"
    person.fr_club = "CC Lyon"
    person.fr_regionale = "Rhône-Alpes"
    db.session.add_all([dog, person])
    db.session.flush()

    reg = M.Registration(
        event_id=event.id,
        dog_id=dog.id,
        handler_id=person.id,
        status=M.RegistrationStatus.CONFIRMED,
        class_level=1,
        category_code="Large",
        club_name="1234",  # Roh-Vereinsnummer (wie AOA-Import sie ablegt)
    )
    db.session.add(reg)
    db.session.commit()
    return event.id, admin.id


def test_club_export_includes_breed_and_club_name(app):
    """Der echte Export MUSS breed (entities.dogs) + club_name (registrations)
    enthalten — sonst fehlen Rasse und Vereinsnummer beim Software-Import."""
    with app.app_context():
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        # ?force=1: diese Tests prüfen den Export-PAYLOAD, nicht das Vorbereiten-
        # Gate (das hat eigene Tests) → Gate per Superadmin-Override umgehen.
        resp = client.get(f"/club/events/{event_id}/export.zip?force=1")
        assert resp.status_code == 200

        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            entities = json.loads(zf.read("entities.json"))
            registrations = json.loads(zf.read("registrations.json"))["registrations"]

        # breed: die Software liest sie ausschliesslich aus entities.dogs[].breed
        assert entities["dogs"], "entities.dogs darf nicht leer sein"
        for dog in entities["dogs"]:
            assert "breed" in dog, "entities.dogs[] ohne 'breed' — Kontrakt verletzt"
        assert any(d["breed"] == "Border Collie" for d in entities["dogs"])

        # club_name: die Software liest sie je Registration (→ Vereinsnummer)
        assert registrations, "registrations darf nicht leer sein"
        for reg in registrations:
            assert "club_name" in reg, "registrations[] ohne 'club_name' — Kontrakt verletzt"
        assert all(r["club_name"] == "1234" for r in registrations)


def test_club_export_includes_french_extra_fields(app):
    """Franz. Zusatzfelder (FAPAC/Sexe am Hund, fr_licence/fr_club/fr_regionale
    am Laeufer) MUESSEN im Export landen, sonst bleiben sie beim CNEAC-Formular
    in der Software leer."""
    with app.app_context():
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        # ?force=1: diese Tests prüfen den Export-PAYLOAD, nicht das Vorbereiten-
        # Gate (das hat eigene Tests) → Gate per Superadmin-Override umgehen.
        resp = client.get(f"/club/events/{event_id}/export.zip?force=1")
        assert resp.status_code == 200

        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            entities = json.loads(zf.read("entities.json"))

        dog = entities["dogs"][0]
        assert dog["fapac"] == "D-12345"
        assert dog["sexe"] == "M"
        assert dog["chip"] == "276098100123456"
        handler = entities["handlers"][0]
        assert handler["fr_licence"] == "L-98765"
        assert handler["fr_club"] == "CC Lyon"
        assert handler["fr_regionale"] == "Rhône-Alpes"


def test_club_export_mixed_run_emits_empty_strings(app):
    """Gemischter Lauf (EventRun category/class_level NULL) MUSS in runs.json als
    leere Strings erscheinen — nicht als "None"/null, sonst verschluckt sich der
    Software-Import am Laufschlüssel."""
    with app.app_context():
        event_id, admin_id = _seed_event()
        db.session.add(M.EventRun(event_id=event_id, run_type="open",
                                  category=None, class_level=None))
        db.session.commit()

        client = app.test_client()
        _login(client, admin_id)

        # ?force=1: diese Tests prüfen den Export-PAYLOAD, nicht das Vorbereiten-
        # Gate (das hat eigene Tests) → Gate per Superadmin-Override umgehen.
        resp = client.get(f"/club/events/{event_id}/export.zip?force=1")
        assert resp.status_code == 200

        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            runs = json.loads(zf.read("runs.json"))["runs"]

        mixed = [r for r in runs if r["discipline"] == "Open"]
        assert mixed, "Gemischter Lauf fehlt in runs.json"
        assert mixed[0]["category_code"] == ""
        assert mixed[0]["class_level"] == ""


def test_club_export_per_category_open_run_carries_name(app):
    """Open Best of Day pro Kategorie (category gesetzt, Klasse NULL, Zusatztext):
    runs.json MUSS category_code als Vollname, class_level="" und den fertigen
    display_name + label_suffix liefern, damit die Software den Lauf anlegen und
    im Zeitplan/Ablaufplan korrekt benennen kann. Der Zeitplan-Block MUSS seinen
    Titel mitgeben (sonst generiert die Software ohne Zusatztext)."""
    with app.app_context():
        event_id, admin_id = _seed_event()
        db.session.add(M.EventRun(event_id=event_id, run_type="open",
                                  category="L", class_level=None,
                                  label_suffix="Januarloch"))
        db.session.add(M.ScheduleBlock(
            event_id=event_id, ring="Ring 1", block_type="run",
            discipline="open", category_code="Large", class_level=None,
            title="Januarloch Open Large alle Klassen"))
        db.session.commit()

        client = app.test_client()
        _login(client, admin_id)

        resp = client.get(f"/club/events/{event_id}/export.zip?force=1")
        assert resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            runs = json.loads(zf.read("runs.json"))["runs"]
            schedule = json.loads(zf.read("schedule.json"))

        run = next(r for r in runs if r["discipline"] == "Open")
        assert run["category_code"] == "Large"
        assert run["class_level"] == ""
        assert run["label_suffix"] == "Januarloch"
        assert run["display_name"] == "Januarloch Open Large alle Klassen"

        run_blocks = [b for b in schedule["blocks"] if b.get("block_type") == "run"]
        assert any(b.get("title") == "Januarloch Open Large alle Klassen"
                   for b in run_blocks)


def test_club_export_includes_grossring_rings(app):
    """Grossring-Markierung (2026-10-29) MUSS im schedule.json landen, normiert
    auf Ring-Nummern wie ring_start_times — sonst zeigt die Software die
    Grossring-Markierung nicht an (rein visuell, keine Berechnung)."""
    with app.app_context():
        event_id, admin_id = _seed_event()
        event = db.session.get(M.Event, event_id)
        event.ring_count = 3
        event.grossring_rings = json.dumps(["Ring 3"])
        db.session.commit()

        client = app.test_client()
        _login(client, admin_id)

        # ?force=1: diese Tests prüfen den Export-PAYLOAD, nicht das Vorbereiten-
        # Gate (das hat eigene Tests) → Gate per Superadmin-Override umgehen.
        resp = client.get(f"/club/events/{event_id}/export.zip?force=1")
        assert resp.status_code == 200

        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            schedule = json.loads(zf.read("schedule.json"))

        assert schedule.get("grossring_rings") == ["3"]

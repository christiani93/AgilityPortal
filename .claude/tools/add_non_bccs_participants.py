"""Ergaenzt den DEV-Testanlass (Event-ID 4) um NICHT-BCCS-SM-Teilnehmer in
denselben Kategorien/Klassen -- damit der bccs_sm-Per-Entry-Filter (siehe
bccs_sm_qualification._build_sm_predicate in AgilitySoftware) etwas zu tun hat:
sobald IRGENDEIN Entry das Feld bccs_sm traegt, zaehlen nur die markierten
Hunde fuer Quote/Klassierung -- die anderen laufen im selben offenen Turnier
mit, werden aber rausgefiltert.
NUR gegen agilityportal_dev gedacht - NICHT gegen Prod.
"""
from datetime import datetime

from wsgi import app
from app import db
from app.models import Event, Dog, Person, Registration, LicenseKind, RegistrationStatus

EVENT_ID = 4

NON_SM_DOGS = [
    # (dog_name, handler_first, handler_last, breed, category, class_level)
    ("Shadow-X", "Noah",  "Fischer",  "Malinois",            "Large", 3),
    ("Blitz",    "Olivia","Schmid",   "Groenendael",         "Large", 3),
    ("Flash",    "Paul",  "Gerber",   "Border Collie (kein SHSB)", "Large", 1),
    ("Ember",    "Quinn", "Lanz",     "Malinois",            "Large", 2),
    ("Turbo",    "Rico",  "Zimmermann","Groenendael",        "Intermediate", 3),
    ("Whisk",    "Sina",  "Suter",    "Border Collie (kein SHSB)", "Intermediate", 3),
]

RUN_TAG = datetime.utcnow().strftime("%H%M%S")

with app.app_context():
    assert "agilityportal_dev" in str(db.engine.url), f"Sicherheitsstop: DB ist nicht agilityportal_dev ({db.engine.url})"
    event = db.session.get(Event, EVENT_ID)
    assert event is not None and event.is_test, f"Event {EVENT_ID} nicht gefunden oder nicht als Test markiert -- abgebrochen."

    for i, (dog_name, first, last, breed, cat, cls) in enumerate(NON_SM_DOGS, start=1):
        person = Person(
            first_name=first, last_name=last,
            email=f"{first.lower()}.{last.lower()}.{RUN_TAG}@devtest.local",
        )
        db.session.add(person)
        db.session.flush()

        dog = Dog(
            name=dog_name,
            license_no=f"8{RUN_TAG}{i:02d}",  # CH-Lizenzen: nur Ziffern
            license_kind=LicenseKind.CH,
            breed=breed,
            category=cat[0],
            class_level=cls,
        )
        db.session.add(dog)
        db.session.flush()

        db.session.add(Registration(
            event_id=event.id,
            dog_id=dog.id,
            handler_id=person.id,
            club_name="DEV-Testverein",
            status=RegistrationStatus.CONFIRMED,
            class_level=cls,
            category_code=cat,
            bccs_sm=False,
        ))

    db.session.commit()
    print(f"Event-ID: {event.id}  Name: {event.name}")
    print(f"Neue Nicht-BCCS-Registrierungen: {len(NON_SM_DOGS)}")

"""Einmal-Skript: legt einen Testanlass (BCCS-SM) in der lokalen DEV-DB an.
NUR gegen agilityportal_dev gedacht (DATABASE_URL in .env) - NICHT gegen Prod.
"""
from datetime import datetime, timedelta

from wsgi import app
from app import db
from app.models import Event, Dog, Person, Registration, LicenseKind, RegistrationStatus

RUN_TAG = datetime.utcnow().strftime("%H%M%S")

DOGS = [
    # (dog_name, handler_first, handler_last, category, class_level)
    ("Fly",    "Anna",  "Meier",   "Large", 3),
    ("Zoom",   "Bea",   "Huber",   "Large", 3),
    ("Dash",   "Cara",  "Weber",   "Large", 3),
    ("Rex",    "Dora",  "Keller",  "Large", 3),
    ("Nova",   "Eva",   "Baumann", "Large", 3),
    ("Max",    "Finn",  "Steiner", "Large", 1),
    ("Luna",   "Gina",  "Frei",    "Large", 1),
    ("Kira",   "Hugo",  "Graf",    "Large", 2),
    ("Milo",   "Ines",  "Brunner", "Large", 2),
    ("Shadow", "Jan",   "Moser",   "Intermediate", 3),
    ("Pixel",  "Kim",   "Vogel",   "Intermediate", 3),
    ("Echo",   "Lea",   "Wyss",    "Intermediate", 3),
]

with app.app_context():
    assert "agilityportal_dev" in str(db.engine.url), f"Sicherheitsstop: DB ist nicht agilityportal_dev ({db.engine.url})"
    starts = datetime.utcnow() + timedelta(days=7)
    event = Event(
        name=f"Testanlass DEV BCCS-SM {RUN_TAG}",
        location="Testgelaende DEV",
        starts_at=starts,
        ends_at=starts,
        type="bccs_sm",
        status="open",
        is_test=True,
        ring_count=1,
    )
    db.session.add(event)
    db.session.flush()

    for i, (dog_name, first, last, cat, cls) in enumerate(DOGS, start=1):
        person = Person(
            first_name=first, last_name=last,
            email=f"{first.lower()}.{last.lower()}.{RUN_TAG}@devtest.local",
        )
        db.session.add(person)
        db.session.flush()

        dog = Dog(
            name=dog_name,
            license_no=f"9{RUN_TAG}{i:02d}",  # CH-Lizenzen: nur Ziffern
            license_kind=LicenseKind.CH,
            breed="Border Collie",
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
            bccs_sm=True,
        ))

    db.session.commit()
    print(f"Event-ID: {event.id}  Name: {event.name}")
    print(f"Registrierungen: {len(DOGS)}")

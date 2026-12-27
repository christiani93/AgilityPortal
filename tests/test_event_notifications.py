"""Tests für Event-Benachrichtigungen: Empfängerfilter + Job-Pause."""

from datetime import datetime

from app.models import (Club, Event, Person, Dog, LicenseKind,
                        Registration, RegistrationStatus)
from app.services.email_service import BulkEmailJob


def _person(db, first, email):
    p = Person(first_name=first, last_name="Test", email=email)
    db.session.add(p)
    db.session.flush()
    return p


def _dog(db, lic):
    # CH-Lizenznummern müssen rein numerisch sein (Model-Validator).
    d = Dog(name="Hund" + lic, license_no=lic, license_kind=LicenseKind.CH)
    db.session.add(d)
    db.session.flush()
    return d


def _reg(db, event, person, dog, status):
    r = Registration(event_id=event.id, dog_id=dog.id, handler_id=person.id,
                     category_code="Large", class_level=3, status=status)
    db.session.add(r)
    return r


def test_confirmed_recipients_only_confirmed_and_deduped(database):
    db = database
    club = Club(name="V", vereinsnummer="1")
    db.session.add(club); db.session.flush()
    event = Event(name="E", starts_at=datetime(2027, 3, 1), organiser_club_id=club.id)
    db.session.add(event); db.session.flush()

    a = _person(db, "Anna", "a@example.com")
    b = _person(db, "Bea", "b@example.com")
    c = _person(db, "Anna2", "a@example.com")   # gleiche E-Mail wie a → Dedup

    _reg(db, event, a, _dog(db, "1001"), RegistrationStatus.CONFIRMED)
    _reg(db, event, b, _dog(db, "1002"), RegistrationStatus.CONFIRMED)
    _reg(db, event, a, _dog(db, "1003"), RegistrationStatus.PENDING)     # nicht bestätigt
    _reg(db, event, b, _dog(db, "1004"), RegistrationStatus.CANCELLED)   # storniert
    _reg(db, event, c, _dog(db, "1005"), RegistrationStatus.CONFIRMED)   # Dup-Mail a@
    db.session.commit()

    from app.services.event_schedule_info import confirmed_recipients
    recs = confirmed_recipients(event)
    emails = sorted(r["email"].lower() for r in recs)
    assert emails == ["a@example.com", "b@example.com"]  # dedupliziert, nur bestätigt


def test_confirmed_recipients_excludes_other_events(database):
    db = database
    club = Club(name="V2", vereinsnummer="2")
    db.session.add(club); db.session.flush()
    e1 = Event(name="E1", starts_at=datetime(2027, 3, 1), organiser_club_id=club.id)
    e2 = Event(name="E2", starts_at=datetime(2027, 3, 2), organiser_club_id=club.id)
    db.session.add_all([e1, e2]); db.session.flush()
    p = _person(db, "X", "x@example.com")
    _reg(db, e2, p, _dog(db, "2001"), RegistrationStatus.CONFIRMED)  # anderes Event
    db.session.commit()

    from app.services.event_schedule_info import confirmed_recipients
    assert confirmed_recipients(e1) == []  # keine Empfänger aus Fremd-Event


def test_bulkjob_pause_sets_status():
    job = BulkEmailJob(total=10)
    job.record_sent()
    job.pause("Budget erschöpft")
    s = job.status
    assert s["paused"] is True
    assert s["done"] is True
    assert s["reason"] == "Budget erschöpft"
    assert s["sent"] == 1

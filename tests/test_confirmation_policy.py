"""Tests für die Bestätigungs-Policy (Veranstalter-Default + Event-Override)."""

from datetime import datetime

from app.models import (Club, Organiser, Event, ConfirmationPolicy,
                        RegistrationStatus, Dog, LicenseKind, Person, Registration)


def test_event_override_wins():
    ev = Event(confirmation_policy=ConfirmationPolicy.ON_PAYMENT)
    assert ev.effective_confirmation_policy == ConfirmationPolicy.ON_PAYMENT
    assert ev.requires_payment_confirmation is True


def test_inherit_from_linked_organiser():
    org = Organiser(default_confirmation_policy=ConfirmationPolicy.ON_PAYMENT)
    ev = Event(confirmation_policy=None)
    ev.organiser = org
    assert ev.effective_confirmation_policy == ConfirmationPolicy.ON_PAYMENT
    assert ev.requires_payment_confirmation is True


def test_fallback_auto_when_nothing_set():
    ev = Event(confirmation_policy=None)  # kein organiser, keine organiser_club_id
    assert ev.effective_confirmation_policy == ConfirmationPolicy.AUTO
    assert ev.requires_payment_confirmation is False


def test_fallback_to_club_default_organiser_via_legacy_club_id(database):
    club = Club(name="Testverein", vereinsnummer="9999")
    database.session.add(club)
    database.session.flush()
    database.session.add(Organiser(
        club_id=club.id, name="Testverein", slug="default",
        default_confirmation_policy=ConfirmationPolicy.ON_PAYMENT))
    database.session.commit()

    # Event trägt nur die Legacy-Spalte organiser_club_id (kein organiser_id) —
    # die Property muss den Default-Organiser des Clubs auflösen.
    ev = Event(name="E", starts_at=datetime(2027, 3, 1),
               organiser_club_id=club.id, confirmation_policy=None)
    assert ev.effective_confirmation_policy == ConfirmationPolicy.ON_PAYMENT


# ── AFTER_DEADLINE (Warteliste / Zuteilung nach Anmeldeschluss) ───────────────

def test_after_deadline_policy_defers_payment():
    ev = Event(confirmation_policy=ConfirmationPolicy.AFTER_DEADLINE)
    assert ev.effective_confirmation_policy == ConfirmationPolicy.AFTER_DEADLINE
    assert ev.defers_payment_until_deadline is True
    # AFTER_DEADLINE ist NICHT ON_PAYMENT:
    assert ev.requires_payment_confirmation is False


def test_after_deadline_inherits_from_organiser():
    org = Organiser(default_confirmation_policy=ConfirmationPolicy.AFTER_DEADLINE)
    ev = Event(confirmation_policy=None)
    ev.organiser = org
    assert ev.effective_confirmation_policy == ConfirmationPolicy.AFTER_DEADLINE
    assert ev.defers_payment_until_deadline is True


# ── Zahlungsfrist (Veranstalter-Default + Event-Override, analog zur Policy) ──

def test_payment_deadline_event_override_wins():
    ev = Event(payment_deadline_days=14)
    assert ev.effective_payment_deadline_days == 14


def test_payment_deadline_inherits_from_linked_organiser():
    org = Organiser(default_payment_deadline_days=21)
    ev = Event(payment_deadline_days=None)
    ev.organiser = org
    assert ev.effective_payment_deadline_days == 21


def test_payment_deadline_fallback_7_when_nothing_set():
    ev = Event(payment_deadline_days=None)  # kein organiser
    assert ev.effective_payment_deadline_days == 7


def test_payment_deadline_fallback_to_club_default_organiser(database):
    club = Club(name="Fristverein", vereinsnummer="8881")
    database.session.add(club)
    database.session.flush()
    database.session.add(Organiser(
        club_id=club.id, name="Fristverein", slug="default",
        default_confirmation_policy=ConfirmationPolicy.AFTER_DEADLINE,
        default_payment_deadline_days=10))
    database.session.commit()

    ev = Event(name="E", starts_at=datetime(2027, 3, 1),
               organiser_club_id=club.id, payment_deadline_days=None)
    assert ev.effective_payment_deadline_days == 10


def test_waitlist_status_exists():
    assert RegistrationStatus.WAITLIST.value == "WAITLIST"
    # Bestehende Status unberührt.
    assert {s.value for s in RegistrationStatus} == {
        "PENDING", "SUBMITTED", "CONFIRMED", "CANCELLED", "WAITLIST"}


def _org_with_bank(database, policy, n=0):
    club = Club(name="QR-Verein", vereinsnummer=f"777{n}")
    database.session.add(club)
    database.session.flush()
    org = Organiser(
        club_id=club.id, name="QR-Verein", slug="default",
        default_confirmation_policy=policy,
        payment_iban="CH9300762011623852957", payment_creditor_name="QR-Verein",
        payment_creditor_address="Musterstr. 1", payment_creditor_postal_code="3000",
        payment_creditor_city="Bern")
    database.session.add(org)
    database.session.flush()
    assert org.has_payment_qr is True
    ev = Event(name="QR-Event", starts_at=datetime(2027, 3, 1),
               organiser_id=org.id, entry_fee=30)
    dog = Dog(name="Rex", license_no=f"1234{n}", license_kind=LicenseKind.CH)
    handler = Person(first_name="Max", last_name="Muster", email=f"max{n}@test.ch")
    database.session.add_all([ev, dog, handler])
    database.session.flush()
    reg = Registration(event_id=ev.id, dog_id=dog.id, handler_id=handler.id,
                       status=RegistrationStatus.PENDING, class_level=1,
                       category_code="Large")
    database.session.add(reg)
    database.session.commit()
    return reg


def test_after_deadline_suppresses_qr(database, monkeypatch):
    """Eingangsbestätigung bei AFTER_DEADLINE erzeugt KEINEN QR, obwohl der
    Veranstalter Bankangaben hinterlegt hat. Gegenprobe: ON_PAYMENT → QR wird
    erzeugt. Nachweis über den (nicht) erfolgten payment_qr-Aufruf."""
    from app.services import email_service, payment_qr, mailer

    calls = []
    monkeypatch.setattr(payment_qr, "payment_qr_url",
                        lambda reg: calls.append(reg.id) or "http://x/pay/qr/t.png")
    monkeypatch.setattr(payment_qr, "qr_message", lambda *a, **k: "msg")
    monkeypatch.setattr(mailer, "send_email", lambda **kw: True)

    reg = _org_with_bank(database, ConfirmationPolicy.AFTER_DEADLINE, n=0)
    email_service.send_registration_confirmation(reg)
    assert calls == []                      # kein QR vor Anmeldeschluss

    reg2 = _org_with_bank(database, ConfirmationPolicy.ON_PAYMENT, n=1)
    email_service.send_registration_confirmation(reg2)
    assert reg2.id in calls                 # QR bei ON_PAYMENT

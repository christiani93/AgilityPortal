"""Tests für die Bestätigungs-Policy (Veranstalter-Default + Event-Override)."""

from datetime import datetime

from app.models import Club, Organiser, Event, ConfirmationPolicy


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

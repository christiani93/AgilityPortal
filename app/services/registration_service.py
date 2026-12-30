"""Kapazitäts- und Wartelisten-Logik für Anmeldungen.

Kern der aktiven Wartelisten-Mechanik (ConfirmationPolicy.AFTER_DEADLINE):
  - Hard-Stop bei Event.max_participants
  - 85%-Vorwarnung an den Veranstalter (einmalig)
  - Entscheidung, ob eine neue Anmeldung auf die Warteliste muss

Die Belegung zählt aktive Startplätze: PENDING + CONFIRMED (eine WAITLIST-
Anmeldung belegt bewusst KEINEN Platz, sie wartet ja gerade auf einen).
"""
import logging
from datetime import datetime

from app.extensions import db
from app.models import ConfirmationPolicy, Registration, RegistrationStatus

log = logging.getLogger(__name__)

CAPACITY_WARNING_THRESHOLD = 0.85

# Belegende Status: zählen gegen max_participants.
_OCCUPYING_STATUSES = (RegistrationStatus.PENDING, RegistrationStatus.CONFIRMED)


def occupied_count(event) -> int:
    """Anzahl Anmeldungen, die aktuell einen Startplatz belegen (PENDING+CONFIRMED)."""
    return (
        db.session.query(db.func.count(Registration.id))
        .filter(
            Registration.event_id == event.id,
            Registration.status.in_(_OCCUPYING_STATUSES),
        )
        .scalar()
    ) or 0


def capacity_state(event):
    """(is_full, count, max_participants, percent).

    Ohne gesetztes max_participants gibt es keine Grenze: is_full=False,
    max=None, percent=None.
    """
    count = occupied_count(event)
    max_cap = event.max_participants
    if not max_cap:
        return False, count, None, None
    return count >= max_cap, count, max_cap, count / max_cap


def should_waitlist(event) -> bool:
    """True, wenn die nächste Anmeldung auf die Warteliste muss.

    Nur im AFTER_DEADLINE-Modus und nur bei erreichter Kapazität. In den anderen
    Policies greift die Warteliste nicht (dort gibt es keine aktive Zuteilung)."""
    if event.effective_confirmation_policy != ConfirmationPolicy.AFTER_DEADLINE:
        return False
    is_full, _, max_cap, _ = capacity_state(event)
    return bool(max_cap) and is_full


def maybe_send_capacity_warning(event) -> bool:
    """Sendet die 85%-Warnung an den Veranstalter, falls Schwelle erreicht und
    noch nicht gesendet. Idempotent über Event.capacity_warning_sent_at.

    Rückgabe: True, wenn in diesem Aufruf eine Warnung gesendet wurde.
    """
    if event.capacity_warning_sent_at is not None:
        return False
    is_full, count, max_cap, percent = capacity_state(event)
    if not max_cap or percent is None:
        return False
    if percent < CAPACITY_WARNING_THRESHOLD:
        return False
    try:
        from app.services.email_service import send_capacity_warning
        send_capacity_warning(event, count, max_cap)
    except Exception as exc:  # Mail-Fehler darf die Anmeldung nie blockieren
        log.warning("Kapazitäts-Warnmail fehlgeschlagen (Event %s): %s", event.id, exc)
    event.capacity_warning_sent_at = datetime.utcnow()
    db.session.commit()
    return True

"""
Swiss-QR-Zahlcode pro Anmeldung (Registration) für die Bestätigungsmail.

Der QR wird NICHT in die Mail eingebettet (Gmail rendert Data-URI/Inline-SVG
nicht), sondern über eine öffentliche, signierte Route als gehostetes PNG
ausgeliefert. Das Token (itsdangerous, SECRET_KEY) kodiert die Registration-ID —
keine neue DB-Spalte nötig, nicht enumerierbar.
"""

import logging
from decimal import Decimal

from flask import current_app, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from app.services import swiss_qr

log = logging.getLogger(__name__)

_SALT = "payment-qr"


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt=_SALT)


def make_token(registration_id: int) -> str:
    return _serializer().dumps(int(registration_id))


def load_token(token: str):
    """Gibt die Registration-ID zurück oder None bei ungültigem Token."""
    try:
        return int(_serializer().loads(token))
    except (BadSignature, ValueError, TypeError):
        return None


def qr_message(event, dog) -> str:
    """Verwendungszweck: Startgeld, Turniername, Datum, Lizenznummer (max. 140)."""
    parts = ["Startgeld"]
    if event and event.name:
        parts.append(str(event.name))
    if event and event.starts_at:
        parts.append(event.starts_at.strftime("%d.%m.%Y"))
    lic = getattr(dog, "license_no", None) if dog else None
    if lic:
        parts.append(f"Lizenz {lic}")
    return ", ".join(parts)[:140]


def payment_qr_png_for_registration(registration) -> bytes:
    """Rendert den Swiss-QR als PNG für diese Anmeldung. Wirft ValueError, wenn der
    Veranstalter keine (ausreichenden) Bankangaben hinterlegt hat."""
    event = registration.event
    organiser = event.organiser if event else None
    if not organiser or not organiser.has_payment_qr:
        raise ValueError("Veranstalter hat keine Bankangaben für Swiss-QR")

    payload = swiss_qr.build_spc_payload(
        iban=organiser.payment_iban,
        creditor_name=organiser.payment_creditor_name,
        creditor_address=organiser.payment_creditor_address,
        creditor_postal_code=organiser.payment_creditor_postal_code,
        creditor_city=organiser.payment_creditor_city,
        creditor_country=organiser.payment_creditor_country or "CH",
        amount=registration.total_fee if registration.total_fee is not None else event.entry_fee,
        message=qr_message(event, registration.dog),
    )
    return swiss_qr.render_qr_png(payload)


def payment_qr_url(registration) -> str:
    """Externe URL zum gehosteten QR-PNG dieser Anmeldung (für das Mail-<img>)."""
    return url_for("public_events.payment_qr",
                   token=make_token(registration.id), _external=True)


# ── Sammel-QR (mehrere Anmeldungen desselben Events in einem Vorgang) ──────────
_BATCH_SALT = "payment-qr-batch"


def _batch_serializer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt=_BATCH_SALT)


def make_batch_token(registration_ids) -> str:
    return _batch_serializer().dumps([int(i) for i in registration_ids])


def load_batch_token(token: str):
    """Gibt die Liste der Registration-IDs zurück oder None bei ungültigem Token."""
    try:
        ids = _batch_serializer().loads(token)
        return [int(i) for i in ids] if isinstance(ids, (list, tuple)) else None
    except (BadSignature, ValueError, TypeError):
        return None


def batch_qr_message(event, dogs) -> str:
    """Verwendungszweck für den Sammel-QR: Startgeld, Turnier, Datum, Hunde-Namen
    (max. 140 Zeichen)."""
    parts = ["Startgeld"]
    if event and event.name:
        parts.append(str(event.name))
    if event and event.starts_at:
        parts.append(event.starts_at.strftime("%d.%m.%Y"))
    names = ", ".join(d.name for d in dogs if d)
    if names:
        parts.append(names)
    return ", ".join(parts)[:140]


def payment_qr_png_for_registrations(registrations) -> bytes:
    """Rendert EINEN Swiss-QR über die Summe der Startgelder mehrerer Anmeldungen
    DESSELBEN Events/Veranstalters. Wirft ValueError, wenn Bankangaben fehlen oder
    die Anmeldungen nicht zum selben Event gehören (sonst Empfänger/Betrag unklar)."""
    regs = [r for r in registrations if r is not None]
    if not regs:
        raise ValueError("Keine Anmeldungen für Sammel-QR")
    event = regs[0].event
    organiser = event.organiser if event else None
    if not organiser or not organiser.has_payment_qr:
        raise ValueError("Veranstalter hat keine Bankangaben für Swiss-QR")
    if any(r.event_id != event.id for r in regs):
        raise ValueError("Sammel-QR nur für Anmeldungen desselben Events")
    # Summe inkl. Sonderwertungs-Zuschläge je Anmeldung (gemischt möglich).
    total = float(sum((r.total_fee for r in regs), Decimal("0"))) if event.entry_fee else None
    payload = swiss_qr.build_spc_payload(
        iban=organiser.payment_iban,
        creditor_name=organiser.payment_creditor_name,
        creditor_address=organiser.payment_creditor_address,
        creditor_postal_code=organiser.payment_creditor_postal_code,
        creditor_city=organiser.payment_creditor_city,
        creditor_country=organiser.payment_creditor_country or "CH",
        amount=total,
        message=batch_qr_message(event, [r.dog for r in regs]),
    )
    return swiss_qr.render_qr_png(payload)


def batch_payment_qr_url(registrations) -> str:
    """Externe URL zum gehosteten Sammel-QR-PNG (für das Mail-<img>)."""
    ids = [r.id for r in registrations if r is not None]
    return url_for("public_events.payment_qr_batch",
                   token=make_batch_token(ids), _external=True)

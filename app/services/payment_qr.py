"""
Swiss-QR-Zahlcode pro Anmeldung (Registration) für die Bestätigungsmail.

Der QR wird NICHT in die Mail eingebettet (Gmail rendert Data-URI/Inline-SVG
nicht), sondern über eine öffentliche, signierte Route als gehostetes PNG
ausgeliefert. Das Token (itsdangerous, SECRET_KEY) kodiert die Registration-ID —
keine neue DB-Spalte nötig, nicht enumerierbar.
"""

import logging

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
        amount=event.entry_fee,
        message=qr_message(event, registration.dog),
    )
    return swiss_qr.render_qr_png(payload)


def payment_qr_url(registration) -> str:
    """Externe URL zum gehosteten QR-PNG dieser Anmeldung (für das Mail-<img>)."""
    return url_for("public_events.payment_qr",
                   token=make_token(registration.id), _external=True)

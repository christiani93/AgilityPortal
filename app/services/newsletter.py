"""Newsletter-Double-Opt-in-Logik (koordiniert mit AdminPortal / Brevo).

Erfasst die Einwilligung an der Quelle (AgilityPortal). Der AdminPortal-Sync
überträgt eine Person erst nach Brevo, wenn newsletter_consent=1 UND
newsletter_doi_confirmed=1. Abmeldung macht zentral der Brevo-Webhook
(AdminPortal) → newsletter_consent=0.

Der DOI-Token ist signiert (itsdangerous, Salt "newsletter-doi", SECRET_KEY),
also zustandslos – kein zusätzliches DB-Token nötig.
"""
from datetime import datetime

from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

_SALT = "newsletter-doi"
# Bestätigungslink 14 Tage gültig.
_MAX_AGE = 60 * 60 * 24 * 14


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=_SALT)


def make_doi_token(person_id: int) -> str:
    return _serializer().dumps(person_id)


def confirm_doi_token(token: str):
    """Gibt die person_id zurück oder None, wenn Token ungültig/abgelaufen."""
    try:
        return _serializer().loads(token, max_age=_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None


def opt_in(person) -> bool:
    """Setzt consent + Zeitstempel, doi noch offen. Rückgabe True, wenn eine
    DOI-Bestätigungsmail gesendet werden soll (d.h. nicht bereits vollständig
    abonniert). Kein Commit – der Aufrufer committet."""
    if person.newsletter_consent and person.newsletter_doi_confirmed:
        return False
    person.newsletter_consent = True
    person.newsletter_consent_at = datetime.utcnow()
    person.newsletter_doi_confirmed = False
    return True


def opt_out(person) -> None:
    """Abmeldung im Profil – setzt consent (und doi) zurück. Der Brevo-Webhook
    macht dasselbe zentral; dies ist nur der optionale Self-Service-Weg."""
    person.newsletter_consent = False
    person.newsletter_doi_confirmed = False

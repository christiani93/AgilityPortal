"""Newsletter-Double-Opt-in-Logik (koordiniert mit AdminPortal / Brevo).

Erfasst die Einwilligung an der Quelle (AgilityPortal). Seit dem Umbau auf
themenbezogene Abos (NewsletterSubscription, pro Veranstalter/Ort) gilt:
  - Jedes Abo ist ein eigener, protokollierter Opt-in-Datensatz.
  - Die E-Mail-Bestätigung (Double-Opt-in) bleibt personenweit: ``newsletter_doi_
    confirmed`` wird EINMAL pro E-Mail gesetzt; weitere Abos brauchen keine neue
    Bestätigung. ``newsletter_consent`` = "hat mindestens ein Abo" (vom Service
    gepflegt), damit die bestehende AdminPortal-Sync-Abfrage weiter greift.

Der AdminPortal-Sync überträgt eine Person erst nach Brevo, wenn
newsletter_consent=1 UND newsletter_doi_confirmed=1, und liest zusätzlich die
Abos, um Brevo-Kontakt-Attribute (ORGANISERS/LOCATIONS) für Segmente zu setzen.
Eine globale Abmeldung (Brevo-Webhook) setzt consent=0.

Der DOI-Token ist signiert (itsdangerous, Salt "newsletter-doi", SECRET_KEY),
also zustandslos – kein zusätzliches DB-Token nötig.
"""
from datetime import datetime

from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from app.extensions import db
from app.models import NewsletterSubscription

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


def subscribe(person, topic_type: str, topic_ref) -> bool:
    """Abonniert ein Thema (idempotent). Setzt consent + Zeitstempel und lässt
    die E-Mail-DOI unangetastet (erste Einwilligung → doi noch offen). Rückgabe
    True, wenn eine DOI-Bestätigungsmail gesendet werden soll (E-Mail noch nicht
    bestätigt). Kein Commit – der Aufrufer committet."""
    topic_ref = str(topic_ref)
    exists = NewsletterSubscription.query.filter_by(
        person_id=person.id, topic_type=topic_type, topic_ref=topic_ref).first()
    if not exists:
        db.session.add(NewsletterSubscription(
            person_id=person.id, topic_type=topic_type, topic_ref=topic_ref))
    person.newsletter_consent = True
    if not person.newsletter_consent_at:
        person.newsletter_consent_at = datetime.utcnow()
    return not person.newsletter_doi_confirmed


def unsubscribe(person, topic_type: str, topic_ref) -> None:
    """Entfernt ein einzelnes Abo. Danach consent neu bestimmen."""
    NewsletterSubscription.query.filter_by(
        person_id=person.id, topic_type=topic_type, topic_ref=str(topic_ref)
    ).delete()
    _refresh_consent(person)


def unsubscribe_by_id(person, sub_id: int) -> None:
    NewsletterSubscription.query.filter_by(
        id=sub_id, person_id=person.id).delete()
    _refresh_consent(person)


def unsubscribe_all(person) -> None:
    """Globale Abmeldung (z.B. Brevo-Webhook / Profil-Komplettabmeldung)."""
    NewsletterSubscription.query.filter_by(person_id=person.id).delete()
    person.newsletter_consent = False
    person.newsletter_doi_confirmed = False


def active_subscriptions(person):
    return NewsletterSubscription.query.filter_by(person_id=person.id).order_by(
        NewsletterSubscription.topic_type, NewsletterSubscription.topic_ref).all()


def is_subscribed(person, topic_type: str, topic_ref) -> bool:
    return NewsletterSubscription.query.filter_by(
        person_id=person.id, topic_type=topic_type, topic_ref=str(topic_ref)
    ).first() is not None


def _refresh_consent(person) -> None:
    """consent = hat mindestens ein Abo; sonst consent + doi zurücksetzen."""
    remaining = NewsletterSubscription.query.filter_by(person_id=person.id).count()
    if remaining == 0:
        person.newsletter_consent = False
        person.newsletter_doi_confirmed = False

"""
Zentraler Mail-Versand (provider-agnostisch).

EIN Chokepoint für ausgehende Mails. Transport per Config `MAIL_PROVIDER`:
  - "smtp"  → flask_mail über HostPoint-asmtp (Default, Bestand)
  - "proxy" → AdminPortal-Mail-Proxy (POST {WEBSITE_API_URL}/api/mail/send),
              der zentral über Brevo Transactional sendet.

So verschickt die Anmelde-/Event-Mail-Logik Mails, ohne den Transport zu kennen.

Architektur-Entscheid (Chris + AdminPortal, 2026-12-27): Massenversand läuft über
Brevo, aber NICHT direkt — der Brevo-Key bleibt zentral beim AdminPortal (Single-
Source, Budget-Gatekeeper). AgilityPortal POSTet transaktionale Mails an den
AdminPortal-Proxy (Auth: Bearer WEBSITE_API_TOKEN, derselbe Kanal wie reservation_
sync/website_sync). Absender-Domain: news.z-b.tech (einzige in Brevo DKIM-verifiziert).
Brevo Free-Plan = 300 Mails/Tag → der Proxy zählt zentral und meldet bei Erschöpfung
einen Budget-Fehler (HTTP 429 / code "budget_exceeded"); Massenversand muss das
vertragen (später weiter). Siehe [[feedback_check_crashes_after_deploy]].
"""

import logging

import requests
from flask import current_app
from flask_mail import Message

from app.extensions import mail

log = logging.getLogger(__name__)

PROXY_PATH = "/api/mail/send"


class MailBudgetExceeded(Exception):
    """Der AdminPortal-Proxy meldet, dass das Tages-Mailbudget erschöpft ist."""

    def __init__(self, remaining=0):
        self.remaining = remaining
        super().__init__("Mail-Tagesbudget erschöpft")


def send_email(to, subject: str, html: str, reply_to: str = None,
               to_name: str = None, tags=None, idempotency_key: str = None) -> bool:
    """
    Verschickt EINE Mail an EINEN Empfänger. Gibt True bei Erfolg zurück.
    Wirft `MailBudgetExceeded` nur weiter, wenn der Proxy Budget-Erschöpfung meldet
    (damit Massenversand sauber pausieren kann); alle anderen Fehler werden geloggt
    und als False gemeldet (einzelne Mail darf den Aufrufer nie crashen).
    """
    if not to:
        log.info("send_email: kein Empfänger, übersprungen")
        return False

    provider = (current_app.config.get("MAIL_PROVIDER") or "smtp").lower()
    try:
        if provider == "proxy":
            return _send_proxy(to, subject, html, reply_to, to_name, tags, idempotency_key)
        return _send_smtp(to, subject, html, reply_to)
    except MailBudgetExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 — einzelne Mail darf nicht crashen
        log.warning("send_email (%s) an %s fehlgeschlagen: %s", provider, to, exc)
        return False


def _send_smtp(to, subject, html, reply_to) -> bool:
    if not current_app.config.get("MAIL_SERVER"):
        log.warning("send_email(smtp): MAIL_SERVER nicht konfiguriert.")
        return False
    msg = Message(subject=subject, recipients=[to], html=html, reply_to=reply_to)
    mail.send(msg)
    log.info("Mail (smtp) gesendet an %s: %s", to, subject)
    return True


def _send_proxy(to, subject, html, reply_to, to_name, tags, idempotency_key) -> bool:
    base = (current_app.config.get("WEBSITE_API_URL") or "").rstrip("/")
    token = current_app.config.get("WEBSITE_API_TOKEN") or ""
    if not base or not token:
        log.warning("send_email(proxy): WEBSITE_API_URL/TOKEN fehlt — Fallback SMTP.")
        return _send_smtp(to, subject, html, reply_to)

    recipient = {"email": to}
    if to_name:
        recipient["name"] = to_name
    payload = {"to": [recipient], "subject": subject, "html": html}
    if reply_to:
        payload["reply_to"] = {"email": reply_to}
    if tags:
        payload["tags"] = tags
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key

    resp = requests.post(
        f"{base}{PROXY_PATH}", json=payload,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        timeout=20,
    )
    if resp.status_code in (200, 201):
        log.info("Mail (proxy) gesendet an %s: %s", to, subject)
        return True
    # Budget-Erschöpfung maschinenlesbar behandeln
    code = None
    try:
        code = (resp.json() or {}).get("code")
        remaining = (resp.json() or {}).get("remaining", 0)
    except Exception:
        remaining = 0
    if resp.status_code == 429 or code == "budget_exceeded":
        log.warning("Mail-Proxy: Tagesbudget erschöpft (remaining=%s)", remaining)
        raise MailBudgetExceeded(remaining=remaining)
    log.warning("Mail-Proxy-Versand an %s fehlgeschlagen: HTTP %s %s",
                to, resp.status_code, resp.text[:300])
    return False

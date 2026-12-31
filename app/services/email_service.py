"""
E-Mail-Dienst für AgilityPortal.

Funktionen:
  send_registration_confirmation(registration)
      Sendet die dreisprachige Bestätigungsmail an den Hundeführer.

  send_bulk_email(event, subject, body_text, registrations, app)
      Versendet eine Mail an alle übergebenen Anmeldungen (1 Mail/Sekunde,
      läuft in einem Hintergrund-Thread). Gibt eine Callback-Funktion zurück,
      mit der der Fortschritt abgefragt werden kann.
"""

import threading
import time
import logging
from datetime import timedelta
from decimal import Decimal

from flask import render_template, current_app
from flask_mail import Message

from app.extensions import mail

log = logging.getLogger(__name__)


# ── Bestätigungsmail ─────────────────────────────────────────────────────────

def send_registration_confirmation(registration, force_payment: bool = False) -> None:
    """
    Sendet die Anmelde-/Bestätigungsmail an den Hundeführer.

    Zwei Fälle (Text richtet sich nach ``registration.status``):
      - CONFIRMED → „Startplatz bestätigt" (AUTO-Policy, oder vom Veranstalter nach
        erfasstem Zahlungseingang bestätigt)
      - sonst (PENDING/SUBMITTED) → „Anmeldung eingegangen – Startplatz bestätigt nach
        Zahlungseingang"; Zahlungsinfos (entry_fee/payment_info) werden mitgeschickt.

    ``force_payment=True`` wird bei der Zuteilung aus der Warteliste
    (ConfirmationPolicy.AFTER_DEADLINE) gesetzt: dann wird der QR-/Zahlteil auch dann
    mitgeschickt, wenn die Eingangsbestätigung ihn sonst unterdrückt, und die
    Zahlungsfrist (confirmed_at + Event.payment_deadline_days) wird angezeigt.

    Versand über den providerneutralen ``mailer`` (SMTP heute, Brevo später). Fehler
    werden geloggt, aber nie an den Aufrufer weitergereicht.
    """
    try:
        from app.services import mailer
        from app.models import RegistrationStatus

        event   = registration.event
        handler = registration.handler
        dog     = registration.dog

        if not handler or not handler.email:
            log.info("send_registration_confirmation: Kein Empfänger für Registrierung %s", registration.id)
            return

        handler_name = f"{handler.first_name} {handler.last_name}".strip() or handler.email
        dog_name     = dog.name if dog else "—"
        category     = registration.category_code or "—"
        class_level  = registration.class_level or "—"

        is_confirmed   = registration.status == RegistrationStatus.CONFIRMED
        awaiting_payment = (not is_confirmed) and event.requires_payment_confirmation

        # Swiss-QR-Zahlcode, falls der Veranstalter Bankangaben hinterlegt hat.
        # QR wird als gehostetes PNG referenziert (nicht eingebettet — Gmail).
        organiser = event.organiser
        bank = None
        qr_url = None
        qr_purpose = None
        # Bei AFTER_DEADLINE (Zuteilung nach Anmeldeschluss) enthält die Eingangs-
        # bestätigung KEINEN Zahlteil — QR/Bank gehen erst bei der Zuteilung raus
        # (force_payment=True).
        if organiser and organiser.has_payment_qr and (force_payment or not event.defers_payment_until_deadline):
            from app.services import payment_qr
            bank = {
                "name":   organiser.payment_creditor_name,
                "iban":   organiser.payment_iban,
                "address": organiser.payment_creditor_address,
                "pcode":  organiser.payment_creditor_postal_code,
                "city":   organiser.payment_creditor_city,
            }
            qr_url = payment_qr.payment_qr_url(registration)
            qr_purpose = payment_qr.qr_message(event, dog)

        # Zahlungsfrist nur bei der Zuteilung aus der Warteliste anzeigen.
        # effective_payment_deadline_days: Event-Override, sonst Veranstalter-Default.
        payment_deadline = None
        if force_payment and registration.confirmed_at:
            payment_deadline = registration.confirmed_at + timedelta(
                days=event.effective_payment_deadline_days)

        html_body = render_template(
            "email/registration_confirmation.html",
            event=event,
            handler_name=handler_name,
            dog_name=dog_name,
            category=category,
            class_level=class_level,
            is_confirmed=is_confirmed,
            awaiting_payment=awaiting_payment,
            entry_fee=registration.total_fee if registration.total_fee is not None else event.entry_fee,
            payment_info=event.payment_info,
            bank=bank,
            qr_url=qr_url,
            qr_purpose=qr_purpose,
            payment_deadline=payment_deadline,
            is_allocation=force_payment,
        )

        # Reply-To = Klub des Veranstalters (falls vorhanden)
        reply_to = None
        if event.organiser_club and event.organiser_club.email:
            reply_to = event.organiser_club.email

        if force_payment:
            subject = f"Startplatz zugeteilt / Place attribuée – {event.name}"
        elif is_confirmed:
            subject = f"Startplatz bestätigt / Place confirmée – {event.name}"
        else:
            subject = f"Anmeldung eingegangen / Inscription reçue – {event.name}"

        ok = mailer.send_email(
            to=handler.email, subject=subject, html=html_body,
            reply_to=reply_to, to_name=handler_name,
        )
        if ok:
            log.info("Anmeldemail (confirmed=%s, allocation=%s) gesendet an %s (Reg %s)",
                     is_confirmed, force_payment, handler.email, registration.id)

    except Exception as exc:
        log.warning("send_registration_confirmation fehlgeschlagen: %s", exc)


def send_batch_registration_confirmation(registrations) -> None:
    """Sendet EINE Sammel-Bestätigungsmail für mehrere in einem Vorgang erstellte
    Anmeldungen desselben Empfängers (gleiche Handler-E-Mail), mit EINEM Gesamt-QR
    über die Summe der Startgelder. Der Aufrufer gruppiert bereits nach E-Mail.

    Bei genau einer Anmeldung → normale Einzelmail. Fehlt der Empfänger, wird je
    Anmeldung einzeln versandt. Fehler werden geloggt, nie weitergereicht."""
    try:
        from app.services import mailer, payment_qr
        from app.models import RegistrationStatus

        regs = [r for r in registrations if r is not None]
        if not regs:
            return
        if len(regs) == 1:
            return send_registration_confirmation(regs[0])

        event = regs[0].event
        handler = regs[0].handler
        if not handler or not handler.email:
            for r in regs:
                send_registration_confirmation(r)
            return
        handler_name = f"{handler.first_name} {handler.last_name}".strip() or handler.email

        rows = []
        for r in regs:
            r_handler = r.handler
            rows.append({
                "dog": r.dog.name if r.dog else "—",
                "handler": (f"{r_handler.first_name} {r_handler.last_name}".strip()
                            if r_handler else ""),
                "category": r.category_code or "—",
                "class_level": r.class_level or "—",
                "confirmed": r.status == RegistrationStatus.CONFIRMED,
            })
        all_confirmed = all(r.status == RegistrationStatus.CONFIRMED for r in regs)
        any_awaiting = any((r.status != RegistrationStatus.CONFIRMED)
                           and event.requires_payment_confirmation for r in regs)

        # Gesamt-QR (ein Betrag = Summe der Startgelder), nur wenn Bankangaben da.
        organiser = event.organiser
        bank = None
        qr_url = None
        qr_purpose = None
        # Summe inkl. Sonderwertungs-Zuschläge je Anmeldung (gemischt möglich).
        total_fee = (
            float(sum((r.total_fee for r in regs), Decimal("0")))
            if event.entry_fee else None
        )
        # AFTER_DEADLINE: kein Zahlteil in der Eingangsbestätigung (s. Einzelmail).
        if organiser and organiser.has_payment_qr and not event.defers_payment_until_deadline:
            bank = {
                "name":   organiser.payment_creditor_name,
                "iban":   organiser.payment_iban,
                "address": organiser.payment_creditor_address,
                "pcode":  organiser.payment_creditor_postal_code,
                "city":   organiser.payment_creditor_city,
            }
            qr_url = payment_qr.batch_payment_qr_url(regs)
            qr_purpose = payment_qr.batch_qr_message(event, [r.dog for r in regs])

        html_body = render_template(
            "email/registration_confirmation_batch.html",
            event=event, handler_name=handler_name, rows=rows,
            count=len(regs), all_confirmed=all_confirmed, any_awaiting=any_awaiting,
            entry_fee=event.entry_fee, total_fee=total_fee,
            payment_info=event.payment_info,
            bank=bank, qr_url=qr_url, qr_purpose=qr_purpose,
        )

        reply_to = None
        if event.organiser_club and event.organiser_club.email:
            reply_to = event.organiser_club.email
        if all_confirmed:
            subject = f"{len(regs)} Anmeldungen bestätigt / confirmées / confirmed – {event.name}"
        else:
            subject = f"{len(regs)} Anmeldungen eingegangen / reçues / received – {event.name}"

        ok = mailer.send_email(
            to=handler.email, subject=subject, html=html_body,
            reply_to=reply_to, to_name=handler_name,
        )
        if ok:
            log.info("Sammel-Anmeldemail (%d Anmeldungen) gesendet an %s",
                     len(regs), handler.email)

    except Exception as exc:
        log.warning("send_batch_registration_confirmation fehlgeschlagen: %s", exc)


# ── Warteliste / Zuteilung ───────────────────────────────────────────────────

def waitlist_position(registration) -> int:
    """1-basierte Position einer Anmeldung in der Warteliste (nach Anmeldezeit).

    Zählt die WAITLIST-Anmeldungen desselben Events, die gleich alt oder älter
    sind (inkl. dieser). Liefert mindestens 1."""
    from app.extensions import db
    from app.models import Registration, RegistrationStatus
    n = (
        db.session.query(db.func.count(Registration.id))
        .filter(
            Registration.event_id == registration.event_id,
            Registration.status == RegistrationStatus.WAITLIST,
            Registration.created_at <= registration.created_at,
        )
        .scalar()
    )
    return int(n or 1)


def send_waitlist_notification(registration) -> None:
    """Benachrichtigung an den Hundeführer, dass seine Anmeldung auf der Warteliste
    steht (Überbuchung bei AFTER_DEADLINE). Kein Zahlteil — die Zuteilung + QR folgen
    erst, wenn der Veranstalter nach Anmeldeschluss einen Platz zuteilt."""
    try:
        from app.services import mailer

        event   = registration.event
        handler = registration.handler
        dog     = registration.dog
        if not handler or not handler.email:
            log.info("send_waitlist_notification: Kein Empfänger für Registrierung %s", registration.id)
            return

        handler_name = f"{handler.first_name} {handler.last_name}".strip() or handler.email
        position = waitlist_position(registration)

        html_body = render_template(
            "email/registration_waitlist.html",
            event=event,
            handler_name=handler_name,
            dog_name=dog.name if dog else "—",
            category=registration.category_code or "—",
            class_level=registration.class_level or "—",
            position=position,
        )
        reply_to = event.organiser_club.email if (event.organiser_club and event.organiser_club.email) else None
        subject = f"Warteliste / Liste d'attente / Waiting list – {event.name}"
        ok = mailer.send_email(
            to=handler.email, subject=subject, html=html_body,
            reply_to=reply_to, to_name=handler_name,
        )
        if ok:
            log.info("Wartelisten-Mail (Pos %s) gesendet an %s (Reg %s)",
                     position, handler.email, registration.id)
    except Exception as exc:
        log.warning("send_waitlist_notification fehlgeschlagen: %s", exc)


def send_rejection_email(registration) -> None:
    """Absagemail an einen nicht berücksichtigten Hundeführer (Warteliste, kein
    Platz zugeteilt)."""
    try:
        from app.services import mailer

        event   = registration.event
        handler = registration.handler
        dog     = registration.dog
        if not handler or not handler.email:
            log.info("send_rejection_email: Kein Empfänger für Registrierung %s", registration.id)
            return

        handler_name = f"{handler.first_name} {handler.last_name}".strip() or handler.email
        html_body = render_template(
            "email/registration_rejected.html",
            event=event,
            handler_name=handler_name,
            dog_name=dog.name if dog else "—",
            category=registration.category_code or "—",
            class_level=registration.class_level or "—",
        )
        reply_to = event.organiser_club.email if (event.organiser_club and event.organiser_club.email) else None
        subject = f"Anmeldung nicht berücksichtigt / Non retenue / Not selected – {event.name}"
        ok = mailer.send_email(
            to=handler.email, subject=subject, html=html_body,
            reply_to=reply_to, to_name=handler_name,
        )
        if ok:
            log.info("Absagemail gesendet an %s (Reg %s)", handler.email, registration.id)
    except Exception as exc:
        log.warning("send_rejection_email fehlgeschlagen: %s", exc)


def send_capacity_warning(event, count: int, max_participants: int) -> None:
    """85%-Kapazitätswarnung an den Veranstalter. Empfänger: Klub-E-Mail des
    Veranstalters (Reply-To-Adresse), sonst TKAMO-Kontaktadresse des Events."""
    try:
        from app.services import mailer

        recipient = None
        if event.organiser_club and event.organiser_club.email:
            recipient = event.organiser_club.email
        elif event.tkamo_contact_email:
            recipient = event.tkamo_contact_email
        if not recipient:
            log.info("send_capacity_warning: Keine Veranstalter-Adresse für Event %s", event.id)
            return

        from flask import url_for
        try:
            waitlist_url = url_for("club.event_waitlist", event_id=event.id,
                                   _external=True, _scheme="https")
        except Exception:
            waitlist_url = None

        html_body = render_template(
            "email/event_capacity_warning.html",
            event=event,
            count=count,
            max_participants=max_participants,
            remaining=max(0, max_participants - count),
            percent=round(count / max_participants * 100) if max_participants else 0,
            waitlist_url=waitlist_url,
        )
        subject = f"Kapazität {round(count / max_participants * 100)}% / Capacité / Capacity – {event.name}"
        ok = mailer.send_email(to=recipient, subject=subject, html=html_body)
        if ok:
            log.info("Kapazitäts-Warnmail (%d/%d) gesendet an %s (Event %s)",
                     count, max_participants, recipient, event.id)
    except Exception as exc:
        log.warning("send_capacity_warning fehlgeschlagen: %s", exc)


# ── Newsletter Double-Opt-in ─────────────────────────────────────────────────

def send_newsletter_doi(person, confirm_url: str) -> None:
    """Sendet die Double-Opt-in-Bestätigungsmail für den Newsletter an die
    Person. confirm_url = vollständiger (externer) Bestätigungslink mit Token.
    Fehler werden geloggt, nie an den Aufrufer weitergereicht."""
    try:
        if not current_app.config.get("MAIL_SERVER"):
            log.warning("send_newsletter_doi: MAIL_SERVER nicht konfiguriert.")
            return
        if not person or not person.email:
            log.info("send_newsletter_doi: keine E-Mail für Person %s", getattr(person, "id", "?"))
            return

        name = f"{person.first_name} {person.last_name}".strip() or person.email
        html_body = render_template(
            "email/newsletter_doi.html", name=name, confirm_url=confirm_url,
        )
        msg = Message(
            subject="Newsletter abonnieren – bitte bestätigen",
            recipients=[person.email],
            html=html_body,
        )
        mail.send(msg)
        log.info("Newsletter-DOI-Mail gesendet an %s (Person %s)", person.email, person.id)
    except Exception as exc:
        log.warning("send_newsletter_doi fehlgeschlagen: %s", exc)


# ── Sammelmail ───────────────────────────────────────────────────────────────

class BulkEmailJob:
    """Hält den Status eines laufenden Sammelmail-Versands."""

    def __init__(self, total: int):
        self.total   = total
        self.sent    = 0
        self.failed  = 0
        self.done    = False
        self.paused  = False
        self.reason  = None
        self._lock   = threading.Lock()

    def record_sent(self):
        with self._lock:
            self.sent += 1

    def record_failed(self):
        with self._lock:
            self.failed += 1

    def pause(self, reason: str):
        """Versand vorzeitig beenden (z.B. Tagesbudget erschöpft). Der Rest kann
        später erneut angestoßen werden — bereits gesendete Empfänger werden durch
        den Idempotency-Key nicht doppelt beschickt."""
        with self._lock:
            self.paused = True
            self.reason = reason
            self.done = True

    def finish(self):
        with self._lock:
            self.done = True

    @property
    def status(self) -> dict:
        with self._lock:
            return {
                "total":  self.total,
                "sent":   self.sent,
                "failed": self.failed,
                "done":   self.done,
                "paused": self.paused,
                "reason": self.reason,
            }


def _run_notification_job(app, event, recipients, subject, render_fn,
                          tags, idem_fn, reply_to) -> "BulkEmailJob":
    """Generischer Hintergrund-Versand für Event-Benachrichtigungen.

    - render_fn(recipient) -> fertiges HTML (pro Empfänger, z.B. mit Briefing-Zeit)
    - idem_fn(recipient) -> stabiler Idempotency-Key (ermöglicht „morgen weiter")
    - 1 Mail/Sekunde; stoppt sauber bei Budget-Erschöpfung (429) oder mehreren
      Zustellfehlern in Folge (z.B. 502 an einem Massenmail-Tag → Newsletter-Budget).
    """
    job = BulkEmailJob(total=len(recipients))

    def _worker():
        with app.app_context():
            from app.services import mailer
            from app.services.mailer import MailBudgetExceeded
            consecutive_fail = 0
            n = len(recipients)
            for i, rec in enumerate(recipients):
                try:
                    html = render_fn(rec)
                except Exception as exc:  # noqa: BLE001
                    log.warning("notify: Render-Fehler für %s: %s", rec.get("email"), exc)
                    job.record_failed()
                    continue
                try:
                    ok = mailer.send_email(
                        to=rec["email"], subject=subject, html=html,
                        reply_to=reply_to, to_name=rec.get("name"),
                        tags=tags, idempotency_key=idem_fn(rec),
                    )
                except MailBudgetExceeded:
                    job.pause("Tages-Mailbudget erschöpft — bitte morgen erneut senden "
                              "(bereits versendete Empfänger werden nicht doppelt beschickt).")
                    return
                if ok:
                    job.record_sent()
                    consecutive_fail = 0
                else:
                    job.record_failed()
                    consecutive_fail += 1
                    if consecutive_fail >= 5:
                        job.pause("Mehrere Zustellfehler in Folge (evtl. Budget/Brevo) — "
                                  "bitte später erneut senden.")
                        return
                if i < n - 1:
                    time.sleep(1)
            job.finish()
            log.info("notify '%s' fertig: %d gesendet, %d fehlgeschlagen",
                     subject, job.sent, job.failed)

    threading.Thread(target=_worker, daemon=True).start()
    return job


def _event_reply_to(event):
    if event.organiser_club and event.organiser_club.email:
        return event.organiser_club.email
    return None


def send_startnumbers_notification(event, app) -> "BulkEmailJob":
    """Benachrichtigt alle BESTÄTIGTEN Teilnehmer dieses Events über die Startnummern,
    mit automatischem Link zur öffentlichen Startliste."""
    from app.services.event_schedule_info import confirmed_recipients, public_startlist_url

    recipients = confirmed_recipients(event)
    startlist_url = public_startlist_url(event)
    reply_to = _event_reply_to(event)
    subject = f"Startnummern / Numéros de départ – {event.name}"

    def _render(_rec):
        return render_template("email/startnumbers_notification.html",
                               event=event, startlist_url=startlist_url)

    def _idem(rec):
        return f"evt-{event.id}-startnumbers-{rec['email'].strip().lower()}"

    return _run_notification_job(app, event, recipients, subject, _render,
                                 ["agilityportal", "startnumbers"], _idem, reply_to)


def send_schedule_notification(event, app) -> "BulkEmailJob":
    """Benachrichtigt alle BESTÄTIGTEN Teilnehmer über den Zeitplan, mit Link zum
    Ablaufplan UND — pro Empfänger — der ersten Briefing-Zeit seiner Klasse(n)."""
    from app.services.event_schedule_info import (confirmed_recipients,
                                                  public_schedule_url,
                                                  first_briefing_times_by_class)

    recipients = confirmed_recipients(event)
    schedule_url = public_schedule_url(event)
    briefings = first_briefing_times_by_class(event)  # {class_level: "HH:MM"}
    reply_to = _event_reply_to(event)
    subject = f"Zeitplan & Briefing / Horaire – {event.name}"

    def _render(rec):
        # Früheste Briefing-Zeit über alle Klassen dieses Empfängers
        times = sorted(briefings[c] for c in rec.get("class_levels", set())
                       if c in briefings)
        first_briefing = times[0] if times else None
        return render_template("email/schedule_notification.html",
                               event=event, schedule_url=schedule_url,
                               first_briefing=first_briefing)

    def _idem(rec):
        return f"evt-{event.id}-schedule-{rec['email'].strip().lower()}"

    return _run_notification_job(app, event, recipients, subject, _render,
                                 ["agilityportal", "schedule"], _idem, reply_to)


def send_bulk_email(event, subject: str, body_text: str,
                    registrations: list, app) -> BulkEmailJob:
    """
    Startet den Versand einer Sammelmail in einem Hintergrund-Thread.
    - 1 Sekunde Pause zwischen den Mails (SMTP-Schutz)
    - Reply-To = Club-E-Mail des Veranstalters
    - Gibt ein BulkEmailJob-Objekt zurück, über das der Fortschritt abgefragt wird.
    """
    job = BulkEmailJob(total=len(registrations))

    # Reply-To ermitteln
    reply_to = None
    if event.organiser_club and event.organiser_club.email:
        reply_to = event.organiser_club.email

    # Empfänger-Liste aufbauen (dedupliziert nach E-Mail-Adresse)
    recipients = []
    seen_emails: set = set()
    for reg in registrations:
        handler = reg.handler
        if handler and handler.email and handler.email not in seen_emails:
            seen_emails.add(handler.email)
            recipients.append({
                "email": handler.email,
                "name":  f"{handler.first_name} {handler.last_name}".strip(),
            })

    job.total = len(recipients)  # echte Empfänger (dedupliziert)

    def _worker():
        with app.app_context():
            # HTML-Body einmalig rendern
            try:
                html_body = render_template(
                    "email/bulk_message.html",
                    event=event,
                    body=body_text,
                )
            except Exception as exc:
                log.error("bulk_email: Template-Fehler: %s", exc)
                job.finish()
                return

            for i, recipient in enumerate(recipients):
                try:
                    msg = Message(
                        subject=subject,
                        recipients=[recipient["email"]],
                        html=html_body,
                        reply_to=reply_to,
                    )
                    mail.send(msg)
                    job.record_sent()
                    log.info("Bulk-Mail %d/%d → %s", i + 1, len(recipients), recipient["email"])
                except Exception as exc:
                    job.record_failed()
                    log.warning("Bulk-Mail fehlgeschlagen → %s: %s", recipient["email"], exc)

                # 1 Sekunde Pause — ausser nach der letzten Mail
                if i < len(recipients) - 1:
                    time.sleep(1)

            job.finish()
            log.info("Bulk-Mail Versand abgeschlossen: %d gesendet, %d fehlgeschlagen",
                     job.sent, job.failed)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return job

from functools import wraps
import io
import json as _json
import random
import zipfile

from datetime import datetime

from flask import Blueprint, render_template, redirect, url_for, flash, abort, request, Response
from flask_login import login_required, current_user
from flask_babel import _
from sqlalchemy import case
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from flask_mail import Message
from app.extensions import mail
from app.models import User, Club, Event, EventRun, EventJudge, Judge, PendingRequest, Person, Dog, DogOwner, DogOwnerRole, LicenseKind, Registration, RegistrationStatus, ScheduleBlock, LiveUpdate, Result, ResultImport, ResultPDF, StartNumber, TkaExportBatch, TkaExportRow, TkaImport, TkaFinding, ExchangeExportLog, EventFinalist, CupEvent, CupQualificationRun, CupQualifiedTeam, Document, EventTemplate, ConfirmationPolicy, split_events_upcoming_past
from app.services.template_service import create_event_from_template
from app.services.registration_service import should_waitlist, maybe_send_capacity_warning, capacity_state
from .forms import AddUserForm, ChangePasswordForm, EventForm, EventRunForm, JudgeRequestForm, ClubRequestForm, ProfileForm, HandlerForm, DogForm, DogClassForm, DogDetailsForm, EventRegistrationForm


def _send_notify(subject, body):
    """Sendet eine Benachrichtigungs-E-Mail an info@z-b.tech."""
    from flask import current_app
    try:
        if not current_app.config.get("MAIL_SERVER"):
            current_app.logger.warning("E-Mail: MAIL_SERVER nicht konfiguriert.")
            return
        notify_email = current_app.config.get("NOTIFY_EMAIL", "info@z-b.tech")
        msg = Message(subject=subject, recipients=[notify_email], body=body)
        mail.send(msg)
    except BaseException as e:
        current_app.logger.warning(f"E-Mail konnte nicht gesendet werden: {e}")

club_bp = Blueprint("club", __name__, url_prefix="/club")

LOGO_UPLOAD_FOLDER = "uploads/logos"
ALLOWED_LOGO_EXTS  = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}


def club_admin_required(f):
    """Decorator: nur club_admin oder superadmin darf diese Route aufrufen."""
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.can_manage_club:
            abort(403)
        return f(*args, **kwargs)
    return decorated


def _club_for_user():
    """Gibt den Club des aktuellen Users zurück, oder None bei superadmin."""
    if current_user.is_superadmin:
        return None
    return current_user.club


def _events_for_club(club):
    """Gibt Events für einen Club zurück, oder alle Events bei superadmin.

    Aufsteigend nach starts_at (undatierte zuletzt) - Grundlage für den
    Kommende/Vergangene-Split via split_events_upcoming_past().
    """
    if current_user.is_superadmin:
        return (
            db.session.execute(
                db.select(Event).order_by(Event.starts_at.is_(None), Event.starts_at)
            ).scalars().all()
        )
    if not club:
        return []
    from app.models import Organiser
    return (
        db.session.execute(
            db.select(Event)
            .join(Organiser, Event.organiser_id == Organiser.id, isouter=True)
            .filter((Organiser.club_id == club.id) | (Event.organiser_club_id == club.id))
            .order_by(Event.starts_at.is_(None), Event.starts_at)
        ).scalars().all()
    )


# ---------------------------------------------------------------------------
# AdminPortal-Reservationen: „bereit zum Eröffnen"
# ---------------------------------------------------------------------------

def _ready_to_open_reservations():
    """Reservationen aus dem AdminPortal, die zum Eröffnen eines Portal-Turniers
    freigeschaltet sind: Auswertungssoftware gewünscht + Offerte bestätigt +
    Chris-Vorbereitung fertig (Vertrag mit AdminPortal, s. Memory
    project_adminportal_software_integration_gate).

    Gate: agility_option_auswertungssoftware=1 AND status='confirmed'
          AND portal_ready=1 AND is_archived=0.
    BEWUSST ohne AIS-Pflicht — die AIS wird erst beim Eröffnen im Portal erfasst.

    Liest cross-schema aus dem shared MySQL (AdminPortal-Tabelle `reservation`).
    Resilient: fehlt die Tabelle/Spalte (Dev/Test-SQLite ohne AdminPortal-
    Schema), wird das wie „keine freigeschaltete Reservation" behandelt."""
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    try:
        rows = db.session.execute(text("""
            SELECT id, customer_name, club, event_name, location,
                   date_from, date_to, ais_turniernummer, ais_turniernummer_extra,
                   portal_event_id, estimated_participants
            FROM reservation
            WHERE agility_option_auswertungssoftware = 1
              AND status = 'confirmed'
              AND portal_ready = 1
              AND is_archived = 0
            ORDER BY date_from ASC, id ASC
        """)).mappings().all()
        return [dict(r) for r in rows]
    except SQLAlchemyError:
        db.session.rollback()
        return []


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@club_bp.get("/")
@login_required
def dashboard():
    # Superadmin: Vereinsübersicht
    if current_user.is_superadmin:
        clubs = db.session.execute(db.select(Club).order_by(Club.name)).scalars().all()
        events = _events_for_club(None)
        upcoming, past = split_events_upcoming_past(events)
        pending_count = db.session.execute(
            db.select(db.func.count()).select_from(PendingRequest).filter_by(status="pending")
        ).scalar()
        # Freischaltbare AdminPortal-Reservationen, für die noch kein Turnier eröffnet ist.
        ready_reservations = [r for r in _ready_to_open_reservations()
                              if not r.get("portal_event_id")]
        return render_template("club/superadmin_dashboard.html", clubs=clubs, events=events,
                               upcoming=upcoming, past=past, pending_count=pending_count,
                               ready_reservation_count=len(ready_reservations))

    # Teilnehmer ohne Vereinszuordnung: offene Turniere + eigene Anmeldungen + vergangene Turniere
    if not current_user.club_id:
        # Einmal alle (nicht-Test-)Events holen und nach Datum splitten — "offen"
        # darf nur zeigen, was auch wirklich noch kommt; bereits vergangene Events
        # (Status evtl. noch "open", weil nicht manuell geschlossen) gehören nur
        # noch in die Vergangene-Turniere-Liste unten.
        all_events = db.session.execute(
            db.select(Event).filter_by(is_test=False).order_by(Event.starts_at)
        ).scalars().all()
        upcoming_events, past_events = split_events_upcoming_past(all_events)
        open_events = [e for e in upcoming_events if e.status == "open"]
        past_events = past_events[:20]
        # Eigene Anmeldungen (alle nicht-stornierten, neueste zuerst)
        my_registrations = []
        handler_ids = current_user.handler_ids
        if handler_ids:
            my_registrations = db.session.execute(
                db.select(Registration)
                .filter(Registration.handler_id.in_(handler_ids))
                .filter(Registration.status != RegistrationStatus.CANCELLED)
                .order_by(Registration.created_at.desc())
            ).scalars().all()
        return render_template("club/participant_dashboard.html",
                               open_events=open_events,
                               my_registrations=my_registrations,
                               past_events=past_events)

    club = _club_for_user()
    events = _events_for_club(club)
    upcoming, past = split_events_upcoming_past(events)
    return render_template("club/dashboard.html", club=club, events=events,
                           upcoming=upcoming, past=past)


# ---------------------------------------------------------------------------
# Superadmin: Server-Einstellungen (API-Keys einsehen)
# ---------------------------------------------------------------------------

@club_bp.get("/admin/settings")
@login_required
def admin_settings():
    """Superadmin-Seite: zeigt API-Keys und Sync-Status (empfangene Updates)."""
    if not current_user.is_superadmin:
        abort(403)
    from flask import current_app
    keys = {
        "LIVE_API_KEY":    current_app.config.get("LIVE_API_KEY", ""),
        "RESULTS_API_KEY": current_app.config.get("RESULTS_API_KEY", ""),
        "ADMIN_KEY":       current_app.config.get("ADMIN_KEY", ""),
    }
    # Letzte 10 Live-Updates (neueste zuerst) — mit geparstem Preview
    import json as _json2
    recent_live_raw = (
        db.session.execute(
            db.select(LiveUpdate).order_by(LiveUpdate.created_at.desc()).limit(10)
        ).scalars().all()
    )
    recent_live = []
    for upd in recent_live_raw:
        preview = ""
        try:
            p = _json2.loads(upd.payload_json or "{}")
            r = p.get("result") or {}
            dog = r.get("dog_name") or ""
            handler = r.get("handler_name") or ""
            run = p.get("run_name") or ""
            platz = r.get("platz")
            parts = []
            if run:
                parts.append(run)
            if dog:
                parts.append(dog)
            if handler:
                parts.append(f"/ {handler}")
            if platz:
                parts.append(f"Pl.{platz}")
            preview = " · ".join(parts)
        except Exception:
            pass
        recent_live.append({"upd": upd, "preview": preview})

    # Letzte 5 Result-Imports
    recent_imports = (
        db.session.execute(
            db.select(ResultImport).order_by(ResultImport.created_at.desc()).limit(5)
        ).scalars().all()
    )
    return render_template("club/admin_settings.html", keys=keys,
                           recent_live=recent_live, recent_imports=recent_imports)


# ---------------------------------------------------------------------------
# Veranstalter-Einstellungen (pro Organiser). Erweiterbar — V1: Bestätigungs-Policy.
# club_admin verwaltet die Veranstalter seines Vereins; Superadmin sieht ALLE.
# ---------------------------------------------------------------------------

def _organisers_for_current_user():
    """Liefert die Organiser-Query im Zugriffsbereich des Users (Superadmin = alle)."""
    from app.models import Organiser
    q = Organiser.query.order_by(Organiser.name)
    if current_user.is_superadmin:
        return q
    if not current_user.club_id:
        abort(403)
    return q.filter_by(club_id=current_user.club_id)


@club_bp.get("/organisers")
@login_required
def organiser_settings():
    """Veranstalter-Einstellungen: Liste mit editierbarer Bestätigungs-Policy."""
    if not current_user.can_manage_club:
        abort(403)
    organisers = _organisers_for_current_user().all()
    return render_template(
        "club/organiser_settings.html",
        organisers=organisers,
        policies=[(p.value, label) for p, label in (
            (ConfirmationPolicy.AUTO, _("Sofort bestätigt (mit der Anmeldung)")),
            (ConfirmationPolicy.ON_PAYMENT, _("Erst nach Zahlungseingang")),
            (ConfirmationPolicy.AFTER_DEADLINE, _("Zuteilung & Zahlung nach Anmeldeschluss (Warteliste)")),
        )],
        is_superadmin=current_user.is_superadmin,
    )


@club_bp.post("/organisers/<int:organiser_id>")
@login_required
def organiser_settings_save(organiser_id):
    """Speichert die Einstellungen eines Veranstalters (Scope-geprüft)."""
    if not current_user.can_manage_club:
        abort(403)
    from app.models import Organiser
    organiser = db.session.get(Organiser, organiser_id)
    if not organiser:
        abort(404)
    # Zugriffsschutz: Nicht-Superadmin darf nur eigene Vereins-Veranstalter ändern
    if not current_user.is_superadmin and organiser.club_id != current_user.club_id:
        abort(403)

    policy_val = request.form.get("default_confirmation_policy")
    if policy_val not in {p.value for p in ConfirmationPolicy}:
        flash(_("Ungültige Auswahl."), "warning")
        return redirect(url_for("club.organiser_settings"))
    organiser.default_confirmation_policy = ConfirmationPolicy(policy_val)

    # Standard-Zahlungsfrist (Tage ab Zuteilung). Leer/ungültig → Default 7.
    deadline_raw = (request.form.get("default_payment_deadline_days") or "").strip()
    try:
        deadline_val = int(deadline_raw)
    except (TypeError, ValueError):
        deadline_val = 7
    organiser.default_payment_deadline_days = min(max(deadline_val, 1), 90)

    # Bankangaben für den Swiss-QR-Zahlcode (leer = kein QR in der Bestätigungsmail)
    def _clean(key, limit):
        return (request.form.get(key) or "").strip()[:limit] or None

    organiser.payment_iban = (request.form.get("payment_iban") or "").replace(" ", "").upper().strip()[:34] or None
    organiser.payment_creditor_name = _clean("payment_creditor_name", 70)
    organiser.payment_creditor_address = _clean("payment_creditor_address", 70)
    organiser.payment_creditor_postal_code = _clean("payment_creditor_postal_code", 16)
    organiser.payment_creditor_city = _clean("payment_creditor_city", 35)
    organiser.payment_creditor_country = (
        (request.form.get("payment_creditor_country") or "CH").strip().upper()[:2] or "CH"
    )

    db.session.commit()
    flash(_("Einstellungen für «%(name)s» gespeichert.", name=organiser.name), "success")
    return redirect(url_for("club.organiser_settings"))


@club_bp.get("/reservations/ready")
@login_required
def reservation_ready_list():
    """Superadmin-Seite: AdminPortal-Reservationen, die zum Eröffnen eines
    Portal-Turniers freigeschaltet sind (Gate s. _ready_to_open_reservations).
    Verlinkt pro Reservation auf das Neu-Turnier-Formular (AIS vorbefüllt) bzw.
    das bereits eröffnete Event. Self-Service vorerst superadmin-only."""
    if not current_user.is_superadmin:
        abort(403)
    reservations = _ready_to_open_reservations()
    open_res = [r for r in reservations if not r.get("portal_event_id")]
    opened_res = [r for r in reservations if r.get("portal_event_id")]
    return render_template("club/reservation_ready_list.html",
                           open_res=open_res, opened_res=opened_res)


# Benutzerverwaltung — club_admin oder superadmin
# ---------------------------------------------------------------------------

def _assert_member_management_access():
    """Mitgliederverwaltung ist fuer Club-Admins vorerst ausgeblendet (schnellerer
    Rollout der Veranstalter-Umgebung) — Superadmin (eigene Benutzerverwaltung
    ueber alle Vereine) ist davon immer ausgenommen."""
    from flask import current_app
    if not current_user.is_superadmin and not current_app.config.get("ORGANIZER_MEMBER_MANAGEMENT_ENABLED"):
        abort(404)


@club_bp.get("/users")
@club_admin_required
def users():
    _assert_member_management_access()
    if current_user.is_superadmin:
        # Superadmin sieht alle Benutzer
        members = (
            db.session.execute(
                db.select(User).order_by(User.last_name, User.first_name)
            ).scalars().all()
        )
    else:
        members = (
            db.session.execute(
                db.select(User)
                .filter_by(club_id=current_user.club_id)
                .order_by(User.last_name, User.first_name)
            ).scalars().all()
        )
    return render_template("club/users.html", members=members)


@club_bp.get("/users/add")
@club_bp.post("/users/add")
@club_admin_required
def add_user():
    _assert_member_management_access()
    form = AddUserForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        existing = db.session.execute(
            db.select(User).filter_by(email=email)
        ).scalar_one_or_none()

        if existing:
            flash(_("Diese E-Mail-Adresse ist bereits registriert."), "danger")
        else:
            user = User(
                email=email,
                first_name=form.first_name.data.strip(),
                last_name=form.last_name.data.strip(),
                role=form.role.data,
                club_id=current_user.club_id,  # None bei superadmin
                is_active=True,
            )
            user.set_password(form.password.data)
            db.session.add(user)
            db.session.commit()
            flash(_("Benutzer %(name)s wurde erstellt.", name=user.full_name), "success")
            return redirect(url_for("club.users"))

    return render_template("club/add_user.html", form=form)


@club_bp.post("/users/<int:user_id>/deactivate")
@club_admin_required
def deactivate_user(user_id):
    _assert_member_management_access()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)
    # club_admin darf nur eigene Vereinsmitglieder verwalten
    if not current_user.is_superadmin and user.club_id != current_user.club_id:
        abort(404)
    if user.id == current_user.id:
        flash(_("Du kannst deinen eigenen Account nicht deaktivieren."), "danger")
        return redirect(url_for("club.users"))
    if user.is_superadmin:
        flash(_("Superadmin-Accounts können nicht deaktiviert werden."), "danger")
        return redirect(url_for("club.users"))

    user.is_active = False
    db.session.commit()
    flash(_("%(name)s wurde deaktiviert.", name=user.full_name), "success")
    return redirect(url_for("club.users"))


@club_bp.post("/users/<int:user_id>/activate")
@club_admin_required
def activate_user(user_id):
    _assert_member_management_access()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)
    if not current_user.is_superadmin and user.club_id != current_user.club_id:
        abort(404)
    user.is_active = True
    db.session.commit()
    flash(_("%(name)s wurde aktiviert.", name=user.full_name), "success")
    return redirect(url_for("club.users"))


@club_bp.get("/users/<int:user_id>/password")
@club_bp.post("/users/<int:user_id>/password")
@club_admin_required
def reset_password(user_id):
    _assert_member_management_access()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)
    if not current_user.is_superadmin and user.club_id != current_user.club_id:
        abort(404)

    form = ChangePasswordForm()
    if form.validate_on_submit():
        user.set_password(form.password.data)
        db.session.commit()
        flash(_("Passwort für %(name)s wurde geändert.", name=user.full_name), "success")
        return redirect(url_for("club.users"))

    return render_template("club/reset_password.html", form=form, member=user)


# ---------------------------------------------------------------------------
# Turnierverwaltung — alle angemeldeten Benutzer mit Club
# ---------------------------------------------------------------------------

def _assert_event_access(event):
    """Stellt sicher, dass der aktuelle User auf dieses Turnier zugreifen darf."""
    if current_user.is_superadmin:
        return
    if not current_user.club_id:
        abort(403)
    # Check access via organiser (new model) or fall back to organiser_club_id (legacy)
    organiser_club_id = event.organiser.club_id if event.organiser else event.organiser_club_id
    if organiser_club_id != current_user.club_id:
        abort(403)


def _ais_turniernummer_conflict(ais_value, exclude_event_id=None):
    """Gibt das andere Event zurück, das dieselbe AIS-Turniernummer trägt
    (sonst None) — ais_turniernummer ist DB-seitig unique, ein Konflikt würde
    beim Commit sonst als unbehandelter IntegrityError (500) auffliegen."""
    if ais_value is None:
        return None
    q = db.select(Event).filter(Event.ais_turniernummer == ais_value)
    if exclude_event_id is not None:
        q = q.filter(Event.id != exclude_event_id)
    return db.session.execute(q).scalars().first()


def _result_is_eliminated(r) -> bool:
    """DIS/ABR/DNS oder explizit eliminiert → Lauf ist nicht gewertet."""
    status = (getattr(r, "status", None) or "")
    return bool(getattr(r, "eliminated", False)) or status in ("DIS", "ABR", "DNS")


def _result_sort_key(r):
    """Gewertete Läufe nach Rang zuerst, eliminierte ans Listenende."""
    rank = r.rank if getattr(r, "rank", None) is not None else 10 ** 9
    return (1 if _result_is_eliminated(r) else 0, rank)


_CATEGORY_ORDER_FULL = {"Large": 0, "Intermediate": 1, "Medium": 2, "Small": 3}


def _result_class_order_key(r):
    """Reihenfolge der Ergebnis-Klassen-Gruppen: Ring, Disziplin, Kategorie
    (L→I→M→S statt alphabetisch I-L-M-S), Klasse, Rang.

    Result.category_code hält Vollnamen ("Large" …); Codes ("L") als Fallback."""
    cat = r.category_code or ""
    cat_rank = _CATEGORY_ORDER_FULL.get(cat, _CATEGORY_SORT.get(cat, 9))
    rank = r.rank if getattr(r, "rank", None) is not None else 10 ** 9
    return (r.ring or "", r.discipline or "", cat_rank, r.class_level or 0, rank)


def _fill_club_choices(form):
    """Befüllt form.club_id.choices für Superadmin."""
    clubs = db.session.execute(db.select(Club).order_by(Club.name)).scalars().all()
    form.club_id.choices = [(0, "— Verein wählen —")] + [(c.id, c.name) for c in clubs]


def _filter_special_ruleset_choices(form, club_id, keep_value=None):
    """
    Beschränkt form.special_ruleset.choices auf Rulesets, die für diesen Verein
    freigegeben sind (Superadmin sieht immer alle). Muss vor validate_on_submit()
    aufgerufen werden, damit WTForms nicht freigegebene Werte serverseitig ablehnt.

    `keep_value` ist der aktuell in der DB gespeicherte Wert (nicht form.data! Bei
    POST enthält form.data bereits den eingereichten, ggf. manipulierten Wert).
    Er bleibt immer in den Choices — sonst würde eine nachträglich entzogene
    Freigabe das Speichern des gesamten Event-Formulars blockieren, nicht nur die
    Neuwahl des Rulesets.
    """
    if current_user.is_superadmin:
        return
    form.special_ruleset.choices = [
        (code, label) for code, label in form.special_ruleset.choices
        if not code or code == keep_value or Event.special_ruleset_allows_club(code, club_id)
    ]


@club_bp.post("/events/create-test")
@login_required
def create_test_event_web():
    """Erstellt eine Testveranstaltung mit Standardläufen direkt aus dem Dashboard."""
    from flask import current_app
    if not current_app.config.get("DEBUG_TOOLS_ENABLED"):
        abort(404)
    if not current_user.is_superadmin:
        abort(403)

    from datetime import date, timedelta
    from .schedule_utils import ring_names as _ring_names
    from app.models import (EventRun, Registration, RegistrationStatus,
                             Person, Dog, DogOwner, DogOwnerRole, LicenseKind,
                             TkaMasterStatus)

    name     = (request.form.get("name") or "Testturnier").strip()
    count    = max(1, min(50, request.form.get("count", 5, type=int)))
    club_id  = request.form.get("club_id", type=int) or None
    starts   = datetime.combine(date.today() + timedelta(days=7),
                                datetime.min.time())

    _CAT_MAP = {"L": "Large", "I": "Intermediate", "M": "Medium", "S": "Small"}
    _FIRST   = ["Anna","Lea","Sara","Laura","Nina","Julia","Maria","Sandra",
                "Klaus","Thomas","Peter","Stefan","Markus","Daniel","Michael","Andreas"]
    _LAST    = ["Müller","Meier","Schmid","Fischer","Weber","Keller","Huber",
                "Wolf","Zimmermann","Baumann","Moser","Frei","Brunner","Steiner"]
    _DOGS    = ["Ace","Bella","Charlie","Daisy","Echo","Finn","Grace","Hunter",
                "Ivy","Jake","Kira","Leo","Maya","Neo","Oreo","Pepper",
                "Quinn","Rex","Sky","Tara","Uma","Vega","Wren","Xena"]

    event = Event(
        name=name, starts_at=starts, ends_at=starts,
        status="open", is_test=True,
        organiser_club_id=club_id, type="regular", ring_count=1,
    )
    db.session.add(event)
    db.session.flush()

    # Alle Standard-Läufe anlegen (Agility + Jumping, alle Kategorien, Kl.1–3)
    run_count = 0
    for discipline in ("agility", "jumping"):
        for cat in ("L", "I", "M", "S"):
            for kl in (1, 2, 3):
                db.session.add(EventRun(event_id=event.id, run_type=discipline,
                                        category=cat, class_level=kl))
                run_count += 1
    db.session.flush()

    # Anmeldungen: eine pro (Kategorie, Klasse) — gilt für alle Disziplinen
    # (Agility + Jumping teilen sich denselben Teilnehmerkreis pro Kat./Klasse)
    n = 0
    for cat in ("L", "I", "M", "S"):
        for kl in (1, 2, 3):
            category_code = _CAT_MAP.get(cat, cat)
            for _i in range(count):
                n += 1
                person = Person(
                    first_name=_FIRST[(n - 1) % len(_FIRST)],
                    last_name=_LAST[(n - 1) % len(_LAST)],
                    email=f"test{n}@test.invalid",
                    external_id=f"TEST_{event.id}_{n:04d}",
                )
                db.session.add(person)
                db.session.flush()

                dog = Dog(
                    name=_DOGS[(n - 1) % len(_DOGS)],
                    license_no=f"TST-E{event.id:04d}N{n:05d}",
                    license_kind=LicenseKind.FOREIGN,
                    category=cat, class_level=kl,
                    tka_master_status=TkaMasterStatus.NOT_REQUIRED,
                    external_id=f"TESTDOG_{event.id}_{n:04d}",
                )
                db.session.add(dog)
                db.session.flush()

                db.session.add(DogOwner(dog_id=dog.id, person_id=person.id,
                                        role=DogOwnerRole.OWNER))
                db.session.add(Registration(
                    event_id=event.id, dog_id=dog.id, handler_id=person.id,
                    category_code=category_code, class_level=kl,
                    status=RegistrationStatus.CONFIRMED,
                    external_id=f"TESTREG_{event.id}_{n:04d}",
                ))

    db.session.commit()
    flash(_(
        "Testturnier «%(name)s» erstellt: %(runs)s Läufe, %(regs)s Anmeldungen.",
        name=name, runs=run_count, regs=n
    ), "success")
    return redirect(url_for("club.event_detail", event_id=event.id))


@club_bp.get("/events/new")
@club_bp.post("/events/new")
@club_admin_required
def event_new():
    form = EventForm()
    # Vorbefüllung aus der TKAMO-Agenda (Link „Turnier anlegen" → ?ais=…).
    # Das Formular lädt die restlichen Felder dann automatisch per „Von TKAMO laden".
    if request.method == "GET" and request.args.get("ais", type=int):
        form.ais_turniernummer.data = request.args.get("ais", type=int)
    # Eröffnung aus einer freigeschalteten AdminPortal-Reservation (Freischaltungs-
    # Liste → ?reservation=…). ID als Hidden-Feld durch den POST tragen, damit das
    # neue Event danach mit der Reservation verknüpft wird (portal_event_id-Rücklink).
    reservation_id = request.values.get("reservation", type=int)
    if current_user.is_superadmin:
        _fill_club_choices(form)
    else:
        del form.club_id  # Feld nicht anzeigen/validieren
        _filter_special_ruleset_choices(form, current_user.club_id)
    if form.validate_on_submit():
        conflict = _ais_turniernummer_conflict(form.ais_turniernummer.data or None)
        if conflict:
            form.ais_turniernummer.errors.append(
                _("AIS-Nummer %(ais)s ist bereits für «%(name)s» vergeben.",
                  ais=form.ais_turniernummer.data, name=conflict.name)
            )
            return render_template("club/event_form.html", form=form, event=None,
                                   is_superadmin=current_user.is_superadmin,
                                   prefill_reservation_id=reservation_id)
        if current_user.is_superadmin:
            club_id = form.club_id.data if form.club_id.data != 0 else None
        else:
            club_id = current_user.club_id
        starts = datetime.combine(form.starts_at.data, datetime.min.time())
        ends = (
            datetime.combine(form.ends_at.data, datetime.min.time())
            if form.ends_at.data else None
        )
        close_at = (
            datetime.combine(form.registration_close_at.data, datetime.max.time().replace(microsecond=0))
            if form.registration_close_at.data else None
        )
        open_at = (
            datetime.combine(form.registration_open_at.data, datetime.min.time())
            if form.registration_open_at.data else None
        )
        event = Event(
            ais_turniernummer=form.ais_turniernummer.data or None,
            ais_turniernummer_extra=form.ais_turniernummer_extra.data.strip() if form.ais_turniernummer_extra.data else None,
            name=form.name.data.strip(),
            location=form.location.data.strip() if form.location.data else None,
            starts_at=starts,
            ends_at=ends,
            registration_open_at=open_at,
            registration_close_at=close_at,
            pruefungsleiter=form.pruefungsleiter.data.strip() if form.pruefungsleiter.data else None,
            max_participants=form.max_participants.data or None,
            entry_fee=form.entry_fee.data or None,
            surcharge_skbs_sm=form.surcharge_skbs_sm.data or None,
            surcharge_fmbb=form.surcharge_fmbb.data or None,
            surcharge_bccs_sm=form.surcharge_bccs_sm.data or None,
            allows_bitches_in_season=form.allows_bitches_in_season.data,
            bitches_in_season_start_last=form.bitches_in_season_start_last.data,
            registration_external=form.registration_external.data,
            registration_url=form.registration_url.data.strip() if form.registration_url.data else None,
            notes_public=form.notes_public.data.strip() if form.notes_public.data else None,
            is_test=form.is_test.data,
            is_published=not form.is_test.data,
            organiser_club_id=club_id,
            confirmation_policy=(ConfirmationPolicy(form.confirmation_policy.data)
                                 if form.confirmation_policy.data else None),
            # None = Veranstalter-Default erben (Feld aktuell nicht im Event-Formular;
            # die Frist wird pro Veranstalter unter /club/organisers gepflegt).
            payment_deadline_days=form.payment_deadline_days.data or None,
            type="regular",
            status="draft",
        )
        db.session.add(event)
        db.session.commit()
        flash(_("Turnier «%(name)s» wurde erstellt.", name=event.name), "success")
        # Rücklink zur freigeschalteten Reservation (setzt event.reservation_id
        # + meldet portal_event_id ans AdminPortal). Nur Superadmin (die
        # Freischaltungs-Liste ist superadmin-only). Scheitert die AdminPortal-
        # Meldung, bleibt das Turnier bestehen, nur ohne Reservation-Link.
        if reservation_id and current_user.is_superadmin:
            from app.services.reservation_sync import link_existing_reservation
            ok, msg = link_existing_reservation(event, reservation_id)
            if ok:
                db.session.commit()
                flash(_("Mit Reservation #%(id)s verknüpft.", id=reservation_id), "success")
            else:
                db.session.rollback()
                flash(_("Turnier erstellt, aber Reservation-Verknüpfung fehlgeschlagen: %(err)s", err=msg), "warning")
        return redirect(url_for("club.event_detail", event_id=event.id))
    return render_template("club/event_form.html", form=form, event=None,
                           is_superadmin=current_user.is_superadmin,
                           prefill_reservation_id=reservation_id)


def _existing_ais_numbers() -> set:
    """Alle AIS-Turniernummern, die im AgilityPortal bereits als Event existieren
    (Haupt- + Mehrtage-Zusatznummern) — um Agenda-Einträge auszublenden, für die
    schon ein Turnier angelegt ist."""
    known = set()
    for primary, extra in db.session.query(Event.ais_turniernummer,
                                           Event.ais_turniernummer_extra).all():
        if primary:
            known.add(primary)
        if extra:
            for part in str(extra).split(","):
                part = part.strip()
                if part.isdigit():
                    known.add(int(part))
    return known


@club_bp.get("/agenda")
@club_admin_required
def agenda():
    """TKAMO-Agenda (zentral vom AdminPortal geliefert) für einen Ort — mit
    direktem „Turnier anlegen" für Einträge, die hier noch kein Event sind."""
    from flask import current_app
    import requests

    ort = (request.args.get("ort") or "Münsingen").strip()
    show_all = request.args.get("alle") == "1"
    base = current_app.config.get("WEBSITE_API_URL", "").rstrip("/")
    token = current_app.config.get("WEBSITE_API_TOKEN", "")

    entries, error = [], None
    if not base or not token:
        error = _("AdminPortal-API nicht konfiguriert (WEBSITE_API_URL/TOKEN).")
    else:
        try:
            resp = requests.get(
                f"{base}/api/agenda", params={"ort": ort},
                headers={"Authorization": f"Bearer {token}"}, timeout=20,
            )
            resp.raise_for_status()
            data = resp.json()
            entries = data.get("entries", []) or []
            error = data.get("error")  # Scrape-Fehler, den das AdminPortal meldet
        except requests.RequestException as exc:
            error = _("AdminPortal nicht erreichbar: %(err)s", err=str(exc))

    existing = _existing_ais_numbers()
    rows, hidden = [], 0
    for e in entries:
        exists_here = e.get("ais") in existing
        if exists_here and not show_all:
            hidden += 1
            continue
        rows.append({**e, "exists_here": exists_here})

    return render_template("club/agenda.html", rows=rows, ort=ort, error=error,
                           hidden=hidden, show_all=show_all)


_CATEGORY_SORT = {"L": 0, "I": 1, "M": 2, "S": 3}


@club_bp.post("/events/<int:event_id>/duplicate-as-test")
@login_required
def event_duplicate_as_test(event_id):
    """Erzeugt eine Testkopie eines Turniers (is_test=True) inkl. Läufe,
    Richter, Zeitplan und Anmeldungen — für gefahrlose Startlisten- und
    Ablauf-Tests, ohne das Original zu berühren.

    Nicht kopiert: Startnummern (werden im Test neu vergeben), Ergebnis-Importe,
    sowie alle eindeutigen Kennungen (external_id, AIS-Nummer).
    """
    source = db.session.get(Event, event_id)
    if not source:
        abort(404)
    _assert_event_access(source)

    copy = Event(
        name=f"{source.name} (TEST)",
        location=source.location,
        starts_at=source.starts_at,
        ends_at=source.ends_at,
        type=source.type,
        special_ruleset=source.special_ruleset,
        status=source.status,
        organiser_club_id=source.organiser_club_id,
        pruefungsleiter=source.pruefungsleiter,
        allows_bitches_in_season=source.allows_bitches_in_season,
        bitches_in_season_start_last=source.bitches_in_season_start_last,
        ring_count=source.ring_count,
        ring_start_times=source.ring_start_times,
        is_breed_restricted=source.is_breed_restricted,
        registration_open_at=source.registration_open_at,
        registration_close_at=source.registration_close_at,
        registration_external=source.registration_external,
        registration_url=source.registration_url,
        max_participants=source.max_participants,
        entry_fee=source.entry_fee,
        surcharge_skbs_sm=source.surcharge_skbs_sm,
        surcharge_fmbb=source.surcharge_fmbb,
        surcharge_bccs_sm=source.surcharge_bccs_sm,
        notes_public=source.notes_public,
        startnumber_schema=source.startnumber_schema,
        run_time_config=source.run_time_config,
        event_logo_filename=source.event_logo_filename,
        club_logo_filename=source.club_logo_filename,
        ais_turniernummer_extra=source.ais_turniernummer_extra,
        is_test=True,
        is_published=False,
        startlist_public=False,
        schedule_public=False,
        results_public=False,
    )
    db.session.add(copy)
    db.session.flush()

    # Läufe (Mapping source-run-id → copy-run-id für die Zeitplan-Verknüpfung)
    run_map = {}
    for r in source.runs:
        nr = EventRun(
            event_id=copy.id, run_type=r.run_type, category=r.category,
            class_level=r.class_level, is_final=r.is_final, judge_id=r.judge_id,
            label_suffix=r.label_suffix,
        )
        db.session.add(nr)
        db.session.flush()
        run_map[r.id] = nr.id

    # Anwesende Richter
    for ej in source.event_judges:
        db.session.add(EventJudge(event_id=copy.id, judge_id=ej.judge_id))

    # Zeitplan-Blöcke (event_run_id auf die Kopie umbiegen)
    source_blocks = db.session.execute(
        db.select(ScheduleBlock).filter_by(event_id=source.id)
    ).scalars().all()
    for b in source_blocks:
        db.session.add(ScheduleBlock(
            event_id=copy.id, ring=b.ring, block_type=b.block_type,
            discipline=b.discipline, category_code=b.category_code,
            class_level=b.class_level, duration_minutes=b.duration_minutes,
            skip_changeover=b.skip_changeover, skip_briefing=b.skip_briefing,
            force_new_group=b.force_new_group,
            participant_count_override=b.participant_count_override,
            event_run_id=run_map.get(b.event_run_id),
            title=b.title, notes=b.notes, sort_index=b.sort_index,
        ))

    # Anmeldungen (ohne Startnummern/eindeutige IDs)
    source_regs = db.session.execute(
        db.select(Registration).filter_by(event_id=source.id)
        .filter(Registration.status != RegistrationStatus.CANCELLED)
    ).scalars().all()
    for reg in source_regs:
        db.session.add(Registration(
            event_id=copy.id, dog_id=reg.dog_id, handler_id=reg.handler_id,
            category_code=reg.category_code, class_level=reg.class_level,
            status=reg.status, club_name=reg.club_name,
            is_in_season=reg.is_in_season, bccs_sm=reg.bccs_sm,
        ))

    db.session.commit()
    flash(_(
        "Testkopie «%(name)s» erstellt: %(runs)s Läufe, %(regs)s Anmeldungen. "
        "Startnummern bitte in der Kopie neu vergeben.",
        name=copy.name, runs=len(run_map), regs=len(source_regs),
    ), "success")
    return redirect(url_for("club.event_detail", event_id=copy.id))


@club_bp.get("/events/<int:event_id>")
@login_required
def event_detail(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    run_form = EventRunForm()
    # Läufe in Reihenfolge L→I→M→S sortieren
    sorted_runs = sorted(
        event.runs,
        key=lambda r: (r.run_type, _CATEGORY_SORT.get(r.category, 9), r.class_level or 0)
    )
    # Alle verfügbaren Richter (für das Hinzufügen-Dropdown)
    present_judge_ids = {ej.judge_id for ej in event.event_judges}
    all_judges = db.session.execute(
        db.select(Judge).order_by(Judge.last_name, Judge.first_name)
    ).scalars().all()
    available_judges = [j for j in all_judges if j.id not in present_judge_ids]
    # Anmeldungen für Veranstalter
    registrations = db.session.execute(
        db.select(Registration).filter_by(event_id=event_id)
        .filter(Registration.status != RegistrationStatus.CANCELLED)
        .order_by(Registration.category_code, Registration.class_level)
    ).scalars().all() if not current_user.is_handler_role else []
    # Stornierte Anmeldungen separat (zum endgültigen Löschen, z.B. nach Testläufen)
    cancelled_registrations = db.session.execute(
        db.select(Registration).filter_by(event_id=event_id, status=RegistrationStatus.CANCELLED)
        .order_by(Registration.category_code, Registration.class_level)
    ).scalars().all() if not current_user.is_handler_role else []
    # Im Event bereits vorkommende Handler (für "Hundeführer wechseln"-Dropdown)
    event_handlers = sorted(
        {reg.handler for reg in registrations if reg.handler},
        key=lambda p: (p.last_name, p.first_name)
    )
    # Vereine (für "Verein"-Dropdown beim manuellen Hinzufügen)
    clubs = db.session.execute(db.select(Club).order_by(Club.name)).scalars().all()
    # body_md-Vorschau für Website-Sync-Sektion
    try:
        from app.services.website_sync import generate_body_md
        body_md_preview = generate_body_md(event)
    except Exception:
        body_md_preview = ""
    # Reservation-Gruppierung (Mehr-Turnier-Reservation)
    reservation_group = []          # andere Turniere, die dieselbe Reservation teilen
    reservation_candidates = []     # Turniere mit Reservation, denen man sich anhängen kann
    from app.models import Organiser
    res_scope = db.select(Event).filter(Event.id != event.id)
    if not current_user.is_superadmin:
        # Match Events from same organiser (via new organiser_id or legacy organiser_club_id)
        event_org_club = event.organiser.club_id if event.organiser else event.organiser_club_id
        res_scope = res_scope.join(Organiser, Event.organiser_id == Organiser.id, isouter=True).filter(
            (Organiser.club_id == event_org_club) | (Event.organiser_club_id == event_org_club)
        )
    if event.reservation_id:
        reservation_group = db.session.execute(
            res_scope.filter(Event.reservation_id == event.reservation_id)
            .order_by(case((Event.starts_at.is_(None), 1), else_=0),
                      Event.starts_at.asc(), Event.id.asc())
        ).scalars().all()
    else:
        reservation_candidates = db.session.execute(
            res_scope.filter(Event.reservation_id.isnot(None))
            .order_by(Event.starts_at.desc(), Event.id.desc())
        ).scalars().all()
    from app.services.event_checklist import (event_checklist,
                                               event_export_blockers, judges_available)
    checklist = event_checklist(event)
    return render_template("club/event_detail.html", event=event, run_form=run_form,
                           sorted_runs=sorted_runs, available_judges=available_judges,
                           registrations=registrations, cancelled_registrations=cancelled_registrations,
                           event_handlers=event_handlers, clubs=clubs,
                           body_md_preview=body_md_preview,
                           reservation_group=reservation_group,
                           reservation_candidates=reservation_candidates,
                           checklist=checklist,
                           export_blockers=event_export_blockers(event),
                           judges_available=judges_available())


@club_bp.post("/events/<int:event_id>/checklist/toggle")
@login_required
def event_checklist_toggle(event_id):
    """Optionalen Checklisten-Schritt als übersprungen / doch zu erfassen markieren.
    PFLICHT-Schritte sind nicht überspringbar (set_step_skipped lehnt sie ab)."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    from app.services.event_checklist import set_step_skipped
    key = (request.form.get("step") or "").strip()
    skipped = bool(request.form.get("skipped", type=int))
    if set_step_skipped(event, key, skipped):
        db.session.commit()
    else:
        flash(_("Unbekannter oder nicht überspringbarer Checklisten-Schritt."), "warning")
    return redirect(url_for("club.event_detail", event_id=event_id) + "#checklist")


@club_bp.post("/events/<int:event_id>/judges/add")
@login_required
def event_judge_add(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    judge_id = request.form.get("judge_id", type=int)
    if judge_id:
        existing = db.session.execute(
            db.select(EventJudge).filter_by(event_id=event_id, judge_id=judge_id)
        ).scalar_one_or_none()
        if not existing:
            db.session.add(EventJudge(event_id=event_id, judge_id=judge_id))
            db.session.commit()
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/judges/<int:judge_id>/remove")
@login_required
def event_judge_remove(event_id, judge_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    ej = db.session.execute(
        db.select(EventJudge).filter_by(event_id=event_id, judge_id=judge_id)
    ).scalar_one_or_none()
    if ej:
        # Läufe dieses Richters auf "nicht zugewiesen" setzen
        for run in event.runs:
            if run.judge_id == judge_id:
                run.judge_id = None
        db.session.delete(ej)
        db.session.commit()
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/delete")
@login_required
def event_delete(event_id):
    if not current_user.is_superadmin:
        abort(403)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)

    # Alle event-abhängigen Zeilen in FK-sicherer Reihenfolge löschen.
    # Viele event_id-FKs haben KEIN ON DELETE CASCADE (nur EventRun/EventJudge sind
    # ORM-cascaded), und Bulk-DELETE umgeht die ORM-Cascade — daher explizit, Kinder zuerst.
    reg_ids = db.select(Registration.id).where(Registration.event_id == event_id).scalar_subquery()
    batch_ids = db.select(TkaExportBatch.id).where(TkaExportBatch.event_id == event_id).scalar_subquery()
    import_ids = db.select(TkaImport.id).where(TkaImport.batch_id.in_(batch_ids)).scalar_subquery()
    ri_ids = db.select(ResultImport.id).where(ResultImport.event_id == event_id).scalar_subquery()
    qr_ids = db.select(CupQualificationRun.id).where(CupQualificationRun.event_id == event_id).scalar_subquery()

    # TKA-Historie (event-scoped über die Export-Batches; Batch.event_id verweist aufs Event)
    db.session.execute(db.delete(TkaFinding).where(db.or_(
        TkaFinding.tka_import_id.in_(import_ids),
        TkaFinding.registration_id.in_(reg_ids),
    )))
    db.session.execute(db.delete(TkaImport).where(TkaImport.batch_id.in_(batch_ids)))
    db.session.execute(db.delete(TkaExportRow).where(db.or_(
        TkaExportRow.batch_id.in_(batch_ids),
        TkaExportRow.registration_id.in_(reg_ids),
    )))
    db.session.execute(db.delete(TkaExportBatch).where(TkaExportBatch.event_id == event_id))

    # Ergebnisse (Result + Document hängen an ResultImport; Kinder zuerst)
    db.session.execute(db.delete(Result).where(db.or_(
        Result.event_id == event_id,
        Result.result_import_id.in_(ri_ids),
    )))
    db.session.execute(db.delete(Document).where(Document.result_import_id.in_(ri_ids)))
    db.session.execute(db.delete(ResultImport).where(ResultImport.event_id == event_id))
    db.session.execute(db.delete(ResultPDF).where(ResultPDF.event_id == event_id))

    # Live-Daten / Export-Logs / Finalisten
    db.session.execute(db.delete(LiveUpdate).where(LiveUpdate.event_id == event_id))
    db.session.execute(db.delete(ExchangeExportLog).where(ExchangeExportLog.event_id == event_id))
    db.session.execute(db.delete(EventFinalist).where(EventFinalist.event_id == event_id))

    # Cup-Verknüpfungen (nur die Verknüpfung entfernen, nicht den Cup selbst)
    db.session.execute(db.delete(CupQualifiedTeam).where(CupQualifiedTeam.qual_run_id.in_(qr_ids)))
    db.session.execute(db.delete(CupQualificationRun).where(CupQualificationRun.event_id == event_id))
    db.session.execute(db.delete(CupEvent).where(CupEvent.event_id == event_id))

    # Startnummern -> Anmeldungen -> Zeitplan
    db.session.execute(db.delete(StartNumber).where(StartNumber.event_id == event_id))
    db.session.execute(db.delete(Registration).where(Registration.event_id == event_id))
    db.session.execute(db.delete(ScheduleBlock).where(ScheduleBlock.event_id == event_id))

    name = event.name
    db.session.delete(event)   # cascaded: EventRun, EventJudge
    db.session.commit()
    flash(_("Turnier «%(name)s» wurde gelöscht.", name=name), "success")
    return redirect(url_for("club.dashboard"))


@club_bp.get("/tkamo/<ais>")
@login_required
def tkamo_proxy(ais):
    """Server-seitiger Proxy zum TKAMO-Endpunkt des AdminPortals.

    Der Browser darf admin.z-b.tech nicht direkt cross-origin abfragen (AdminPortal
    sendet kein Access-Control-Allow-Origin), daher holt der Server die Daten
    server-zu-server (kein CORS) und reicht die JSON-Antwort unverändert durch.
    """
    from flask import current_app
    import requests
    if not ais.isdigit():
        return Response(_json.dumps({"error": str(_("Ungültige AIS-Nummer"))}),
                        status=400, mimetype="application/json")
    try:
        r = requests.get(f"https://admin.z-b.tech/api/tkamo/{ais}", timeout=15)
        return Response(r.content, status=r.status_code,
                        mimetype=r.headers.get("Content-Type", "application/json"))
    except requests.RequestException as e:
        current_app.logger.warning("TKAMO-Proxy: AdminPortal nicht erreichbar: %s", e)
        return Response(_json.dumps({"error": str(_("AdminPortal nicht erreichbar"))}),
                        status=502, mimetype="application/json")


@club_bp.get("/events/<int:event_id>/edit")
@club_bp.post("/events/<int:event_id>/edit")
@login_required
def event_edit(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    form = EventForm(obj=event)
    if current_user.is_superadmin:
        _fill_club_choices(form)
    else:
        del form.club_id
        _filter_special_ruleset_choices(form, current_user.club_id, keep_value=event.special_ruleset)
    # DateField erwartet date, nicht datetime
    if request.method == "GET":
        form.starts_at.data = event.starts_at.date() if event.starts_at else None
        form.ends_at.data = event.ends_at.date() if event.ends_at else None
        form.registration_open_at.data = event.registration_open_at.date() if event.registration_open_at else None
        form.registration_close_at.data = event.registration_close_at.date() if event.registration_close_at else None
        form.confirmation_policy.data = (event.confirmation_policy.value
                                         if event.confirmation_policy else "")
        if current_user.is_superadmin:
            form.club_id.data = event.organiser_club_id or 0
            # evaluations aus kommagetrennte Zeichenkette in Checkboxen laden
            if event.evaluations:
                evals = {e.strip() for e in event.evaluations.split(',')}
                form.evaluations.data = 'skbs_sm' in evals
                form.evaluations_fmbb.data = 'fmbb_quali' in evals
                form.evaluations_bccs.data = 'bccs_sm' in evals
    if form.validate_on_submit():
        conflict = _ais_turniernummer_conflict(form.ais_turniernummer.data or None, exclude_event_id=event.id)
        if conflict:
            form.ais_turniernummer.errors.append(
                _("AIS-Nummer %(ais)s ist bereits für «%(name)s» vergeben.",
                  ais=form.ais_turniernummer.data, name=conflict.name)
            )
            return render_template("club/event_form.html", form=form, event=event,
                                   is_superadmin=current_user.is_superadmin)
        event.ais_turniernummer = form.ais_turniernummer.data or None
        event.ais_turniernummer_extra = form.ais_turniernummer_extra.data.strip() if form.ais_turniernummer_extra.data else None
        event.name = form.name.data.strip()
        event.location = form.location.data.strip() if form.location.data else None
        event.starts_at = datetime.combine(form.starts_at.data, datetime.min.time())
        event.ends_at = (
            datetime.combine(form.ends_at.data, datetime.min.time())
            if form.ends_at.data else None
        )
        event.registration_open_at = (
            datetime.combine(form.registration_open_at.data, datetime.min.time())
            if form.registration_open_at.data else None
        )
        event.registration_close_at = (
            datetime.combine(form.registration_close_at.data, datetime.max.time().replace(microsecond=0))
            if form.registration_close_at.data else None
        )
        event.pruefungsleiter = form.pruefungsleiter.data.strip() if form.pruefungsleiter.data else None
        event.max_participants = form.max_participants.data or None
        event.entry_fee = form.entry_fee.data or None
        event.allows_bitches_in_season = form.allows_bitches_in_season.data
        event.bitches_in_season_start_last = form.bitches_in_season_start_last.data
        event.registration_external = form.registration_external.data
        event.registration_url = form.registration_url.data.strip() if form.registration_url.data else None
        event.notes_public = form.notes_public.data.strip() if form.notes_public.data else None
        event.is_test = form.is_test.data
        event.is_published = not form.is_test.data
        event.special_ruleset = form.special_ruleset.data or None
        event.confirmation_policy = (ConfirmationPolicy(form.confirmation_policy.data)
                                     if form.confirmation_policy.data else None)
        # None = Veranstalter-Default erben (Frist pro Veranstalter unter /club/organisers)
        event.payment_deadline_days = form.payment_deadline_days.data or None
        event.surcharge_skbs_sm = form.surcharge_skbs_sm.data or None
        event.surcharge_fmbb = form.surcharge_fmbb.data or None
        event.surcharge_bccs_sm = form.surcharge_bccs_sm.data or None
        if current_user.is_superadmin:
            if form.club_id.data != 0:
                # Find default organiser for selected club and link event
                from app.models import Organiser
                organiser = Organiser.query.filter_by(
                    club_id=form.club_id.data, slug='default', is_active=True
                ).first()
                event.organiser_id = organiser.id if organiser else None
                event.organiser_club_id = form.club_id.data  # Backward-compat
            else:
                event.organiser_id = None
                event.organiser_club_id = None
            # evaluations aus Checkboxen in kommagetrennte Zeichenkette konvertieren
            evals = []
            if form.evaluations.data:
                evals.append('skbs_sm')
            if form.evaluations_fmbb.data:
                evals.append('fmbb_quali')
            if form.evaluations_bccs.data:
                evals.append('bccs_sm')
            event.evaluations = ','.join(evals) if evals else None
        db.session.commit()
        flash(_("Turnier gespeichert."), "success")
        return redirect(url_for("club.event_detail", event_id=event.id))
    return render_template("club/event_form.html", form=form, event=event,
                           is_superadmin=current_user.is_superadmin)


# ---------------------------------------------------------------------------
# Turnier-Vorlagen (Veranstalter-Self-Service)
# ---------------------------------------------------------------------------

def _assert_template_access(tpl):
    """Nur der Veranstalter-Verein der Vorlage (oder Superadmin) darf sie nutzen."""
    if current_user.is_superadmin:
        return
    if not current_user.can_manage_club or not current_user.club_id \
            or tpl.organiser_club_id != current_user.club_id:
        abort(403)


@club_bp.get("/templates")
@club_admin_required
def template_list():
    if current_user.is_superadmin:
        templates = EventTemplate.query.order_by(EventTemplate.name).all()
    else:
        templates = (EventTemplate.query
                     .filter_by(organiser_club_id=current_user.club_id)
                     .order_by(EventTemplate.name).all())
    return render_template("club/template_list.html", templates=templates)


@club_bp.route("/templates/<int:tpl_id>/create-event", methods=["GET", "POST"])
@login_required
def template_create_event(tpl_id):
    tpl = db.session.get(EventTemplate, tpl_id)
    if not tpl:
        abort(404)
    _assert_template_access(tpl)
    # Defensiv: falls die Freigabe nach dem Anlegen der Vorlage entzogen wurde.
    if not current_user.is_superadmin and tpl.special_ruleset and \
            not Event.special_ruleset_allows_club(tpl.special_ruleset, tpl.organiser_club_id):
        abort(403)

    if request.method == "POST":
        event, messages = create_event_from_template(tpl, request.form)
        for text, category in messages:
            flash(text, category)
        if event is None:
            return render_template("club/template_create_event.html", tpl=tpl,
                                   day_range=range(1, tpl.day_count + 1))
        return redirect(url_for("club.event_detail", event_id=event.id))
    return render_template("club/template_create_event.html", tpl=tpl,
                           day_range=range(1, tpl.day_count + 1))


@club_bp.post("/events/<int:event_id>/status")
@login_required
def event_set_status(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    new_status = request.form.get("status")
    # Erlaubte Übergänge
    transitions = {
        "draft":     ["open", "cancelled"],
        "open":      ["closed", "cancelled"],
        "closed":    ["open", "cancelled"],
        "cancelled": ["draft"],
    }
    if new_status in transitions.get(event.status, []):
        event.status = new_status
        db.session.commit()
        labels = {"open": _("geöffnet"), "closed": _("geschlossen"),
                  "cancelled": _("abgesagt"), "draft": _("auf Entwurf zurückgesetzt")}
        flash(_("Turnier wurde %(status)s.", status=labels.get(new_status, new_status)), "success")
    else:
        flash(_("Ungültiger Statuswechsel."), "danger")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/publish")
@login_required
def event_toggle_publish(event_id):
    """Ein-Klick-Umschalter öffentlich/Entwurf. Ergänzt den Publizieren-Weg, der
    sonst nur versteckt im Bearbeiten-Formular (is_published = not is_test) liegt –
    so landet ein aus einer Vorlage erstelltes Event nicht still auf 404."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    if event.is_published:
        event.is_published = False
        db.session.commit()
        flash(_("Turnier ist jetzt ein Entwurf – öffentliche Seiten und Links sind nicht erreichbar."), "info")
    else:
        event.is_published = True
        # Ein öffentliches Turnier ist keine Testveranstaltung mehr.
        if event.is_test:
            event.is_test = False
        db.session.commit()
        flash(_("Turnier ist jetzt öffentlich sichtbar – Eventseite, Startliste und Links sind erreichbar."), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/runs/add")
@login_required
def event_run_add(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    form = EventRunForm()
    if form.validate_on_submit():
        is_final = form.is_final.data
        suffix = (form.label_suffix.data or "").strip() or None
        # Kategorie- und Klassen-Achse sind unabhängig NULL-bar:
        #   category=""  → Kategorie gemischt (NULL)
        #   class_mixed  → Klassen gemischt (class_level=NULL), EIN Lauf
        # "Open Best of Day pro Kategorie" = echte Kategorie + class_mixed.
        category = form.category.data or None
        if form.class_mixed.data:
            class_levels = [None]
        elif form.class_level.data:
            class_levels = list(form.class_level.data)
        else:
            flash(_("Bitte mindestens eine Klasse wählen oder die Option "
                    "Klassen gemischt ankreuzen."), "warning")
            return redirect(url_for("club.event_detail", event_id=event_id))

        added = 0
        skipped = 0
        for class_level in class_levels:
            existing = db.session.execute(
                db.select(EventRun).filter_by(
                    event_id=event_id,
                    run_type=form.run_type.data,
                    category=category,
                    class_level=class_level,
                    is_final=is_final,
                    label_suffix=suffix,
                )
            ).scalar_one_or_none()
            if existing:
                skipped += 1
                continue
            db.session.add(EventRun(
                event_id=event_id,
                run_type=form.run_type.data,
                category=category,
                class_level=class_level,
                is_final=is_final,
                label_suffix=suffix,
            ))
            added += 1
        db.session.commit()
        if added:
            flash(_("%(n)s Lauf/Läufe hinzugefügt.", n=added), "success")
        if skipped:
            flash(_("%(n)s Lauf/Läufe waren bereits vorhanden.", n=skipped), "warning")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/runs/from-tkamo")
@login_required
def event_runs_from_tkamo(event_id):
    """Legt Agility-/Jumping-Läufe gemäss den TKAMO-Importdaten an.

    Kreuzprodukt aus den geladenen "Kategorien und Klassen" (z.B. S1…L3) und den
    "Wettbewerben" (Agility/Jumping). Bereits vorhandene Läufe werden übersprungen
    (dieselbe Dedup-Logik wie beim manuellen Hinzufügen).
    """
    from app.services.tkamo_importer import tkamo_runs_plan

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    plan = tkamo_runs_plan(event.tkamo_categories, event.tkamo_disciplines)
    if not plan:
        flash(_("Keine Kategorien/Klassen aus dem TKAMO-Import erkannt. "
                "Lade zuerst die TKAMO-Daten."), "warning")
        return redirect(url_for("club.event_detail", event_id=event_id))

    added = 0
    skipped = 0
    for run_type, category, class_level in plan:
        existing = db.session.execute(
            db.select(EventRun).filter_by(
                event_id=event_id,
                run_type=run_type,
                category=category,
                class_level=class_level,
                is_final=False,
            )
        ).scalar_one_or_none()
        if existing:
            skipped += 1
            continue
        db.session.add(EventRun(
            event_id=event_id,
            run_type=run_type,
            category=category,
            class_level=class_level,
            is_final=False,
        ))
        added += 1
    db.session.commit()
    if added:
        flash(_("%(n)s Lauf/Läufe aus TKAMO-Daten angelegt.", n=added), "success")
    if skipped:
        flash(_("%(n)s Lauf/Läufe waren bereits vorhanden.", n=skipped), "warning")
    if not added and not skipped:
        flash(_("Keine Läufe angelegt."), "warning")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/runs/<int:run_id>/judge")
@login_required
def event_run_set_judge(event_id, run_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    run = db.session.get(EventRun, run_id)
    if not run or run.event_id != event_id:
        abort(404)
    judge_id = request.form.get("judge_id", type=int)
    run.judge_id = judge_id if judge_id and judge_id != 0 else None
    db.session.commit()
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/runs/<int:run_id>/delete")
@login_required
def event_run_delete(event_id, run_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    run = db.session.get(EventRun, run_id)
    if not run or run.event_id != event_id:
        abort(404)
    db.session.delete(run)
    db.session.commit()
    flash(_("Lauf entfernt."), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


# ---------------------------------------------------------------------------
# Anfragen (neuer Richter / neuer Verein)
# ---------------------------------------------------------------------------

@club_bp.get("/requests/judge")
@club_bp.post("/requests/judge")
@login_required
def request_judge():
    """Club-Admin stellt Anfrage für neuen Richter."""
    if not current_user.can_manage_club:
        abort(403)
    form = JudgeRequestForm()
    if form.validate_on_submit():
        db.session.add(PendingRequest(
            request_type="judge",
            submitted_by_id=current_user.id,
            judge_ais_id=form.judge_ais_id.data or None,
            judge_first_name=form.judge_first_name.data.strip(),
            judge_last_name=form.judge_last_name.data.strip(),
            note=form.note.data.strip() if form.note.data else None,
        ))
        db.session.commit()
        _send_notify(
            subject="[z-b Portal] Neue Richter-Anfrage",
            body=(
                f"Neuer Richter beantragt von {current_user.full_name} ({current_user.email}):\n\n"
                f"Name: {form.judge_first_name.data} {form.judge_last_name.data}\n"
                f"AIS-Nr.: {form.judge_ais_id.data or '—'}\n"
                f"Bemerkung: {form.note.data or '—'}\n\n"
                f"Prüfen: portal.z-b.tech/club/requests"
            ),
        )
        flash(_("Anfrage wurde gesendet. Der Administrator wird sie prüfen."), "success")
        return redirect(url_for("club.dashboard"))
    return render_template("club/request_judge.html", form=form)


@club_bp.get("/requests/club")
@club_bp.post("/requests/club")
@login_required
def request_club():
    """Teilnehmer stellt Anfrage für neuen Verein."""
    form = ClubRequestForm()
    if form.validate_on_submit():
        db.session.add(PendingRequest(
            request_type="club",
            submitted_by_id=current_user.id,
            club_vereinsnummer=form.club_vereinsnummer.data.strip(),
            club_name=form.club_name.data.strip(),
            note=form.note.data.strip() if form.note.data else None,
        ))
        db.session.commit()
        _send_notify(
            subject="[z-b Portal] Neue Verein-Anfrage",
            body=(
                f"Neuer Verein beantragt von {current_user.full_name} ({current_user.email}):\n\n"
                f"Vereinsnummer: {form.club_vereinsnummer.data}\n"
                f"Name: {form.club_name.data}\n"
                f"Bemerkung: {form.note.data or '—'}\n\n"
                f"Prüfen: portal.z-b.tech/club/requests"
            ),
        )
        flash(_("Anfrage wurde gesendet. Der Administrator wird sie prüfen."), "success")
        return redirect(url_for("club.dashboard"))
    return render_template("club/request_club.html", form=form)


@club_bp.get("/requests")
@login_required
def pending_requests():
    """Superadmin: alle offenen Anfragen."""
    if not current_user.is_superadmin:
        abort(403)
    requests_pending = db.session.execute(
        db.select(PendingRequest)
        .filter_by(status="pending")
        .order_by(PendingRequest.created_at)
    ).scalars().all()
    requests_done = db.session.execute(
        db.select(PendingRequest)
        .filter(PendingRequest.status != "pending")
        .order_by(PendingRequest.created_at.desc())
        .limit(20)
    ).scalars().all()
    return render_template("club/pending_requests.html",
                           requests_pending=requests_pending,
                           requests_done=requests_done)


@club_bp.post("/requests/<int:req_id>/approve")
@login_required
def request_approve(req_id):
    if not current_user.is_superadmin:
        abort(403)
    req = db.session.get(PendingRequest, req_id)
    if not req or req.status != "pending":
        abort(404)
    if req.request_type == "judge":
        db.session.add(Judge(
            ais_judge_id=req.judge_ais_id,
            first_name=req.judge_first_name,
            last_name=req.judge_last_name,
        ))
    elif req.request_type == "club":
        db.session.add(Club(
            vereinsnummer=req.club_vereinsnummer,
            name=req.club_name,
        ))
    req.status = "approved"
    req.resolved_at = datetime.utcnow()
    db.session.commit()
    flash(_("Anfrage genehmigt und %(type)s erstellt.",
            type=(_("Richter") if req.request_type == "judge" else _("Verein"))), "success")
    return redirect(url_for("club.pending_requests"))


@club_bp.get("/requests/test-mail")
@login_required
def test_mail():
    if not current_user.is_superadmin:
        abort(403)
    from flask import current_app
    server = current_app.config.get("MAIL_SERVER", "")
    if not server:
        flash(_("MAIL_SERVER ist nicht in der .env konfiguriert."), "danger")
        return redirect(url_for("club.pending_requests"))
    try:
        notify_email = current_app.config.get("NOTIFY_EMAIL", "info@z-b.tech")
        msg = Message(
            subject="[z-b Portal] Testmail",
            recipients=[notify_email],
            body=(
                "Dies ist eine Testmail vom z-b Vereinsportal.\n\n"
                f"MAIL_SERVER: {server}\n"
                f"MAIL_PORT: {current_app.config.get('MAIL_PORT')}\n"
                f"MAIL_USERNAME: {current_app.config.get('MAIL_USERNAME')}\n"
            ),
        )
        mail.send(msg)
        flash(_("✓ Testmail erfolgreich an %(email)s gesendet (Server: %(server)s).", email=notify_email, server=server), "success")
    except BaseException as e:
        flash(_("✗ Fehler beim Senden: %(error)s", error=str(e)), "danger")
    return redirect(url_for("club.pending_requests"))


# ---------------------------------------------------------------------------
# Teilnehmer: eigene Angaben
# ---------------------------------------------------------------------------

@club_bp.get("/profile")
@club_bp.post("/profile")
@login_required
def profile_edit():
    """
    Eigene Angaben (Name, Telefon). Hält User und Person synchron, da beide
    unabhängig vom Login-Datensatz ihre eigenen first_name/last_name führen —
    Person.first_name/last_name ist das, was eventexport.v1 an die
    AgilitySoftware schickt und letztlich im TKAMO-Export als "Hundefuehrer"
    landet.
    """
    if not current_user.person:
        p = Person(first_name=current_user.first_name or "", last_name=current_user.last_name or "", email=current_user.email, account_user_id=current_user.id)
        db.session.add(p)
        db.session.flush()
        current_user.person_id = p.id
        db.session.commit()

    form = ProfileForm(obj=current_user)
    form.club_id.choices = _club_choices()
    if request.method == "GET":
        form.phone.data = current_user.person.phone
        form.club_id.data = current_user.person.club_id or 0
        form.fr_license_no.data = current_user.person.fr_license_no
        form.fr_club.data = current_user.person.fr_club
        form.fr_regionale.data = current_user.person.fr_regionale
        form.street.data = current_user.person.street
        form.postal_code.data = current_user.person.postal_code
        form.city.data = current_user.person.city
        form.nationality.data = current_user.person.nationality or ""
    if form.validate_on_submit():
        current_user.first_name = form.first_name.data.strip()
        current_user.last_name = form.last_name.data.strip()
        current_user.person.first_name = form.first_name.data.strip()
        current_user.person.last_name = form.last_name.data.strip()
        current_user.person.phone = form.phone.data.strip() if form.phone.data else None
        current_user.person.club_id = form.club_id.data or None
        current_user.person.fr_license_no = form.fr_license_no.data.strip() if form.fr_license_no.data else None
        current_user.person.fr_club = form.fr_club.data.strip() if form.fr_club.data else None
        current_user.person.fr_regionale = form.fr_regionale.data.strip() if form.fr_regionale.data else None
        current_user.person.street = form.street.data.strip() if form.street.data else None
        current_user.person.postal_code = form.postal_code.data.strip() if form.postal_code.data else None
        current_user.person.city = form.city.data.strip() if form.city.data else None
        current_user.person.nationality = form.nationality.data or None
        # Newsletter-Abos: Profil verwaltet bestehende Abos (Abmelden durch
        # Abwählen). Neue Abos entstehen kontextbezogen bei der Event-Anmeldung.
        from app.services.newsletter import active_subscriptions, unsubscribe_by_id
        for sub in active_subscriptions(current_user.person):
            if not request.form.get(f"nl_sub_{sub.id}"):
                unsubscribe_by_id(current_user.person, sub.id)
        db.session.commit()
        flash(_("Angaben gespeichert."), "success")
        return redirect(url_for("club.profile_edit"))
    return render_template("club/profile_edit.html", form=form,
                           newsletter_subs=_newsletter_sub_display(current_user.person))


# ---------------------------------------------------------------------------
# Teilnehmer: weitere Läufer verwalten (Mehr-Personen-Konto)
# ---------------------------------------------------------------------------

def _club_choices():
    """(0, kein Verein) + alle SKG-Vereine, nach Name sortiert."""
    clubs = db.session.execute(db.select(Club).order_by(Club.name)).scalars().all()
    return [(0, _("— kein Verein —"))] + [
        (c.id, f"{c.vereinsnummer} · {c.name}") for c in clubs
    ]


def _ensure_own_person():
    """Stellt sicher, dass das Konto eine eigene Person hat (Lazy-Create)."""
    if not current_user.person:
        p = Person(first_name=current_user.first_name or "", last_name=current_user.last_name or "",
                   email=current_user.email, account_user_id=current_user.id)
        db.session.add(p)
        db.session.flush()
        current_user.person_id = p.id
        db.session.commit()


@club_bp.get("/profile/handlers")
@club_bp.post("/profile/handlers")
@login_required
def profile_handlers():
    """Liste der Läufer des Kontos + Formular für einen weiteren Läufer."""
    _ensure_own_person()
    form = HandlerForm()
    form.club_id.choices = _club_choices()
    if form.validate_on_submit():
        person = Person(
            first_name=form.first_name.data.strip(),
            last_name=form.last_name.data.strip(),
            email=current_user.email,
            account_user_id=current_user.id,
            phone=form.phone.data.strip() if form.phone.data else None,
            club_id=form.club_id.data or None,
            fr_license_no=form.fr_license_no.data.strip() if form.fr_license_no.data else None,
            fr_club=form.fr_club.data.strip() if form.fr_club.data else None,
            fr_regionale=form.fr_regionale.data.strip() if form.fr_regionale.data else None,
        )
        db.session.add(person)
        db.session.commit()
        flash(_("Läufer «%(name)s» wurde hinzugefügt.",
                name=f"{person.first_name} {person.last_name}".strip()), "success")
        return redirect(url_for("club.profile_handlers"))

    handlers = current_user.handlers
    # Edit-Formulare je zusätzlichem Läufer (nicht für die eigene Person — die
    # wird unter „Meine Angaben" bearbeitet).
    edit_forms = {}
    for p in handlers:
        if p.id == current_user.person_id:
            continue
        ef = HandlerForm(prefix=f"h{p.id}", obj=p)
        ef.club_id.choices = _club_choices()
        if request.method == "GET":
            ef.club_id.data = p.club_id or 0
        edit_forms[p.id] = ef
    return render_template("club/profile_handlers.html", form=form,
                           handlers=handlers, edit_forms=edit_forms,
                           primary_person_id=current_user.person_id)


@club_bp.post("/profile/handlers/<int:person_id>/edit")
@login_required
def handler_update(person_id):
    person = db.session.get(Person, person_id)
    if not person or person.account_user_id != current_user.id or person.id == current_user.person_id:
        abort(403)
    form = HandlerForm(prefix=f"h{person_id}")
    form.club_id.choices = _club_choices()
    if form.validate_on_submit():
        person.first_name = form.first_name.data.strip()
        person.last_name = form.last_name.data.strip()
        person.phone = form.phone.data.strip() if form.phone.data else None
        person.club_id = form.club_id.data or None
        person.fr_license_no = form.fr_license_no.data.strip() if form.fr_license_no.data else None
        person.fr_club = form.fr_club.data.strip() if form.fr_club.data else None
        person.fr_regionale = form.fr_regionale.data.strip() if form.fr_regionale.data else None
        db.session.commit()
        flash(_("Läufer gespeichert."), "success")
    return redirect(url_for("club.profile_handlers"))


@club_bp.post("/profile/handlers/<int:person_id>/delete")
@login_required
def handler_delete(person_id):
    person = db.session.get(Person, person_id)
    if not person or person.account_user_id != current_user.id or person.id == current_user.person_id:
        abort(403)
    # Nicht löschen, wenn der Läufer bereits Anmeldungen hat (würde Daten verwaisen).
    has_regs = db.session.execute(
        db.select(Registration.id).filter_by(handler_id=person.id).limit(1)
    ).first() is not None
    if has_regs:
        flash(_("Dieser Läufer hat Anmeldungen und kann nicht gelöscht werden."), "danger")
        return redirect(url_for("club.profile_handlers"))
    # DogOwner-Zeilen dieses Läufers lösen (nur die Verknüpfung, nicht die Hunde).
    for owner in list(person.owners):
        db.session.delete(owner)
    db.session.delete(person)
    db.session.commit()
    flash(_("Läufer entfernt."), "success")
    return redirect(url_for("club.profile_handlers"))


# ---------------------------------------------------------------------------
# Teilnehmer: Hunde verwalten
# ---------------------------------------------------------------------------

# IOC-Ländercode als Lizenz-Präfix (TKAMO-Weisung): Deutschland = GER (nicht
# ISO 'DEU'). Der Dropdown-Wert bleibt 'DEU' (steuert die VDH-Zusatzfelder),
# nur das gespeicherte Präfix ist der IOC-Code.
_LICENSE_PREFIX_BY_TYPE = {"FRA": "FRA", "DEU": "GER"}


def _license_type_choice_for_dog(dog):
    """Leitet den Dropdown-Wert (CH/FRA/DEU/FOREIGN) aus dem gespeicherten
    Lizenz-Typ + Länderpräfix ab — Umkehrung von `_resolve_license_fields`,
    fürs Vorausfüllen des Edit-Formulars."""
    if dog.license_kind == LicenseKind.CH:
        return "CH"
    if dog.foreign_country_code == "FRA":
        return "FRA"
    if dog.foreign_country_code == "GER":
        return "DEU"
    return "FOREIGN"


def _resolve_license_fields(type_choice, license_no_raw):
    """Lizenz-Typ-Dropdown → (LicenseKind-Enum, normalisierte Lizenznummer
    mit Landes-Präfix). Wirft ValueError bei ungültigem Format."""
    license_kind = LicenseKind.CH if type_choice == "CH" else LicenseKind.FOREIGN
    license_no = license_no_raw.strip()
    # Fuer FRA/DEU das Landeskuerzel automatisch voranstellen, falls der
    # Nutzer nur die Nummer eingetippt hat (kein "-"-Praefix vorhanden).
    prefix = _LICENSE_PREFIX_BY_TYPE.get(type_choice)
    if prefix and license_no and "-" not in license_no:
        license_no = f"{prefix}-{license_no}"
    Dog._validate_license_format(license_kind, license_no)
    return license_kind, license_no


def _apply_dog_country_fields(dog, form, type_choice):
    """Geschlecht/Chip (allgemein) + länderspezifische Zusatzfelder nur fuer
    den passenden Typ übernehmen — verhindert Datenmüll, wenn der Nutzer den
    Typ umschaltet und ausgeblendete Felder noch befüllt waren."""
    dog.sex = form.sex.data or None
    dog.microchip = form.microchip.data.strip() if form.microchip.data else None
    dog.shsb = (form.shsb.data.strip() if form.shsb.data else None) if type_choice == "CH" else None
    dog.fapac_no = (form.fapac_no.data.strip() if form.fapac_no.data else None) if type_choice == "FRA" else None
    dog.leistungsbuch_no = (form.leistungsbuch_no.data.strip() if form.leistungsbuch_no.data else None) if type_choice == "DEU" else None


@club_bp.get("/profile/dogs")
@club_bp.post("/profile/dogs")
@login_required
def profile_dogs():
    if not current_user.person:
        # Person erstellen falls noch nicht vorhanden
        p = Person(first_name=current_user.first_name or "", last_name=current_user.last_name or "", email=current_user.email, account_user_id=current_user.id)
        db.session.add(p)
        db.session.flush()
        current_user.person_id = p.id
        db.session.commit()
    form = DogForm()
    if form.validate_on_submit():
        try:
            type_choice = form.license_kind.data
            license_kind, license_no = _resolve_license_fields(type_choice, form.license_no.data)
            existing = db.session.execute(db.select(Dog).filter_by(license_no=license_no)).scalar_one_or_none()
            if existing:
                # Prüfen ob bereits verknüpft
                already = db.session.execute(
                    db.select(DogOwner).filter_by(dog_id=existing.id, person_id=current_user.person_id)
                ).scalar_one_or_none()
                if already:
                    flash(_("Du bist bereits mit diesem Hund verknüpft."), "info")
                else:
                    has_owner = db.session.execute(
                        db.select(DogOwner).filter_by(dog_id=existing.id, role=DogOwnerRole.OWNER)
                    ).scalar_one_or_none() is not None
                    if has_owner:
                        db.session.add(DogOwner(dog_id=existing.id, person_id=current_user.person_id, role=DogOwnerRole.HANDLER))
                        db.session.commit()
                        flash(_("Hund «%(name)s» wurde deinem Profil als Hundeführer hinzugefügt.", name=existing.name), "success")
                    else:
                        # Hund existiert (z.B. aus einem Import) aber hat noch keinen
                        # Besitzer im Portal — wer die Lizenznummer kennt, übernimmt ihn.
                        db.session.add(DogOwner(dog_id=existing.id, person_id=current_user.person_id, role=DogOwnerRole.OWNER))
                        db.session.commit()
                        flash(_("Hund «%(name)s» wurde deinem Profil als Besitzer hinzugefügt.", name=existing.name), "success")
                return redirect(url_for("club.profile_dogs"))
            else:
                dog = Dog(name=form.name.data.strip())
                dog.breed = form.breed.data.strip() if form.breed.data else None
                dog.license_kind = license_kind
                dog.license_no = license_no
                _apply_dog_country_fields(dog, form, type_choice)
                db.session.add(dog)
                db.session.flush()
                db.session.add(DogOwner(dog_id=dog.id, person_id=current_user.person_id, role=DogOwnerRole.OWNER))
                db.session.commit()
                flash(_("Hund «%(name)s» wurde hinzugefügt.", name=dog.name), "success")
                return redirect(url_for("club.profile_dogs"))
        except ValueError as e:
            flash(_("Ungültige Lizenznummer: %(error)s", error=str(e)), "danger")
    dogs = current_user.dogs
    # Klassen-Formulare je Hund (prefill)
    class_forms = {}
    details_forms = {}
    for dog in dogs:
        cf = DogClassForm(prefix=f"dog_{dog.id}")
        cf.category.data = dog.category or "L"
        # "oldie" ist eine zusaetzliche Klassen-Auswahl; sonst die Klasse 1/2/3.
        cf.class_level.data = "oldie" if dog.is_oldie else str(dog.class_level or 1)
        class_forms[dog.id] = cf
        df = DogDetailsForm(prefix=f"dog_{dog.id}")
        df.name.data = dog.name
        df.breed.data = dog.breed
        df.sex.data = dog.sex or ""
        df.license_kind.data = _license_type_choice_for_dog(dog)
        df.license_no.data = dog.license_no
        df.shsb.data = dog.shsb
        df.fapac_no.data = dog.fapac_no
        df.leistungsbuch_no.data = dog.leistungsbuch_no
        df.microchip.data = dog.microchip
        details_forms[dog.id] = df
    return render_template("club/profile_dogs.html", form=form, dogs=dogs,
                           class_forms=class_forms, details_forms=details_forms)


@club_bp.post("/profile/dogs/<int:dog_id>/class")
@login_required
def dog_update_class(dog_id):
    if not current_user.person:
        abort(403)
    dog = db.session.get(Dog, dog_id)
    if not dog:
        abort(404)
    # Nur der Eigentümer darf die Klasse ändern
    owner = db.session.execute(
        db.select(DogOwner).filter_by(dog_id=dog_id, person_id=current_user.person_id, role=DogOwnerRole.OWNER)
    ).scalar_one_or_none()
    if not owner:
        abort(403)
    form = DogClassForm(prefix=f"dog_{dog_id}")
    if form.validate_on_submit():
        dog.category = form.category.data
        # "oldie" ist eine zusaetzliche Klasse: Flag setzen, class_level (die
        # zugrunde liegende Groessen-Klasse) unveraendert lassen. Bei 1/2/3 das
        # Flag wieder loeschen und die Klasse normal uebernehmen.
        is_oldie = (form.class_level.data == "oldie")
        dog.is_oldie = is_oldie
        if not is_oldie:
            dog.class_level = int(form.class_level.data)
        # Alle offenen Anmeldungen dieses Hundes aktualisieren
        category_full = _CATEGORY_CODE_MAP.get(dog.category, dog.category)
        open_regs = db.session.execute(
            db.select(Registration).filter_by(dog_id=dog_id)
            .filter(Registration.status.in_([RegistrationStatus.PENDING, RegistrationStatus.SUBMITTED]))
        ).scalars().all()
        for reg in open_regs:
            reg.category_code = category_full
            if not is_oldie:
                reg.class_level = dog.class_level
        db.session.commit()
        if open_regs:
            flash(_("Klasse/Kategorie gespeichert. %(n)s offene Anmeldung(en) wurden aktualisiert.", n=len(open_regs)), "success")
        else:
            flash(_("Klasse/Kategorie gespeichert."), "success")
    return redirect(url_for("club.profile_dogs"))


@club_bp.post("/profile/dogs/<int:dog_id>/details")
@login_required
def dog_update_details(dog_id):
    """Alle Stammdaten eines Hundes korrigieren (gleiche Felder wie beim
    Anlegen) — nur der Besitzer (OWNER) darf das, ein blosser Hundefuehrer
    nicht."""
    if not current_user.person:
        abort(403)
    dog = db.session.get(Dog, dog_id)
    if not dog:
        abort(404)
    owner = db.session.execute(
        db.select(DogOwner).filter_by(dog_id=dog_id, person_id=current_user.person_id, role=DogOwnerRole.OWNER)
    ).scalar_one_or_none()
    if not owner:
        abort(403)
    form = DogDetailsForm(prefix=f"dog_{dog_id}")
    if form.validate_on_submit():
        try:
            type_choice = form.license_kind.data
            license_kind, license_no = _resolve_license_fields(type_choice, form.license_no.data)
            other = db.session.execute(
                db.select(Dog).filter(Dog.license_no == license_no, Dog.id != dog_id)
            ).scalar_one_or_none()
            if other:
                flash(_("Diese Lizenznummer wird bereits von «%(name)s» verwendet.", name=other.name), "danger")
                return redirect(url_for("club.profile_dogs"))
            dog.name = form.name.data.strip()
            dog.breed = form.breed.data.strip() if form.breed.data else None
            dog.license_kind = license_kind
            dog.license_no = license_no
            _apply_dog_country_fields(dog, form, type_choice)
            db.session.commit()
            flash(_("Hundedaten gespeichert."), "success")
        except ValueError as e:
            flash(_("Ungültige Lizenznummer: %(error)s", error=str(e)), "danger")
    return redirect(url_for("club.profile_dogs"))


# ---------------------------------------------------------------------------
# Teilnehmer: Event-Übersicht (öffentlich verlinkbar, kein Schedule)
# ---------------------------------------------------------------------------

@club_bp.get("/events/<int:event_id>/info")
@login_required
def event_info(event_id):
    """Teilnehmer-Eventseite: Turnierdaten + eigene Anmeldung + Startnummer + Live-Ergebnisse."""
    event = db.session.get(Event, event_id)
    if not event or event.status not in ("open", "closed", "cancelled"):
        abort(404)
    if event.is_test:
        # Testevents sieht der Superadmin, der Veranstalter des eigenen Vereins,
        # oder (Self-Service-Anmeldung noch im Aufbau) ein eingeloggter Teilnehmer
        # ohne Admin-Rolle — damit die Anmeldung testbar ist ohne zu veröffentlichen.
        is_own_organiser = (
            current_user.can_manage_club
            and current_user.club_id is not None
            and current_user.club_id == event.organiser_club_id
        )
        if not current_user.is_superadmin and not is_own_organiser and not current_user.is_handler_role:
            abort(404)

    my_registrations = []
    handler_ids = current_user.handler_ids
    if handler_ids:
        my_registrations = db.session.execute(
            db.select(Registration)
            .filter(Registration.event_id == event_id,
                    Registration.handler_id.in_(handler_ids))
            .filter(Registration.status != RegistrationStatus.CANCELLED)
        ).scalars().all()

    deadline_passed = (
        event.registration_close_at and event.registration_close_at < datetime.utcnow()
    )
    has_start_numbers = event.start_numbers_generated_at is not None
    has_registrations = db.session.execute(
        db.select(Registration.id)
        .filter_by(event_id=event_id)
        .filter(Registration.status != RegistrationStatus.CANCELLED)
        .limit(1)
    ).first() is not None

    # Live-Ergebnisse aus gespeichertem Result-Import (aktuellster Import pro Event)
    result_classes = []
    latest_import = (
        db.session.execute(
            db.select(ResultImport)
            .filter_by(event_id=event_id)
            .order_by(ResultImport.created_at.desc())
        ).scalars().first()
    )
    if latest_import:
        results_rows = (
            db.session.execute(
                db.select(Result)
                .filter_by(result_import_id=latest_import.id)
            ).scalars().all()
        )
        results_rows.sort(key=_result_class_order_key)
        # Gruppieren nach Ring / Disziplin / Kategorie / Klasse
        from itertools import groupby
        def _class_key(r):
            return (r.ring or "", r.discipline or "", r.category_code or "", r.class_level or 0)
        for key, group in groupby(results_rows, key=_class_key):
            ring, disc, cat, cls = key
            rows = sorted(group, key=_result_sort_key)
            result_classes.append({
                "ring": ring,
                "discipline": disc,
                "category_code": cat,
                "class_level": cls,
                "results": rows,
                "final": latest_import.final,
            })

    # Hochgeladene PDFs für dieses Event
    result_pdfs = db.session.execute(
        db.select(ResultPDF)
        .filter_by(event_id=event_id)
        .order_by(ResultPDF.ring, ResultPDF.discipline,
                  ResultPDF.category_code, ResultPDF.class_level)
    ).scalars().all()
    # Lookup-Dict: (ring, discipline, category_code, class_level) → ResultPDF
    pdf_by_class = {
        (p.ring or "", p.discipline or "", p.category_code or "", p.class_level or 0): p
        for p in result_pdfs
    }

    event_logo_url = url_for("club.event_logo_serve", event_id=event_id, logo_type="event_logo") if event.event_logo_filename else None
    club_logo_url  = url_for("club.event_logo_serve", event_id=event_id, logo_type="club_logo")  if event.club_logo_filename  else None

    # Ablaufplan (TKAMO-Agenda-Pendant): gleiche Darstellung wie event_view/public/schedule
    from .schedule_utils import (compute_detailed_segments, parse_ring_start_times,
                                  ring_names as _ring_names, auto_title)
    sched_blocks = db.session.execute(
        db.select(ScheduleBlock).filter_by(event_id=event_id)
        .order_by(ScheduleBlock.ring, ScheduleBlock.sort_index)
    ).scalars().all()
    counts = _participant_counts_for_event(event_id)
    for b in sched_blocks:
        b._participant_count = _effective_participant_count(b, counts)
        b._display_title = b.title or auto_title(b.discipline, b.category_code, b.class_level)
    rings = _ring_names(event.ring_count or 1)
    start_times = parse_ring_start_times(event.ring_start_times)
    for r in rings:
        start_times.setdefault(r, "08:00")
    sched_by_ring = {r: [] for r in rings}
    for b in sched_blocks:
        if b.ring in sched_by_ring:
            sched_by_ring[b.ring].append(b)
    sched_timeline = (
        compute_detailed_segments(sched_by_ring, start_times,
                                  event.starts_at.strftime("%Y-%m-%d") if event.starts_at
                                  else datetime.utcnow().strftime("%Y-%m-%d"),
                                  round_minutes=5,
                                  run_time_config=_get_run_time_config(event))
        if has_start_numbers else {}
    )
    sorted_runs = sorted(
        event.runs,
        key=lambda r: (r.run_type, _CATEGORY_SORT.get(r.category, 9), r.class_level or 0)
    )

    return render_template("club/event_info.html",
                           event=event,
                           my_registrations=my_registrations,
                           deadline_passed=deadline_passed,
                           has_start_numbers=has_start_numbers,
                           has_registrations=has_registrations,
                           result_classes=result_classes,
                           latest_import=latest_import,
                           pdf_by_class=pdf_by_class,
                           result_pdfs=result_pdfs,
                           event_logo_url=event_logo_url,
                           club_logo_url=club_logo_url,
                           sched_by_ring=sched_by_ring,
                           rings=rings,
                           sched_timeline=sched_timeline,
                           sorted_runs=sorted_runs)


# ---------------------------------------------------------------------------
# Teilnehmer: Abmelden & Läufig melden
# ---------------------------------------------------------------------------

@club_bp.post("/registrations/<int:reg_id>/cancel-own")
@login_required
def registration_cancel_own(reg_id):
    """Teilnehmer meldet sich selbst ab."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    # Nur eigene Anmeldungen (ein Konto darf alle seine Laeufer verwalten)
    if reg.handler_id not in current_user.handler_ids:
        abort(403)
    # Nur PENDING oder CONFIRMED, und Nennschluss nicht abgelaufen
    deadline_passed = (
        reg.event.registration_close_at and
        reg.event.registration_close_at < datetime.utcnow()
    )
    if deadline_passed:
        flash(_("Nennschluss ist abgelaufen — Abmeldung nicht mehr möglich."), "danger")
        return redirect(url_for("club.event_info", event_id=reg.event_id))
    if reg.status not in (RegistrationStatus.PENDING, RegistrationStatus.CONFIRMED):
        flash(_("Diese Anmeldung kann nicht mehr storniert werden."), "danger")
        return redirect(url_for("club.event_info", event_id=reg.event_id))

    reg.status = RegistrationStatus.CANCELLED
    db.session.commit()
    flash(_("Abmeldung für %(dog)s wurde erfolgreich gespeichert.", dog=reg.dog.name), "success")
    return redirect(url_for("club.event_info", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/toggle-in-season")
@login_required
def registration_toggle_in_season(reg_id):
    """Teilnehmer meldet Hündin als läufig (oder hebt es auf)."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    if reg.handler_id not in current_user.handler_ids:
        abort(403)
    if reg.status not in (RegistrationStatus.PENDING, RegistrationStatus.CONFIRMED):
        abort(403)
    # Zurück zur Herkunftsseite (event_view ODER event_info zeigen beide die
    # eigenen Anmeldungen) statt immer auf event_info zu springen. Nur
    # same-host-Referrer akzeptieren (kein Open-Redirect).
    target = url_for("club.event_info", event_id=reg.event_id)
    ref = request.referrer
    if ref and ref.startswith(request.host_url):
        target = ref
    # Turnier muss läufige Hündinnen erlauben
    if not reg.event.allows_bitches_in_season:
        flash(_("Dieses Turnier erlaubt keine läufigen Hündinnen."), "danger")
        return redirect(target)
    # Rüden (M) können nicht läufig sein — nur Hündinnen oder unbekanntes
    # Geschlecht. Das Aufheben einer bestehenden Markierung bleibt immer erlaubt.
    if not reg.is_in_season and reg.dog and reg.dog.sex == "M":
        flash(_("Nur Hündinnen können als läufig gemeldet werden."), "danger")
        return redirect(target)

    reg.is_in_season = not reg.is_in_season
    db.session.commit()

    if reg.is_in_season:
        flash(_("%(dog)s als läufig gemeldet.", dog=reg.dog.name), "info")
    else:
        flash(_("Läufig-Meldung für %(dog)s aufgehoben.", dog=reg.dog.name), "info")
    return redirect(target)


# ---------------------------------------------------------------------------
# Teilnehmer: Event-Ansicht & Anmeldung (Superadmin-Zeitplanansicht)
# ---------------------------------------------------------------------------

_CATEGORY_CODE_MAP = {"L": "Large", "I": "Intermediate", "M": "Medium", "S": "Small"}


def _registration_is_open(event):
    """True wenn sich Teilnehmer aktuell SELBST für dieses Turnier anmelden dürfen.

    Gilt nur für die Teilnehmer-Selbstanmeldung (event_view). Der Veranstalter
    kann über das Admin-Formular weiterhin jederzeit manuell nachtragen — dieser
    Helper wird dort bewusst NICHT angewandt.

    Geschlossen wird bei: Status != "open", externer Anmeldung, ausserhalb des
    Anmeldefensters (registration_open_at/close_at) und — als Hardcode-
    Sicherheitsnetz — ab dem Kalendertag des Turniers (starts_at). Letzteres
    greift auch, wenn kein Nennschluss gesetzt ist (z.B. Altdaten wie Event 18).
    Zeitvergleich naiv gegen utcnow() wie im übrigen Code; die Event-Tag-Grenze
    vergleicht Datums-genau, daher am Tagesrand um den CH-UTC-Offset tolerant.
    """
    if event.status != "open" or event.registration_external:
        return False
    now = datetime.utcnow()
    if event.registration_open_at and now < event.registration_open_at:
        return False
    if event.registration_close_at and now > event.registration_close_at:
        return False
    if event.starts_at and now.date() >= event.starts_at.date():
        return False
    return True


def _event_newsletter_topics(event):
    """Newsletter-Abos, die bei der Anmeldung zu diesem Event angeboten werden:
    der Veranstalter des Turniers und (sofern gesetzt) der Veranstaltungsort.
    Erweiterbar um weitere Dimensionen (topic_type)."""
    topics = []
    if event.organiser:
        topics.append({"key": "nl_organiser", "type": "organiser",
                       "ref": str(event.organiser.id), "label": event.organiser.name})
    if event.location:
        topics.append({"key": "nl_location", "type": "location",
                       "ref": event.location, "label": event.location})
    return topics


def _newsletter_sub_display(person):
    """Abos einer Person für die Profilanzeige: {id, type, label} mit aufgelöstem
    Veranstalter-Namen (topic_ref ist bei organiser die Organiser-ID)."""
    from app.services.newsletter import active_subscriptions
    from app.models import Organiser
    out = []
    for sub in active_subscriptions(person):
        if sub.topic_type == "organiser":
            org = (db.session.get(Organiser, int(sub.topic_ref))
                   if sub.topic_ref.isdigit() else None)
            label = org.name if org else f"#{sub.topic_ref}"
        else:
            label = sub.topic_ref
        out.append({"id": sub.id, "type": sub.topic_type, "label": label})
    return out


@club_bp.get("/events/<int:event_id>/view")
@club_bp.post("/events/<int:event_id>/view")
@login_required
def event_view(event_id):
    event = db.session.get(Event, event_id)
    if not event or event.status not in ("open", "closed", "cancelled"):
        abort(404)
    # Teilnehmer-Self-Service ist live: jeder eingeloggte Handler darf
    # veröffentlichte (Nicht-Test-)Turniere sehen und sich anmelden, solange die
    # Anmeldung offen ist (_registration_is_open steuert das unten + im Template).
    # Test-Events bleiben ebenfalls für alle Eingeloggten sichtbar, damit die
    # Anmeldung ohne Veröffentlichung testbar ist.
    form = EventRegistrationForm()
    dogs = current_user.dogs if current_user.person else []
    # Läufer des Kontos (eigene Person zuerst) + Standard-Läufer je Hund = dessen
    # Besitzer-Läufer (DogOwner). So kann ein Konto mehrere Hunde in EINEM Vorgang
    # anmelden, jeden beim richtigen Läufer (Mauroux: Familie teilt ein Konto).
    handlers = current_user.handlers
    handler_choices = [
        (p.id, f"{p.first_name} {p.last_name}".strip() or _("Unbenannt")) for p in handlers
    ]
    dog_handler_default = {}
    for person in handlers:
        for owner in person.owners:
            dog_handler_default.setdefault(owner.dog_id, person.id)
    # Je Hund: Kategorie + Klasse + Geschlecht + Standard-Läufer (für Template/JS)
    dogs_data = {
        d.id: {"category": d.category or "", "class_level": d.class_level or 1,
               "sex": d.sex or "",
               "handler_id": dog_handler_default.get(d.id) or current_user.person_id}
        for d in dogs
    }
    # Bestehende Anmeldungen des Kontos für dieses Event (alle Läufer)
    my_registrations = []
    handler_ids = current_user.handler_ids
    if handler_ids:
        my_registrations = db.session.execute(
            db.select(Registration).filter(
                Registration.event_id == event_id,
                Registration.handler_id.in_(handler_ids))
        ).scalars().all()
    # Hunde, die (nicht storniert) schon angemeldet sind → im Formular gesperrt.
    registered_dog_ids = {
        r.dog_id for r in my_registrations if r.status != RegistrationStatus.CANCELLED
    }
    deadline_passed = (
        event.registration_close_at and event.registration_close_at < datetime.utcnow()
    )
    registration_open = _registration_is_open(event)

    # Zeitplan für Teilnehmer-Ansicht
    from .schedule_utils import (compute_detailed_segments, parse_ring_start_times,
                                  ring_names as _ring_names, auto_title, sort_key_category)
    sched_blocks = db.session.execute(
        db.select(ScheduleBlock).filter_by(event_id=event_id)
        .order_by(ScheduleBlock.ring, ScheduleBlock.sort_index)
    ).scalars().all()
    counts = _participant_counts_for_event(event_id)
    for b in sched_blocks:
        b._participant_count = _effective_participant_count(b, counts)
        b._display_title = b.title or auto_title(b.discipline, b.category_code, b.class_level)
    rings = _ring_names(event.ring_count or 1)
    start_times = parse_ring_start_times(event.ring_start_times)
    for r in rings:
        start_times.setdefault(r, "08:00")
    sched_by_ring = {r: [] for r in rings}
    for b in sched_blocks:
        if b.ring in sched_by_ring:
            sched_by_ring[b.ring].append(b)
    has_start_numbers = event.start_numbers_generated_at is not None
    sched_timeline = (
        compute_detailed_segments(sched_by_ring, start_times,
                                  event.starts_at.strftime("%Y-%m-%d") if event.starts_at
                                  else datetime.utcnow().strftime("%Y-%m-%d"),
                                  round_minutes=5,
                                  run_time_config=_get_run_time_config(event))
        if has_start_numbers else {}
    )

    if form.validate_on_submit():
        if event.registration_external:
            flash(_("Die Anmeldung für dieses Turnier läuft über ein externes Portal."), "danger")
            return redirect(url_for("club.event_view", event_id=event_id))
        if not registration_open:
            flash(_("Anmeldungen sind nicht mehr offen."), "danger")
            return redirect(url_for("club.event_view", event_id=event_id))
        if not current_user.person:
            flash(_("Bitte füge zuerst einen Hund in deinem Profil hinzu."), "warning")
            return redirect(url_for("club.profile_dogs"))

        account_dog_ids = {d.id for d in dogs}
        account_handler_ids = set(current_user.handler_ids)

        # Anmelde-Positionen sammeln. Zwei Eingabe-Formen werden unterstützt:
        #  - BATCH (Mehrfach): je Hund eine Zeile reg_dog_<id> + class_<id> +
        #    handler_<id> + inseason_<id> → mehrere Hunde in EINEM Vorgang.
        #  - LEGACY (Einzel): dog_id + class_level + handler_id + is_in_season.
        items = []  # je Eintrag: dict(dog_id, class_level, handler_id, in_season)
        legacy_dog_id = request.form.get("dog_id", type=int)
        if legacy_dog_id:
            items.append({
                "dog_id": legacy_dog_id,
                "class_level": request.form.get("class_level", type=int),
                "handler_id": request.form.get("handler_id", type=int),
                "in_season": bool(request.form.get("is_in_season")),
            })
        else:
            for d in dogs:
                if request.form.get(f"reg_dog_{d.id}"):
                    items.append({
                        "dog_id": d.id,
                        "class_level": request.form.get(f"class_{d.id}", type=int),
                        "handler_id": request.form.get(f"handler_{d.id}", type=int),
                        "in_season": bool(request.form.get(f"inseason_{d.id}")),
                    })

        if not items:
            flash(_("Bitte wähle mindestens einen Hund zum Anmelden aus."), "warning")
            return redirect(url_for("club.event_view", event_id=event_id))

        # Angebotene (Kategorie, Klasse)-Kombinationen; gemischte Läufe
        # (category/class_level NULL) definieren keine anmeldbare Kat./Klasse.
        offered = {(r.category, r.class_level) for r in event.runs
                   if r.category and r.class_level}
        created, skipped, blocked = [], [], []
        new_regs = []
        for it in items:
            did = it["dog_id"]
            if did not in account_dog_ids:
                continue  # Fremder/unbekannter Hund — stillschweigend ignorieren
            dog = db.session.get(Dog, did)
            if not dog or not dog.category:
                blocked.append((dog.name if dog else "?",
                                _("Kategorie fehlt im Profil")))
                continue
            new_class = int(it["class_level"] or dog.class_level or 1)
            # Passenden Lauf prüfen (Kat. des Hundes + gewählte Klasse); ohne
            # definierte Läufe wird nicht blockiert (Läufe oft erst später erfasst).
            if offered and (dog.category, new_class) not in offered:
                blocked.append((dog.name, _(
                    "kein Lauf in Kategorie %(cat)s Klasse %(cls)s",
                    cat=_CATEGORY_CODE_MAP.get(dog.category, dog.category),
                    cls=new_class)))
                continue
            # Bereits angemeldet? Stornierte blockieren nicht.
            existing = db.session.execute(
                db.select(Registration).filter_by(event_id=event_id, dog_id=did)
                .filter(Registration.status != RegistrationStatus.CANCELLED)
            ).scalar_one_or_none()
            if existing:
                skipped.append(dog.name)
                continue
            category_full = _CATEGORY_CODE_MAP.get(dog.category, dog.category)
            # Klasse im Profil + alle anderen offenen Anmeldungen aktualisieren
            if dog.class_level != new_class:
                dog.class_level = new_class
                other_regs = db.session.execute(
                    db.select(Registration)
                    .filter(Registration.dog_id == dog.id,
                            Registration.event_id != event_id,
                            Registration.status.in_([RegistrationStatus.PENDING, RegistrationStatus.SUBMITTED]))
                ).scalars().all()
                for r in other_regs:
                    r.class_level = new_class
            # Läufer: gewählter nur wenn er zum Konto gehört, sonst der Besitzer-
            # Läufer des Hundes (DogOwner), sonst die eigene Person.
            chosen_handler_id = (
                it["handler_id"] if it["handler_id"] in account_handler_ids
                else (dog_handler_default.get(did) or current_user.person_id)
            )
            # Verein des Läufers → Registration.club_name (= SKG-Vereinsnummer,
            # wie vom TKAMO-Export erwartet).
            handler_person = db.session.get(Person, chosen_handler_id)
            club_name = (
                handler_person.club.vereinsnummer
                if handler_person and handler_person.club else None
            )
            reg = Registration(
                event_id=event_id,
                dog_id=did,
                handler_id=chosen_handler_id,
                club_name=club_name,
                category_code=category_full,
                class_level=new_class,
                # Läufig nur für Hündinnen (F)/unbekannt — nie für Rüden (M).
                is_in_season=it["in_season"] and (dog.sex != "M"),
                # WKO-Bestätigung (SW-Guide M-01): Checkbox ist DataRequired → an
                # dieser Stelle (nach validate_on_submit) immer True. Zeitstempel mit.
                wko_accepted=True,
                wko_accepted_at=datetime.utcnow(),
                status=RegistrationStatus.PENDING,
            )
            # Bestätigungs-Policy anwenden: AUTO → sofort bestätigt; ON_PAYMENT →
            # bleibt PENDING bis der Veranstalter den Zahlungseingang erfasst;
            # AFTER_DEADLINE → bei erreichter Kapazität auf die Warteliste, sonst
            # PENDING (Zuteilung + Zahlung erst nach Anmeldeschluss).
            if event.effective_confirmation_policy == ConfirmationPolicy.AUTO:
                reg.status = RegistrationStatus.CONFIRMED
                reg.confirmed_at = datetime.utcnow()
            elif should_waitlist(event):
                reg.status = RegistrationStatus.WAITLIST
            db.session.add(reg)
            new_regs.append(reg)
            created.append(dog.name)

        if new_regs:
            db.session.commit()
            # 85%-Kapazitätswarnung an den Veranstalter (einmalig; nur AFTER_DEADLINE
            # mit gesetztem max_participants).
            try:
                maybe_send_capacity_warning(event)
            except Exception as _cap_exc:
                current_app.logger.warning("Kapazitäts-Warnung fehlgeschlagen: %s", _cap_exc)
            # Bestätigungsmail(s): nach Empfänger-E-Mail gruppieren → EINE Sammel-
            # Mail mit EINEM Gesamt-QR (Summe der Startgelder) pro E-Mail; bei nur
            # einem Hund die normale Einzelmail. So bekommt ein Familienkonto
            # (geteilte E-Mail) eine Mail statt n, und man zahlt einmal.
            # Wartelisten-Anmeldungen (AFTER_DEADLINE, Kapazität voll) bekommen eine
            # eigene Benachrichtigung ohne Zahlteil statt der Sammel-Bestätigung.
            from app.services.email_service import (
                send_registration_confirmation, send_batch_registration_confirmation,
                send_waitlist_notification)
            waitlisted = [r for r in new_regs if r.status == RegistrationStatus.WAITLIST]
            confirmable = [r for r in new_regs if r.status != RegistrationStatus.WAITLIST]
            for reg in waitlisted:
                try:
                    send_waitlist_notification(reg)
                except Exception as _mail_exc:
                    current_app.logger.warning("Wartelisten-Mail fehlgeschlagen: %s", _mail_exc)
            groups = {}
            for reg in confirmable:
                email = reg.handler.email if reg.handler else None
                groups.setdefault(email, []).append(reg)
            for group in groups.values():
                try:
                    if len(group) == 1:
                        send_registration_confirmation(group[0])
                    else:
                        send_batch_registration_confirmation(group)
                except Exception as _mail_exc:
                    current_app.logger.warning("Bestätigungsmail fehlgeschlagen: %s", _mail_exc)

        # Newsletter-Abos (pro Veranstalter / Ort, aus dem Event abgeleitet):
        # je angekreuztes Thema ein Abo-Datensatz. Die E-Mail-Bestätigung (DOI)
        # wird nur einmal pro E-Mail verlangt. Uncheck widerruft NICHT.
        if current_user.person:
            from app.services.newsletter import subscribe, make_doi_token
            nl_send = False
            nl_any = False
            for topic in _event_newsletter_topics(event):
                if request.form.get(topic["key"]):
                    nl_any = True
                    if subscribe(current_user.person, topic["type"], topic["ref"]):
                        nl_send = True
            if nl_any:
                db.session.commit()
                if nl_send:
                    try:
                        from app.services.email_service import send_newsletter_doi
                        token = make_doi_token(current_user.person.id)
                        send_newsletter_doi(
                            current_user.person,
                            url_for("newsletter.confirm", token=token, _external=True),
                        )
                    except Exception as _nl_exc:
                        current_app.logger.warning("Newsletter-DOI-Mail fehlgeschlagen: %s", _nl_exc)

        # Rückmeldung (ein Vorgang kann teils erfolgreich / teils übersprungen sein)
        if created:
            flash(_("%(n)d Anmeldung(en) erfolgreich: %(dogs)s",
                    n=len(created), dogs=", ".join(created)), "success")
        for name in skipped:
            flash(_("%(dog)s ist für dieses Turnier bereits angemeldet.", dog=name), "warning")
        for name, reason in blocked:
            flash(_("%(dog)s konnte nicht angemeldet werden: %(reason)s",
                    dog=name, reason=reason), "danger")
        if not created and not skipped and not blocked:
            flash(_("Keine Anmeldung vorgenommen."), "warning")
        return redirect(url_for("club.event_view", event_id=event_id))
    sorted_runs = sorted(
        event.runs,
        key=lambda r: (r.run_type, _CATEGORY_SORT.get(r.category, 9), r.class_level or 0)
    )
    # Newsletter-Abo-Themen für die Anmelde-Card (Veranstalter/Ort des Events).
    # Bereits abonnierte werden als Hinweis statt Checkbox gezeigt (kein Vorankreuzen).
    newsletter_topics = _event_newsletter_topics(event)
    if current_user.person:
        from app.services.newsletter import is_subscribed
        for t in newsletter_topics:
            t["subscribed"] = is_subscribed(current_user.person, t["type"], t["ref"])
    else:
        for t in newsletter_topics:
            t["subscribed"] = False
    return render_template("club/event_view.html", event=event, form=form,
                           dogs=dogs, dogs_data=dogs_data, my_registrations=my_registrations,
                           deadline_passed=deadline_passed,
                           registration_open=registration_open,
                           newsletter_topics=newsletter_topics,
                           multi_handler=len(handlers) > 1,
                           handler_choices=handler_choices,
                           dog_handler_default=dog_handler_default,
                           registered_dog_ids=registered_dog_ids,
                           category_labels=_CATEGORY_CODE_MAP,
                           sched_by_ring=sched_by_ring, rings=rings,
                           sched_timeline=sched_timeline,
                           has_start_numbers=has_start_numbers,
                           sorted_runs=sorted_runs)


@club_bp.post("/registrations/<int:reg_id>/cancel")
@login_required
def registration_cancel(reg_id):
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    if reg.handler_id not in current_user.handler_ids:
        abort(403)
    if reg.status == RegistrationStatus.CANCELLED:
        flash(_("Anmeldung ist bereits storniert."), "info")
    else:
        reg.status = RegistrationStatus.CANCELLED
        db.session.commit()
        flash(_("Anmeldung wurde storniert."), "success")
    return redirect(url_for("club.event_view", event_id=reg.event_id))


# ---------------------------------------------------------------------------
# Anmeldungen bestätigen / ablehnen (Veranstalter)
# ---------------------------------------------------------------------------

# Standard-Startnummernschema (xx01 = erster Starter pro Block)
_START_NUMBER_SCHEMA_DEFAULT = {
    "Large-1": 1101, "Large-2": 1201, "Large-3": 1301,
    "Intermediate-1": 2101, "Intermediate-2": 2201, "Intermediate-3": 2301,
    "Medium-1": 3101, "Medium-2": 3201, "Medium-3": 3301,
    "Small-1": 4101, "Small-2": 4201, "Small-3": 4301,
}

# Standard-Laufzeit in Sekunden pro Starter
_RUN_TIME_CONFIG_DEFAULT = {"agility": 65, "jumping": 60, "open": 65, "tunnel": 60,
                            "final": 240}

# Export-Label pro Disziplin für die AgilitySoftware. Die Software matcht auf
# exakte Literale ("Tunnellauf", nicht "Tunnel"), darum ein explizites Mapping
# mit capitalize-Fallback für die regulären Disziplinen.
_DISCIPLINE_EXPORT_LABELS = {"tunnel": "Tunnellauf"}


def _export_discipline_label(run_type: str) -> str:
    rt = (run_type or "").lower()
    return _DISCIPLINE_EXPORT_LABELS.get(rt, rt.capitalize())


def _get_startnumber_schema(event) -> dict:
    """Gibt das Event-spezifische Schema zurück, oder den Default."""
    import json as _j
    if event.startnumber_schema:
        try:
            return {k: int(v) for k, v in _j.loads(event.startnumber_schema).items()}
        except Exception:
            pass
    return dict(_START_NUMBER_SCHEMA_DEFAULT)


def _get_run_time_config(event) -> dict:
    """Gibt die Event-spezifische Laufzeit-Konfiguration zurück (Default-Werte für
    fehlende Disziplinen ergänzt, z.B. 'final' bei Alt-Events)."""
    import json as _j
    cfg = dict(_RUN_TIME_CONFIG_DEFAULT)
    if event.run_time_config:
        try:
            cfg.update({k: int(v) for k, v in _j.loads(event.run_time_config).items()})
        except Exception:
            pass
    return cfg


@club_bp.post("/registrations/<int:reg_id>/confirm")
@login_required
def registration_confirm(reg_id):
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)
    if reg.status in (RegistrationStatus.PENDING, RegistrationStatus.SUBMITTED):
        now = datetime.utcnow()
        reg.status = RegistrationStatus.CONFIRMED
        reg.confirmed_at = now
        # Bei ON_PAYMENT bedeutet die Bestätigung durch den Veranstalter zugleich den
        # erfassten Zahlungseingang.
        if reg.event.requires_payment_confirmation and reg.paid_at is None:
            reg.paid_at = now
        db.session.commit()
        # Bestätigungsmail an den Teilnehmer („Startplatz bestätigt")
        try:
            from app.services.email_service import send_registration_confirmation
            send_registration_confirmation(reg)
        except Exception as _mail_exc:
            current_app.logger.warning("Bestätigungsmail (confirm) fehlgeschlagen: %s", _mail_exc)
        flash(_("Anmeldung bestätigt."), "success")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/reject")
@login_required
def registration_reject(reg_id):
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)
    if reg.status != RegistrationStatus.CANCELLED:
        reg.status = RegistrationStatus.CANCELLED
        db.session.commit()
        flash(_("Anmeldung abgelehnt."), "success")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


# ── Wartelisten-Verwaltung (ConfirmationPolicy.AFTER_DEADLINE) ────────────────

def _allocate_registration(reg):
    """Teilt einer Anmeldung einen Startplatz zu: Status → CONFIRMED, confirmed_at
    = jetzt. Die Zuteilungsmail (QR + Zahlungsfrist) wird vom Aufrufer nach dem
    Commit versendet."""
    reg.status = RegistrationStatus.CONFIRMED
    reg.confirmed_at = datetime.utcnow()


def _send_allocation_mail(reg):
    try:
        from app.services.email_service import send_registration_confirmation
        send_registration_confirmation(reg, force_payment=True)
    except Exception as exc:
        current_app.logger.warning("Zuteilungsmail fehlgeschlagen (Reg %s): %s", reg.id, exc)


@club_bp.get("/events/<int:event_id>/waitlist")
@login_required
def event_waitlist(event_id):
    """Wartelisten-Verwaltung: ausstehende, Warteliste- und bestätigte Anmeldungen
    mit manueller Zuteilung + First-come-/Los-Automatik."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    def _regs(status):
        return (
            db.session.execute(
                db.select(Registration)
                .filter_by(event_id=event_id, status=status)
                .order_by(Registration.created_at.asc())
            ).scalars().all()
        )

    pending = _regs(RegistrationStatus.PENDING)
    waitlist = _regs(RegistrationStatus.WAITLIST)
    confirmed = _regs(RegistrationStatus.CONFIRMED)

    is_full, occupied, max_cap, percent = capacity_state(event)
    return render_template(
        "club/event_waitlist.html",
        event=event,
        pending=pending,
        waitlist=waitlist,
        confirmed=confirmed,
        occupied=occupied,
        max_participants=max_cap,
        percent=round(percent * 100) if percent is not None else None,
        is_full=is_full,
    )


@club_bp.post("/events/<int:event_id>/waitlist/confirm")
@login_required
def event_waitlist_confirm(event_id):
    """Einzelne Anmeldung (PENDING oder WAITLIST) bestätigen → Startplatz + Mail."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    reg_id = request.form.get("reg_id", type=int)
    reg = db.session.get(Registration, reg_id) if reg_id else None
    if not reg or reg.event_id != event_id:
        abort(404)
    if reg.status in (RegistrationStatus.PENDING, RegistrationStatus.WAITLIST, RegistrationStatus.SUBMITTED):
        _allocate_registration(reg)
        db.session.commit()
        _send_allocation_mail(reg)
        flash(_("Startplatz zugeteilt: %(dog)s", dog=reg.dog.name if reg.dog else "?"), "success")
    return redirect(url_for("club.event_waitlist", event_id=event_id))


@club_bp.post("/events/<int:event_id>/waitlist/reject")
@login_required
def event_waitlist_reject(event_id):
    """Einzelne Wartelisten-Anmeldung ablehnen → CANCELLED + Absagemail."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    reg_id = request.form.get("reg_id", type=int)
    reg = db.session.get(Registration, reg_id) if reg_id else None
    if not reg or reg.event_id != event_id:
        abort(404)
    if reg.status != RegistrationStatus.CANCELLED:
        reg.status = RegistrationStatus.CANCELLED
        db.session.commit()
        try:
            from app.services.email_service import send_rejection_email
            send_rejection_email(reg)
        except Exception as exc:
            current_app.logger.warning("Absagemail fehlgeschlagen (Reg %s): %s", reg.id, exc)
        flash(_("Anmeldung abgelehnt: %(dog)s", dog=reg.dog.name if reg.dog else "?"), "success")
    return redirect(url_for("club.event_waitlist", event_id=event_id))


def _bulk_allocate(event_id, registrations):
    """Teilt eine Liste von Anmeldungen zu (commit + Mails). Rückgabe: Anzahl."""
    for reg in registrations:
        _allocate_registration(reg)
    if registrations:
        db.session.commit()
        for reg in registrations:
            _send_allocation_mail(reg)
    return len(registrations)


@club_bp.post("/events/<int:event_id>/waitlist/first-come")
@login_required
def event_waitlist_first_come(event_id):
    """First-come: die N ältesten Wartelisten-Anmeldungen zuteilen."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    count = request.form.get("count", type=int) or 0
    if count < 1:
        flash(_("Bitte eine Anzahl ≥ 1 angeben."), "warning")
        return redirect(url_for("club.event_waitlist", event_id=event_id))
    regs = (
        db.session.execute(
            db.select(Registration)
            .filter_by(event_id=event_id, status=RegistrationStatus.WAITLIST)
            .order_by(Registration.created_at.asc())
            .limit(count)
        ).scalars().all()
    )
    n = _bulk_allocate(event_id, regs)
    flash(_("%(n)d Startplätze nach First-come zugeteilt.", n=n), "success")
    return redirect(url_for("club.event_waitlist", event_id=event_id))


@club_bp.post("/events/<int:event_id>/waitlist/lottery")
@login_required
def event_waitlist_lottery(event_id):
    """Los-Verfahren: N zufällige Wartelisten-Anmeldungen zuteilen."""
    import random
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    count = request.form.get("count", type=int) or 0
    if count < 1:
        flash(_("Bitte eine Anzahl ≥ 1 angeben."), "warning")
        return redirect(url_for("club.event_waitlist", event_id=event_id))
    pool = (
        db.session.execute(
            db.select(Registration)
            .filter_by(event_id=event_id, status=RegistrationStatus.WAITLIST)
        ).scalars().all()
    )
    chosen = random.sample(pool, min(count, len(pool)))
    n = _bulk_allocate(event_id, chosen)
    flash(_("%(n)d Startplätze per Los zugeteilt.", n=n), "success")
    return redirect(url_for("club.event_waitlist", event_id=event_id))


@club_bp.post("/events/<int:event_id>/waitlist/promote-next")
@login_required
def event_waitlist_promote_next(event_id):
    """Nachrücken: die älteste Wartelisten-Anmeldung zuteilen (nach Storno)."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    reg = (
        db.session.execute(
            db.select(Registration)
            .filter_by(event_id=event_id, status=RegistrationStatus.WAITLIST)
            .order_by(Registration.created_at.asc())
            .limit(1)
        ).scalars().first()
    )
    if not reg:
        flash(_("Keine Anmeldung auf der Warteliste."), "info")
        return redirect(url_for("club.event_waitlist", event_id=event_id))
    _allocate_registration(reg)
    db.session.commit()
    _send_allocation_mail(reg)
    flash(_("Nachgerückt: %(dog)s", dog=reg.dog.name if reg.dog else "?"), "success")
    return redirect(url_for("club.event_waitlist", event_id=event_id))


@club_bp.post("/registrations/<int:reg_id>/delete")
@login_required
def registration_delete(reg_id):
    """Löscht eine stornierte Anmeldung endgültig (z.B. Testdaten aufräumen)."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)
    if reg.status != RegistrationStatus.CANCELLED:
        flash(_("Nur stornierte Anmeldungen können gelöscht werden."), "danger")
        return redirect(url_for("club.event_detail", event_id=reg.event_id))
    event_id = reg.event_id
    dog_name = reg.dog.name if reg.dog else "?"
    db.session.delete(reg)
    try:
        db.session.commit()
        flash(_("Stornierte Anmeldung für %(dog)s wurde gelöscht.", dog=dog_name), "success")
    except IntegrityError:
        db.session.rollback()
        flash(_("Anmeldung für %(dog)s kann nicht gelöscht werden (noch verknüpfte Daten, z.B. Export/Ergebnis).", dog=dog_name), "danger")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/registrations/<int:reg_id>/reactivate")
@login_required
def registration_reactivate(reg_id):
    """Fügt eine stornierte Anmeldung wieder ein (Veranstalter), Status → CONFIRMED.

    Die Startnummer bleibt beim Stornieren erhalten (cancel/reject setzen nur den
    Status) und wird hier zurückgegeben — es sei denn, sie ist inzwischen von einer
    aktiven Anmeldung belegt; dann gibt es die erste freie Nummer nach Schema. War
    keine gespeichert und hat das Event bereits Startnummern, wird ebenfalls die
    erste freie vergeben (Wunsch Chris 2026-11-27)."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)
    if reg.status != RegistrationStatus.CANCELLED:
        flash(_("Nur stornierte Anmeldungen können wieder eingefügt werden."), "info")
        return redirect(url_for("club.event_detail", event_id=reg.event_id))

    event = reg.event
    reg.status = RegistrationStatus.CONFIRMED

    from app.blueprints.admin.routes_aoa_import import _next_start_number
    if reg.start_number is not None:
        # Gespeicherte Nummer nur zurückgeben, wenn sie nicht inzwischen von einer
        # aktiven Anmeldung belegt ist (sonst Doppelvergabe).
        taken = db.session.execute(
            db.select(Registration.id).filter(
                Registration.event_id == reg.event_id,
                Registration.id != reg.id,
                Registration.start_number == reg.start_number,
                Registration.status != RegistrationStatus.CANCELLED,
            )
        ).first() is not None
        if taken:
            reg.start_number = _next_start_number(event, reg.category_code, reg.class_level)
    else:
        reg.start_number = _next_start_number(event, reg.category_code, reg.class_level)

    db.session.commit()
    dog_name = reg.dog.name if reg.dog else "?"
    if reg.start_number is not None:
        flash(_("%(dog)s wurde wieder eingefügt (Startnummer %(nr)s).",
                dog=dog_name, nr=reg.start_number), "success")
    else:
        flash(_("%(dog)s wurde wieder eingefügt.", dog=dog_name), "success")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/toggle-in-season-admin")
@login_required
def registration_toggle_in_season_admin(reg_id):
    """Veranstalter markiert eine Hündin als läufig (oder hebt es auf).

    Die Startnummer bleibt unverändert — die Läufig-Hündin startet lediglich
    am Schluss ihres Laufes, sofern das Turnier so eingestellt ist.
    """
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)
    if not reg.event.allows_bitches_in_season:
        flash(_("Dieses Turnier erlaubt keine läufigen Hündinnen."), "danger")
        return redirect(url_for("club.event_detail", event_id=reg.event_id))
    # Rüden (M) nie läufig — nur Hündinnen/unbekannt. Aufheben bleibt erlaubt.
    if not reg.is_in_season and reg.dog and reg.dog.sex == "M":
        flash(_("Nur Hündinnen können als läufig markiert werden."), "danger")
        return redirect(url_for("club.event_detail", event_id=reg.event_id))

    reg.is_in_season = not reg.is_in_season
    db.session.commit()

    if reg.is_in_season:
        flash(_("%(dog)s als läufig markiert.", dog=reg.dog.name), "info")
    else:
        flash(_("Läufig-Markierung für %(dog)s aufgehoben.", dog=reg.dog.name), "info")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/toggle-bccs-sm")
@login_required
def registration_toggle_bccs_sm(reg_id):
    """Veranstalter setzt/entfernt das BCCS-SM-Flag einer Anmeldung von Hand
    (z.B. wenn der AOA-Import die SMQ-Spalte nicht enthielt oder der Teilnehmer
    nachträglich an- bzw. abgemeldet wird)."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)

    reg.bccs_sm = not reg.bccs_sm
    db.session.commit()

    if reg.bccs_sm:
        flash(_("%(dog)s für BCCS-SM markiert.", dog=reg.dog.name if reg.dog else "?"), "info")
    else:
        flash(_("BCCS-SM-Markierung für %(dog)s aufgehoben.", dog=reg.dog.name if reg.dog else "?"), "info")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/toggle-fmbb")
@login_required
def registration_toggle_fmbb(reg_id):
    """Veranstalter setzt/entfernt das FMBB-Quali-Flag einer Anmeldung von Hand.

    Die FMBB-WM-Anmeldung läuft separat über den SKBS; der Veranstalter markiert
    hier die gemeldeten Teams (aus der SKBS-Lizenzliste). Das Flag wird im
    Event-Paket exportiert und von der AgilitySoftware als entry["is_fmbb"] für
    die FMBB-Quali-Auswertung gelesen (eigene SCT, L2+L3-Rangliste, Punkte)."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)

    reg.is_fmbb = not reg.is_fmbb
    db.session.commit()

    if reg.is_fmbb:
        flash(_("%(dog)s für FMBB-Quali markiert.", dog=reg.dog.name if reg.dog else "?"), "info")
    else:
        flash(_("FMBB-Markierung für %(dog)s aufgehoben.", dog=reg.dog.name if reg.dog else "?"), "info")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/toggle-skbs-sm")
@login_required
def registration_toggle_skbs_sm(reg_id):
    """Veranstalter setzt/entfernt das SKBS-SM-Flag einer Anmeldung von Hand.

    Eigenständiger Marker (unabhängig von FMBB): am selben Large-Event können
    Teilnehmer nur SM, nur FMBB-Quali, beides oder gar keine Sonderwertung laufen.
    Das Flag wird im Event-Paket exportiert und von der AgilitySoftware als
    entry["skbs_sm"] gelesen (nur markierte Hunde zählen für Quote/Quali/Nachrücken)."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)

    reg.skbs_sm = not reg.skbs_sm
    db.session.commit()

    if reg.skbs_sm:
        flash(_("%(dog)s für SKBS-SM markiert.", dog=reg.dog.name if reg.dog else "?"), "info")
    else:
        flash(_("SKBS-SM-Markierung für %(dog)s aufgehoben.", dog=reg.dog.name if reg.dog else "?"), "info")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/class")
@login_required
def registration_set_class(reg_id):
    """Veranstalter ändert Kategorie/Klasse einer einzelnen Anmeldung.

    Wirkt standardmässig nur auf diese Anmeldung. Ist das Häkchen ``update_dog``
    gesetzt, werden zusätzlich die Stammdaten des Hundes nachgezogen (betrifft
    dann künftige Anmeldungen und andere Turniere) — anders als der Eigentümer-
    Self-Service (:func:`dog_update_class`), der immer die Stammdaten ändert.
    """
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)

    category = (request.form.get("category") or "").strip().upper()
    class_raw = (request.form.get("class_level") or "").strip()
    try:
        class_level = int(class_raw)
    except (TypeError, ValueError):
        class_level = 0
    category_full = _CATEGORY_CODE_MAP.get(category)
    if not category_full or class_level not in (1, 2, 3):
        flash(_("Bitte eine gültige Kategorie (S/M/I/L) und Klasse (1–3) wählen."), "danger")
        return redirect(url_for("club.event_detail", event_id=reg.event_id))

    reg.category_code = category_full
    reg.class_level = class_level
    if request.form.get("update_dog") and reg.dog:
        reg.dog.category = category
        reg.dog.class_level = class_level

    db.session.commit()

    msg = str(_("Kategorie/Klasse für %(dog)s auf %(cat)s / Klasse %(cls)s geändert.",
                dog=(reg.dog.name if reg.dog else "?"), cat=category, cls=class_level))
    if reg.event.start_numbers_generated_at is not None:
        msg += " " + str(_("Startnummern und Startlisten sollten neu erzeugt werden."))
    flash(msg, "success")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/rename")
@login_required
def registration_rename(reg_id):
    """Veranstalter korrigiert Hunde-/Hundeführernamen einer Anmeldung.

    Anders als in der Offline-Software, wo der Name als eingefrorener String am
    Event-Entry hängt, sind Hund und Hundeführer hier Stammdaten (Dog/Person) mit
    Live-Verknüpfung. Die Korrektur betrifft daher den Hund bzw. die Person
    überall (alle Turniere) – das ist für Tippfehler-Korrekturen gewollt.
    Startnummer und Anmeldung bleiben unberührt.
    """
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)

    new_dog = (request.form.get("dog_name") or "").strip()
    new_first = (request.form.get("handler_first_name") or "").strip()
    new_last = (request.form.get("handler_last_name") or "").strip()

    changed = False
    if new_dog and reg.dog and reg.dog.name != new_dog:
        reg.dog.name = new_dog
        changed = True
    if reg.handler:
        if new_first and reg.handler.first_name != new_first:
            reg.handler.first_name = new_first
            changed = True
        if new_last and reg.handler.last_name != new_last:
            reg.handler.last_name = new_last
            changed = True

    if changed:
        db.session.commit()
        flash(_("Name korrigiert (gilt in den Stammdaten für alle Turniere)."), "success")
    else:
        flash(_("Keine Änderung."), "info")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/registrations/<int:reg_id>/change_handler")
@login_required
def registration_change_handler(reg_id):
    """Hundeführer EINER Anmeldung wechseln (nur FK-Reassign dieser Anmeldung).

    Anders als registration_rename: ändert NICHT die Person-Stammdaten, sondern
    hängt nur reg.handler_id auf eine andere Person um – betrifft also
    ausschliesslich diese eine Anmeldung, nicht alle Hunde der bisherigen
    Person.
    """
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)

    existing_id = (request.form.get("existing_handler_id") or "").strip()
    new_first = (request.form.get("new_handler_first_name") or "").strip()
    new_last = (request.form.get("new_handler_last_name") or "").strip()

    person = None
    if existing_id.isdigit():
        person = db.session.get(Person, int(existing_id))
    elif new_first and new_last:
        person = db.session.execute(
            db.select(Person).filter_by(first_name=new_first, last_name=new_last)
        ).scalars().first()
        if person is None:
            person = Person(first_name=new_first, last_name=new_last)
            db.session.add(person)
            db.session.flush()

    if person and person.id != reg.handler_id:
        reg.handler_id = person.id
        db.session.commit()
        flash(_("Hundeführer gewechselt (betrifft nur diese Anmeldung)."), "success")
    else:
        flash(_("Keine Änderung."), "info")
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


def _normalize_license_no(raw: str) -> str:
    """Lizenznummer vereinheitlichen (CH = nur Ziffern, Ausland = AAA-Rest)."""
    raw = (raw or "").strip()
    if raw.isdigit():
        return raw
    if "-" in raw:
        prefix, rest = raw.split("-", 1)
        return f"{prefix.upper()}-{rest}"
    return raw.upper()


def _detect_license_kind(license_no: str) -> LicenseKind:
    return LicenseKind.CH if (license_no or "").strip().isdigit() else LicenseKind.FOREIGN


def _last_club_name_for_dog(dog_id: int, exclude_event_id: int | None = None):
    """Jüngster nicht-leerer ``club_name`` aus früheren Anmeldungen desselben
    Hundes — die ``Registration``-Zeilen SIND die Vereins-Historie (es gibt kein
    separates Feld am Dog). Dient zum Vorbelegen des Vereins beim manuellen
    Nachmelden, damit der Veranstalter nicht nachschlagen muss (Wunsch Chris
    2026-11-27). ``club_name`` ist die SKG-Vereinsnummer (wie im AOA-Import)."""
    q = (
        db.select(Registration.club_name)
        .filter(
            Registration.dog_id == dog_id,
            Registration.club_name.isnot(None),
            Registration.club_name != "",
            Registration.status != RegistrationStatus.CANCELLED,
        )
        .order_by(Registration.created_at.desc())
    )
    if exclude_event_id is not None:
        q = q.filter(Registration.event_id != exclude_event_id)
    for (club_name,) in db.session.execute(q.limit(5)).all():
        value = (club_name or "").strip()
        if value:
            return value
    return None


@club_bp.get("/events/<int:event_id>/registrations/lookup")
@login_required
def registration_lookup(event_id):
    """LIZ-Abfrage für die Veranstalter-Teilnehmererfassung (JSON).

    Prüft, ob ein Hund mit dieser Lizenznummer bereits in der DB existiert,
    und ob er für dieses Turnier schon angemeldet ist.
    """
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    license_no = _normalize_license_no(request.args.get("license_no", ""))
    if not license_no:
        return {"found": False}

    dog = db.session.execute(
        db.select(Dog).filter_by(license_no=license_no)
    ).scalar_one_or_none()
    if dog is None:
        return {"found": False, "license_no": license_no}

    already = db.session.execute(
        db.select(Registration).filter_by(event_id=event_id, dog_id=dog.id)
        .filter(Registration.status != RegistrationStatus.CANCELLED)
    ).scalar_one_or_none() is not None

    handler_first_name = ""
    handler_last_name = ""
    owner = db.session.execute(
        db.select(DogOwner).filter_by(dog_id=dog.id)
    ).scalars().first()
    if owner and owner.person:
        handler_first_name = owner.person.first_name or ""
        handler_last_name = owner.person.last_name or ""
    handler_name = f"{handler_first_name} {handler_last_name}".strip()

    # Zuletzt gemeldeter Verein (Vereinsnummer) + aufgelöster Name als Vorschlag.
    suggested_club = _last_club_name_for_dog(dog.id, exclude_event_id=event_id)
    club_display = ""
    if suggested_club:
        if suggested_club.isdigit():
            club = db.session.execute(
                db.select(Club).filter_by(vereinsnummer=suggested_club)
            ).scalar_one_or_none()
            club_display = club.name if club else suggested_club
        else:
            club_display = suggested_club

    return {
        "found": True,
        "license_no": license_no,
        "dog_name": dog.name or "",
        "breed": dog.breed or "",
        "microchip": dog.microchip or "",
        "shsb": dog.shsb or "",
        "category": dog.category or "",
        "class_level": dog.class_level or 1,
        "handler_name": handler_name,
        "handler_first_name": handler_first_name,
        "handler_last_name": handler_last_name,
        "already_registered": already,
        "club_name": suggested_club or "",
        "club_display": club_display,
    }


@club_bp.post("/events/<int:event_id>/registrations/add")
@login_required
def registration_add(event_id):
    """Veranstalter fügt einen Teilnehmer manuell hinzu.

    Hund wird per Lizenznummer in der DB gesucht; existiert er nicht, wird er
    neu angelegt. Die Verknüpfung mit einem Benutzerkonto erfolgt erst, wenn
    sich der Eigentümer später selbst anmeldet.
    """
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    license_no = _normalize_license_no(request.form.get("license_no", ""))
    dog_name   = (request.form.get("dog_name") or "").strip()
    breed      = (request.form.get("breed") or "").strip()
    microchip  = (request.form.get("microchip") or "").strip()
    shsb       = (request.form.get("shsb") or "").strip()
    category   = (request.form.get("category") or "").strip().upper()   # L/I/M/S
    class_raw  = (request.form.get("class_level") or "").strip()
    first_name = (request.form.get("handler_first_name") or "").strip()
    last_name  = (request.form.get("handler_last_name") or "").strip()
    club_name  = (request.form.get("club_name") or "").strip()
    is_in_season = bool(request.form.get("is_in_season"))

    if not license_no:
        flash(_("Bitte eine Lizenznummer angeben."), "danger")
        return redirect(url_for("club.event_detail", event_id=event_id))

    try:
        class_level = int(class_raw)
    except (TypeError, ValueError):
        class_level = 0
    if class_level not in (1, 2, 3):
        flash(_("Bitte eine gültige Klasse (1–3) wählen."), "danger")
        return redirect(url_for("club.event_detail", event_id=event_id))

    category_full = _CATEGORY_CODE_MAP.get(category)
    if not category_full:
        flash(_("Bitte eine gültige Kategorie (S/M/I/L) wählen."), "danger")
        return redirect(url_for("club.event_detail", event_id=event_id))

    # 1. Hund finden oder anlegen
    dog = db.session.execute(
        db.select(Dog).filter_by(license_no=license_no)
    ).scalar_one_or_none()
    if dog is None:
        if not dog_name:
            flash(_("Neuer Hund: bitte den Hundenamen angeben."), "danger")
            return redirect(url_for("club.event_detail", event_id=event_id))
        # Chip-Pflicht (SW-Guide M-03): ein neuer Hund braucht eine Chip-Nr.
        if not microchip:
            flash(_("Neuer Hund: bitte die Chip-Nr. angeben (Pflicht)."), "danger")
            return redirect(url_for("club.event_detail", event_id=event_id))
        try:
            dog = Dog(
                name=dog_name,
                breed=breed or None,
                microchip=microchip or None,
                shsb=shsb or None,
                license_no=license_no,
                license_kind=_detect_license_kind(license_no),
                category=category,
                class_level=class_level,
            )
            db.session.add(dog)
            db.session.flush()
        except ValueError as exc:
            db.session.rollback()
            flash(_("Ungültige Lizenznummer: %(err)s", err=str(exc)), "danger")
            return redirect(url_for("club.event_detail", event_id=event_id))
    else:
        if dog_name and dog.name != dog_name:
            dog.name = dog_name
        if breed and dog.breed != breed:
            dog.breed = breed
        if microchip and not dog.microchip:
            dog.microchip = microchip
        if shsb and not dog.shsb:
            dog.shsb = shsb
        # Chip-Pflicht (SW-Guide M-03): auch ein bestehender Hund muss eine Chip-Nr.
        # haben – fehlt sie und wurde keine mitgegeben, hier zur Ergänzung auffordern.
        if not dog.microchip:
            db.session.rollback()
            flash(_("Für diesen Hund fehlt die Chip-Nr. (Pflicht) – bitte Chip-Nr. ergänzen."), "danger")
            return redirect(url_for("club.event_detail", event_id=event_id))

    # 2. Schon für dieses Turnier angemeldet?
    existing = db.session.execute(
        db.select(Registration).filter_by(event_id=event_id, dog_id=dog.id)
        .filter(Registration.status != RegistrationStatus.CANCELLED)
    ).scalar_one_or_none()
    if existing is not None:
        flash(_("%(dog)s ist für dieses Turnier bereits angemeldet.", dog=dog.name), "warning")
        return redirect(url_for("club.event_detail", event_id=event_id))

    # 3. Hundeführer (Person) finden oder anlegen
    person = None
    if first_name or last_name:
        person = db.session.execute(
            db.select(Person).filter_by(first_name=first_name, last_name=last_name)
        ).scalars().first()
        if person is None:
            person = Person(first_name=first_name, last_name=last_name)
            db.session.add(person)
            db.session.flush()
        exists_owner = db.session.execute(
            db.select(DogOwner).filter_by(dog_id=dog.id, person_id=person.id)
        ).scalar_one_or_none()
        if exists_owner is None:
            db.session.add(DogOwner(
                dog_id=dog.id, person_id=person.id, role=DogOwnerRole.HANDLER,
            ))

    # Verein: wenn der Veranstalter keinen angegeben hat, den zuletzt gemeldeten
    # Verein dieses Hundes übernehmen (Wunsch Chris 2026-11-27) — spart das
    # Nachschlagen. Das Formular ist via Lookup ohnehin vorbelegt; das hier ist
    # der Server-seitige Fallback (z.B. wenn das JS nicht lief).
    if not club_name:
        club_name = _last_club_name_for_dog(dog.id, exclude_event_id=event_id) or ""

    # 4. Registrierung anlegen — vom Veranstalter erfasst → direkt bestätigt
    reg = Registration(
        event_id=event_id,
        dog_id=dog.id,
        handler_id=person.id if person else None,
        category_code=category_full,
        class_level=class_level,
        status=RegistrationStatus.CONFIRMED,
        club_name=club_name or None,
        is_in_season=is_in_season if event.allows_bitches_in_season else False,
        # WKO-Bestätigung (SW-Guide M-01): bei manueller Anlage durch den Veranstalter
        # stellvertretend erfasst (nicht vom Teilnehmer selbst bestätigt).
        wko_accepted=True,
        wko_accepted_at=datetime.utcnow(),
        wko_by_organizer=True,
    )
    db.session.add(reg)

    # Erste freie Startnummer nach Schema vergeben, SOFERN das Event bereits
    # Startnummern erhalten hat (sonst bleibt sie None und wird bei der regulären
    # Bulk-Vergabe mit erzeugt). Wiederverwendung der bestehenden Nachzügler-Logik
    # aus dem AOA-Import (hängt ans Kategorie-Band an, kollidiert nie).
    from app.blueprints.admin.routes_aoa_import import _next_start_number
    reg.start_number = _next_start_number(event, category_full, class_level)

    db.session.commit()
    if reg.start_number is not None:
        flash(_("%(dog)s wurde hinzugefügt (Startnummer %(nr)s).",
                dog=dog.name, nr=reg.start_number), "success")
    else:
        flash(_("%(dog)s wurde hinzugefügt.", dog=dog.name), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/confirm-all")
@login_required
def event_confirm_all(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    pending = db.session.execute(
        db.select(Registration).filter_by(event_id=event_id)
        .filter(Registration.status.in_([
            RegistrationStatus.PENDING,
            RegistrationStatus.SUBMITTED,
        ]))
    ).scalars().all()
    for reg in pending:
        reg.status = RegistrationStatus.CONFIRMED
    db.session.commit()
    flash(_("%(n)s Anmeldungen bestätigt.", n=len(pending)), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/assign-startnumbers")
@login_required
def event_assign_startnumbers(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    # Ziel: gleichmässige Pausen für Handler mit mehreren Hunden im selben Block.
    # Massgeblich ist die SPREIZUNG Block/N (N = eigene Hunde im Block), nicht die
    # Blockgrösse: ergibt die gleichmässige Verteilung schon >= EVEN_THRESHOLD
    # Startplätze Abstand, wird gleichmässig verteilt (Soll-Lücke Block/N). Reicht
    # das nicht, werden die eigenen Hunde maximal gespreizt (Soll-Lücke Block/(N-1),
    # d.h. auf die Block-Extreme) → grösstmöglicher Abstand.
    EVEN_THRESHOLD = 20   # ab dieser Spreizung (Block/N) gleichmässig statt maximal spreizen
    NEG_INF = -10_000     # Sentinel: Handler hatte in diesem Event noch keinen Hund

    # ── Alle bestätigten Anmeldungen ─────────────────────────────────────────
    confirmed = db.session.execute(
        db.select(Registration)
        .filter_by(event_id=event_id, status=RegistrationStatus.CONFIRMED)
    ).scalars().all()

    # ── Globale Block-Reihenfolge aus Ring 1 (sort_index) ────────────────────
    # Jeder unique (category_code, class_level) erscheint nur einmal.
    ring1_blocks = db.session.execute(
        db.select(ScheduleBlock)
        .filter_by(event_id=event_id, ring="Ring 1")
        .filter(ScheduleBlock.block_type == "run")
        .order_by(ScheduleBlock.sort_index)
    ).scalars().all()

    # Regelsatz: "per_category" vergibt Startnummern KLASSENÜBERGREIFEND pro
    # Kategorie (z.B. HCS-Freitag-Tunnellauf, der pro Kategorie gewertet wird).
    # Default/alle anderen Werte = bisheriges Verhalten pro (Kategorie, Klasse).
    per_category = (event.start_numbers_rule_set or "").strip().lower() == "per_category"

    def _group_key(category_code, class_level):
        return (category_code,) if per_category else (category_code, class_level)

    seen_keys: set = set()
    ordered_keys: list = []
    for b in ring1_blocks:
        if b.category_code and (per_category or b.class_level):
            key = _group_key(b.category_code, b.class_level)
            if key not in seen_keys:
                seen_keys.add(key)
                ordered_keys.append(key)

    # ── Anmeldungen gruppieren (pro Kategorie bzw. pro Kategorie+Klasse) ─────
    from collections import defaultdict
    regs_by_key: dict = defaultdict(list)
    for reg in confirmed:
        regs_by_key[_group_key(reg.category_code, reg.class_level)].append(reg)

    # Blöcke die nicht in Ring 1 stehen → hinten, alphabetisch sortiert
    for key in sorted(set(regs_by_key.keys()) - seen_keys):
        ordered_keys.append(key)

    # ── Gap-bewusste Platzierung ─────────────────────────────────────────────
    # handler_last_global: letzte globale Position des Handlers (für Lücken-Prüfung)
    handler_last_global: dict = {}   # handler_id → int
    schema   = _get_startnumber_schema(event)
    fallback = 9001
    global_offset = 0

    for key in ordered_keys:
        regs = regs_by_key.get(key, [])
        if not regs:
            continue

        n        = len(regs)
        cat      = key[0]

        # Handler mit mehreren Hunden zuerst verarbeiten (mehr Spielraum nötig)
        handler_count: dict = defaultdict(int)
        for reg in regs:
            if reg.handler_id:
                handler_count[reg.handler_id] += 1

        # Sortierung: läufige Hündinnen ans Ende (nur wenn im Turnier so
        # eingestellt), Mehrfach-Handler zuerst (brauchen mehr Spielraum für
        # die Abstands-Platzierung unten), danach Zufall statt handler_id/r.id.
        # Reglement verlangt eine zufällige Startnummernvergabe; mit handler_id
        # als Tiebreak landeten Personen, die in derselben Sitzung registriert
        # wurden (z.B. Paare/Familien, fast aufeinanderfolgende DB-IDs), über
        # alle Turniere hinweg immer an denselben Plätzen nahe beieinander.
        # Die eigenen Hunde eines Mehrfach-Handlers dürfen ihre Reihenfolge
        # (wer zuerst kommt) ruhig von Event zu Event wechseln.
        start_last = event.bitches_in_season_start_last
        sorted_regs = sorted(regs, key=lambda r: (
            1 if (start_last and r.is_in_season) else 0,
            -(handler_count.get(r.handler_id, 1)),
            random.random(),
        ))

        placed: list = [None] * n

        for reg in sorted_regs:
            hid        = reg.handler_id
            last_global = handler_last_global.get(hid, NEG_INF)

            # Soll-Lücke zwischen zwei eigenen Hunden desselben Handlers – massgeblich
            # ist die gleichmässige Spreizung Block/N:
            #   Block/N >= EVEN_THRESHOLD → Block/N: gleichmässig verteilen, die
            #     Pause ist schon genügend gross.
            #   Block/N <  EVEN_THRESHOLD → Block/(N-1): Hunde maximal auf die
            #     Block-Extreme spreizen (N=2 → ganzer Block zwischen den Läufen),
            #     um den grösstmöglichen Abstand herauszuholen.
            # Einzelhund-Handler haben keine Soll-Lücke (0) und füllen die
            # restlichen Slots. Lässt sich die Lücke nicht einhalten (zu wenige
            # Starter), greift unten der Best-effort-Fallback (max. Abstand).
            own_count = handler_count.get(hid, 1)
            if own_count > 1:
                if n / own_count >= EVEN_THRESHOLD:
                    desired_gap = n // own_count
                else:
                    desired_gap = n // (own_count - 1)
            else:
                desired_gap = 0

            # Ersten freien Slot suchen, der die Soll-Lücke einhält
            placed_ok = False
            for p in range(n):
                if placed[p] is not None:
                    continue
                if global_offset + p - last_global >= desired_gap:
                    placed[p] = reg
                    handler_last_global[hid] = global_offset + p
                    placed_ok = True
                    break

            if not placed_ok:
                # Lücke nicht einzuhalten (zu wenig Starter) → best effort:
                # kleinsten Abstand wählen
                best_p, best_gap = None, -1
                for p in range(n):
                    if placed[p] is not None:
                        continue
                    gap = global_offset + p - last_global
                    if gap > best_gap:
                        best_gap, best_p = gap, p
                if best_p is not None:
                    placed[best_p] = reg
                    handler_last_global[hid] = global_offset + best_p

        # Startnummern aus Schema zuweisen. Im per_category-Modus klassen-
        # übergreifend mit X0XX-Basis (Tausender = Kategorie aus dem Schema,
        # z.B. Large 1xxx → 1001, Small 4xxx → 4001); sonst pro (Kat, Klasse).
        if per_category:
            cat_base = schema.get(f"{cat}-1")
            base_nr  = (cat_base // 1000) * 1000 + 1 if cat_base is not None else None
        else:
            base_nr  = schema.get(f"{cat}-{key[1]}")

        for p, reg in enumerate(placed):
            if reg is None:
                continue
            reg.start_number = (base_nr + p) if base_nr is not None else fallback
            if base_nr is None:
                fallback += 1

        global_offset += n

    event.start_numbers_generated_at = datetime.utcnow()
    db.session.commit()
    flash(_("Startnummern wurden vergeben."), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.get("/events/<int:event_id>/export.zip")
@login_required
def event_export_zip(event_id):
    """Export eines Turniers als ZIP für den Import in die AgilitySoftware."""
    if not current_user.is_superadmin:
        abort(403)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)

    # Hartes Export-Gate: alle PFLICHT-Punkte der Turnier-Checkliste müssen grün
    # sein. Superadmin kann mit ?force=1 überschreiben (z.B. Turnier ohne AIS,
    # Halloween-Tunnellauf). Gleiche Quelle wie die Checklisten-Badges.
    from app.services.event_checklist import event_export_blockers
    blockers = event_export_blockers(event)
    if blockers and not request.args.get("force", type=int):
        _labels = {
            "grunddaten": _("Grunddaten inkl. AIS-Nummer"),
            "laeufe": _("Läufe"),
            "richter": _("Anwesende Richter"),
            "zeitplan": _("Zeitplan"),
        }
        flash(_("Export nicht möglich — es fehlen noch Pflichtangaben: %(items)s. "
                "Bitte zuerst die Turnier-Checkliste vervollständigen.",
                items=", ".join(str(_labels[k]) for k in blockers)), "warning")
        return redirect(url_for("club.event_detail", event_id=event.id))

    from .schedule_utils import parse_ring_start_times

    # ── Bestätigte Anmeldungen ────────────────────────────────────────────────
    confirmed = db.session.execute(
        db.select(Registration)
        .filter_by(event_id=event_id, status=RegistrationStatus.CONFIRMED)
        .order_by(Registration.category_code, Registration.class_level,
                  Registration.start_number)
    ).scalars().all()

    # ── Disziplinen aus den Turnierläufen ─────────────────────────────────────
    disciplines = sorted({r.run_type for r in event.runs}) if event.runs else ["agility"]

    # ── external_id sicherstellen (für Rück-Zuordnung beim Result-Export) ──────
    if not event.external_id:
        import uuid as _uuid
        event.external_id = _uuid.uuid4().hex
        db.session.commit()

    # ── manifest.json ─────────────────────────────────────────────────────────
    manifest = {"schema": "agility.exchange.eventexport.v1"}

    # ── event.json ────────────────────────────────────────────────────────────
    event_payload = {
        "event": {
            "external_id":        event.external_id,
            "name":               event.name or "",
            "date":               event.starts_at.strftime("%Y-%m-%d") if event.starts_at else "",
            "club_number":        event.organiser_club.vereinsnummer if event.organiser_club else "",
            "event_number":       event.ais_turniernummer or "",
            "location":           event.location or "",
            "lizenzcheck_done_at": event.lizenzcheck_done_at.isoformat() if event.lizenzcheck_done_at else None,
            # Event-Typ (z.B. "bccs_sm") — die AgilitySoftware leitet daraus die
            # Veranstaltungsart ab (BCCS-SM-Dashboard, is_final-Läufe, SM-Flag).
            "type":               event.type or "regular",
            "allows_bitches_in_season":     event.allows_bitches_in_season,
            "bitches_in_season_start_last": event.bitches_in_season_start_last,
        }
    }

    # ── entities.json ─────────────────────────────────────────────────────────
    handlers_seen: set = set()
    handlers_list = []
    dogs_list     = []

    for reg in confirmed:
        if reg.handler_id and reg.handler_id not in handlers_seen:
            handlers_seen.add(reg.handler_id)
            p = reg.handler
            if p:
                handlers_list.append({
                    "external_id": str(reg.handler_id),
                    "firstname":   p.first_name or "",
                    "lastname":    p.last_name  or "",
                    # Franz. Zusatzfelder des Laeufers (CNEAC-Formular), nur bei
                    # FR-Teilnehmern gesetzt.
                    "fr_licence":  p.fr_license_no or "",
                    "fr_club":     p.fr_club or "",
                    "fr_regionale": p.fr_regionale or "",
                })
        if reg.dog and reg.dog.license_no:
            dogs_list.append({
                "license_no":          reg.dog.license_no,
                "dog_name":            reg.dog.name or "",
                "handler_external_id": str(reg.handler_id) if reg.handler_id else "",
                "category_code":       reg.category_code or "",
                "class_level":         str(reg.class_level),
                # Rasse — die AgilitySoftware liest sie ausschliesslich aus
                # entities.dogs[].breed (_merge_eventexport_dogs → "Rasse").
                # Teil des Portal→Software-Kontrakts, siehe
                # test_club_export_contract.py.
                "breed":               reg.dog.breed or "",
                # Franz. Zusatzfelder des Hundes (CNEAC-Formular).
                "fapac":               reg.dog.fapac_no or "",
                "sexe":                reg.dog.sex or "",
                # Chip-/Transpondernummer (optional, dt. VDH-Auslandsergebnis-Formular).
                "chip":                reg.dog.microchip or "",
            })

    entities = {"handlers": handlers_list, "dogs": dogs_list}

    # ── registrations.json ────────────────────────────────────────────────────
    # Eine Zeile pro (Anmeldung × Disziplin), damit AgilitySoftware
    # je einen Lauf pro (Disziplin, Kategorie, Klasse) anlegt.
    registrations = []
    # Effektiver „am Schluss starten"-Status: nur wenn die Hündin läufig ist UND
    # das Turnier läufige Hündinnen am Schluss starten lässt. Die AgilitySoftware
    # setzt is_in_season-Starter direkt ans Ende des Laufes — die Startnummer
    # bleibt dabei unverändert.
    season_start_last = event.bitches_in_season_start_last
    for reg in confirmed:
        for disc in disciplines:
            registrations.append({
                "registration_external_id": f"{reg.id}_{disc}",
                "license_no":               reg.dog.license_no if reg.dog else "",
                "dog_name":                 reg.dog.name       if reg.dog else "",
                "handler_first_name":       reg.handler.first_name if reg.handler else "",
                "handler_last_name":        reg.handler.last_name  if reg.handler else "",
                "discipline":               _export_discipline_label(disc),  # "Agility" / "Tunnellauf"
                "category_code":            reg.category_code or "",
                "class_level":              str(reg.class_level),
                "is_in_season":             bool(reg.is_in_season and season_start_last),
                # Vereinsnummer — die AgilitySoftware liest sie je Registration
                # (_apply_eventexport_registrations → Handler-"Vereinsnummer").
                # Roh-club_name = SKG-Vereinsnummer (identisch zu
                # exchange_service.build_event_export_zip), nicht der aufgelöste
                # Anzeigename. Teil des Portal→Software-Kontrakts, siehe
                # test_club_export_contract.py.
                "club_name":                reg.club_name or "",
                # BCCS-SM-Teilnahme-Flag (vom Portal gesetzt). Die AgilitySoftware
                # liest es als entry["bccs_sm"] für die SM-Finalisten-Ableitung
                # (_apply_eventexport_registrations → _sm_keys).
                "bccs_sm":                  bool(reg.bccs_sm),
                # SKBS-SM-Teilnahme-Flag (vom Portal gesetzt, eigenständig von FMBB/BCCS).
                # Die AgilitySoftware liest es als entry["skbs_sm"] und filtert damit die
                # SKBS-SM-Auswertung auf die gemeldeten SM-Hunde (skbs_sm_qualification).
                "skbs_sm":                  bool(reg.skbs_sm),
                # FMBB-Quali-Teilnahme-Flag (vom Portal gesetzt). Die AgilitySoftware
                # liest es als entry["is_fmbb"] für die FMBB-Quali-Auswertung.
                "is_fmbb":                  bool(reg.is_fmbb),
            })

    # ── start_numbers.json ────────────────────────────────────────────────────
    has_numbers = event.start_numbers_generated_at is not None
    sn_entries  = []
    if has_numbers:
        for reg in confirmed:
            if reg.start_number and reg.dog and reg.dog.license_no:
                sn_entries.append({
                    "license_no": reg.dog.license_no,
                    "start_no":   reg.start_number,
                })
    start_numbers_payload = {"locked": has_numbers, "start_numbers": sn_entries}

    # ── schedule.json ─────────────────────────────────────────────────────────
    sched_blocks = db.session.execute(
        db.select(ScheduleBlock).filter_by(event_id=event_id)
        .order_by(ScheduleBlock.ring, ScheduleBlock.sort_index)
    ).scalars().all()

    schedule_blocks_out = []
    for b in sched_blocks:
        # Ring-Nummer aus "Ring 1", "Ring 2" extrahieren
        ring_num = 1
        for part in (b.ring or "").split():
            if part.isdigit():
                ring_num = int(part)
                break

        blk: dict = {
            "ring":       ring_num,
            "sort_index": b.sort_index,
            "block_type": b.block_type,
            "notes":      b.notes or "",
        }
        if b.block_type == "run":
            # Richter wird am verknüpften EventRun gehalten (b.judge leitet ab).
            effective_judge = b.judge
            blk.update({
                "discipline":    _export_discipline_label(b.discipline),
                "category_code": b.category_code or "",
                "class_level":   str(b.class_level) if b.class_level else "",
                # Titel mitgeben (z.B. "Januarloch Open Large alle Klassen"), damit
                # die Software den Zusatztext im Zeitplan zeigt statt neu zu
                # generieren. Leer bei Standard-Läufen → Software generiert selbst.
                "title":         b.title or "",
                "judge_ais_id":  effective_judge.ais_judge_id if effective_judge else None,
                "judge_name":    effective_judge.full_name if effective_judge else None,
            })
        elif b.block_type == "final":
            # Finalblock: Dauer aus Finalteilnehmern × Sek./Finalstarter. Als
            # duration_minutes exportiert, damit auch ein naiver Konsument (der
            # "final" nicht kennt) eine sinnvolle Dauer hat.
            from .schedule_utils import final_participant_total
            fp_total = (b.participant_count_override
                        if b.participant_count_override is not None
                        else final_participant_total(event.final_participants))
            # Final-Block mit Disziplin (z.B. BCCS Jumping/Agility-Finale) nutzt die
            # normale Disziplin-Zeit aus dem Schema; ohne Disziplin (KO/American) den
            # 'final'-Satz. Disziplin mitgeben, damit die Software konsistent rechnet.
            _rtc = _get_run_time_config(event)
            final_secs = _rtc.get(b.discipline or "final", _rtc.get("final", 240))
            blk.update({
                "title":              b.title or "Finale",
                "discipline":         _export_discipline_label(b.discipline) if b.discipline else None,
                "final_participants": fp_total,
                "duration_minutes":   (fp_total * final_secs) // 60,
            })
        else:  # rank_announcement
            blk.update({
                "title":            b.title or "Rangverkündigung",
                "duration_minutes": b.duration_minutes or 5,
            })
        schedule_blocks_out.append(blk)

    # Ring-Startzeiten mitgeben, damit die AgilitySoftware den Zeitplan mit den
    # im Portal gesetzten Startzeiten rechnet (sonst Default 07:30). Keys auf die
    # Ring-Nummer normalisieren (Portal speichert "Ring 1" → "1"), passend zu den
    # Block-"ring"-Werten oben.
    ring_start_times_raw = parse_ring_start_times(event.ring_start_times)
    ring_start_times_out = {}
    for ring_label, start_val in (ring_start_times_raw or {}).items():
        num = None
        for part in str(ring_label).split():
            if part.isdigit():
                num = part
                break
        if num is None and str(ring_label).isdigit():
            num = str(ring_label)
        if num is not None and start_val:
            ring_start_times_out[num] = start_val

    # Grossring-Markierung mitgeben (nur Anzeige, keine Berechnung) — gleiche
    # Ring-Name->Nummer-Normalisierung wie bei den Startzeiten oben.
    from .schedule_utils import parse_grossring_rings
    grossring_out = []
    for ring_label in parse_grossring_rings(event.grossring_rings):
        num = None
        for part in str(ring_label).split():
            if part.isdigit():
                num = part
                break
        if num is None and str(ring_label).isdigit():
            num = str(ring_label)
        if num is not None:
            grossring_out.append(num)

    schedule_payload = {
        "blocks": schedule_blocks_out,
        "ring_start_times": ring_start_times_out,
        "grossring_rings": grossring_out,
    }

    # ── runs.json ─────────────────────────────────────────────────────────────
    # Alle Laufdefinitionen inkl. FINAL-Läufe (is_final). Quali-Läufe baut die
    # AgilitySoftware aus den Registrierungen; die Final-Läufe (ohne Anmeldungen,
    # Teilnehmer werden abgeleitet) werden NUR hierüber übertragen. Kategorie als
    # Vollname (Intermediate/Large), passend zu registrations.json + BCCS-Kern.
    runs_out = []
    for r in event.runs:
        runs_out.append({
            # Gemischter Lauf (category/class_level NULL) → leere Strings statt
            # "None"/JSON-null, passend zum registrations.json-/Software-Schema.
            "discipline":    _export_discipline_label(r.run_type),
            "category_code": EventRun.CATEGORY_LABELS.get(r.category, "") if r.category else "",
            "class_level":   str(r.class_level) if r.class_level else "",
            "is_final":      bool(r.is_final),
            # Zusatztext + fertiger Anzeigename (Open Best of Day / Januarloch):
            # die Software legt nicht-finale Open-Läufe daraus an und nutzt den
            # Namen im Zeitplan/Ablaufplan.
            "label_suffix":  r.label_suffix or "",
            "display_name":  r.schedule_display_name,
        })

    # ── title_defenders.json ─────────────────────────────────────────────────
    # Titelverteidiger-Register (EventFinalist source='title_defender'), z.B.
    # BCCS-SM/SKBS-SM/HCS/WiMeSma. Software übernimmt sie direkt in
    # event["bccs_sm_config"]["defending_champions"] (s. _apply_eventexport_
    # title_defenders in AgilitySoftware/web_app/blueprints/routes_events.py).
    title_defenders_out = [
        {
            "license":      tv.license,
            "dog_name":     tv.dog_name,
            "handler_name": tv.handler_name,
            "category":     tv.category,
            "division":     tv.division,
        }
        for tv in EventFinalist.query.filter_by(event_id=event_id, source="title_defender").all()
    ]

    # ── ZIP zusammenbauen ─────────────────────────────────────────────────────
    import os as _os
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        def _add(name, obj):
            zf.writestr(name, _json.dumps(obj, ensure_ascii=False, indent=2))

        _add("manifest.json",      manifest)
        _add("event.json",         event_payload)
        _add("entities.json",      entities)
        _add("registrations.json", {"registrations": registrations})
        _add("start_numbers.json", start_numbers_payload)
        _add("schedule.json",      schedule_payload)
        _add("runs.json",          {"runs": runs_out})
        if title_defenders_out:
            _add("title_defenders.json", {"title_defenders": title_defenders_out})

        # Logos als Binärdateien einpacken (falls vorhanden)
        from flask import current_app as _ca
        _logo_base = _os.path.join(_ca.instance_path, LOGO_UPLOAD_FOLDER, str(event_id))
        for _logo_attr, _zip_name in [
            ("event_logo_filename", "logos/event_logo"),
            ("club_logo_filename",  "logos/club_logo"),
        ]:
            _fname = getattr(event, _logo_attr, None)
            if _fname:
                _path = _os.path.join(_logo_base, _fname)
                if _os.path.exists(_path):
                    _ext = _os.path.splitext(_fname)[1]
                    with open(_path, "rb") as _fh:
                        zf.writestr(_zip_name + _ext, _fh.read())

    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in (event.name or "event"))
    filename   = f"eventexport_{event_id}_{safe_name}.zip"

    # Gate ist grün → dem AdminPortal melden, dass die Vorbereitung abgeschlossen
    # ist (nur reservationsgebundene Turniere). Nicht kritisch: der Export darf
    # daran NICHT scheitern.
    if event.reservation_id:
        try:
            from app.services.reservation_sync import push_portal_prepared
            ok, _msg = push_portal_prepared(event, True)
            if not ok:
                from flask import current_app
                current_app.logger.info("portal_prepared-Push übersprungen: %s", _msg)
        except Exception:
            from flask import current_app
            current_app.logger.warning("portal_prepared-Push fehlgeschlagen", exc_info=True)

    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@club_bp.get("/events/<int:event_id>/startlist")
def event_startlist(event_id):
    """Öffentliche Startliste — kein Login nötig, direkt verlinkbar."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)

    # Kategorie-Reihenfolge
    CAT_ORDER = {"Large": 0, "Intermediate": 1, "Medium": 2, "Small": 3}

    # Alle bestätigten Anmeldungen mit vergebener Startnummer
    regs = db.session.execute(
        db.select(Registration)
        .filter_by(event_id=event_id, status=RegistrationStatus.CONFIRMED)
        .filter(Registration.start_number.isnot(None))
        .order_by(Registration.category_code, Registration.class_level,
                  Registration.start_number)
    ).scalars().all()

    # Nach (Kategorie, Klasse) gruppieren — in definierter Reihenfolge.
    # Gemischter Lauf (ein Lauf pro Kategorie, z.B. Tunnellauf): pro Kategorie.
    from app.blueprints.public.routes_events import _event_merges_classes
    merge_classes = _event_merges_classes(event)
    from collections import defaultdict
    groups: dict = defaultdict(list)
    for reg in regs:
        cls = None if merge_classes else reg.class_level
        groups[(reg.category_code, cls)].append(reg)

    # Laufreihenfolge innerhalb der Gruppe: läufige Hündinnen starten am Schluss
    # (nur wenn im Turnier so eingestellt) — die Startnummer bleibt unverändert.
    start_last = event.bitches_in_season_start_last
    for regs_in_group in groups.values():
        regs_in_group.sort(key=lambda r: (
            1 if (start_last and r.is_in_season) else 0,
            r.start_number or 0,
        ))

    sorted_groups = sorted(
        groups.items(),
        key=lambda kv: (CAT_ORDER.get(kv[0][0], 9), kv[0][1] or 0)
    )

    has_numbers = event.start_numbers_generated_at is not None

    return render_template(
        "club/startlist.html",
        event=event,
        sorted_groups=sorted_groups,
        has_numbers=has_numbers,
    )


@club_bp.get("/events/<int:event_id>/startlists.zip")
def event_startlist_zip(event_id):
    """Alle Block-Startlisten als ZIP (ein PDF pro Kategorie/Klasse) – gleich wie
    die öffentliche Variante, aber ohne Publiziert-Guard (diese Seite ist auch
    für noch nicht publizierte Turniere erreichbar)."""
    from flask import Response
    from app.blueprints.public.routes_events import (
        _collect_startlist_rows, _group_startlist_rows, _event_logo_paths,
        _event_merges_classes,
    )
    from app.services.startlist_pdf import build_startlist_zip

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)

    rows, has_numbers = _collect_startlist_rows(event_id)
    groups = _group_startlist_rows(rows, merge_classes=_event_merges_classes(event))
    if not groups:
        abort(404)

    zip_bytes, filename = build_startlist_zip(
        event, groups, has_numbers, _event_logo_paths(event)
    )
    return Response(
        zip_bytes,
        mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@club_bp.post("/events/<int:event_id>/reset-startnumbers")
@login_required
def event_reset_startnumbers(event_id):
    """Alle Startnummern löschen (nur Superadmin)."""
    if not current_user.is_superadmin:
        abort(403)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    db.session.execute(
        db.update(Registration)
        .where(Registration.event_id == event_id)
        .values(start_number=None)
    )
    event.start_numbers_generated_at = None
    db.session.commit()
    flash(_("Startnummern wurden zurückgesetzt."), "warning")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/registrations/<int:reg_id>/startnumber")
@login_required
def registration_set_startnumber(reg_id):
    reg = db.session.get(Registration, reg_id)
    if not reg:
        abort(404)
    _assert_event_access(reg.event)
    new_nr = request.form.get("start_number", type=int)
    if new_nr and new_nr > 0:
        reg.start_number = new_nr
        db.session.commit()
    return redirect(url_for("club.event_detail", event_id=reg.event_id))


@club_bp.post("/requests/<int:req_id>/reject")
@login_required
def request_reject(req_id):
    if not current_user.is_superadmin:
        abort(403)
    req = db.session.get(PendingRequest, req_id)
    if not req or req.status != "pending":
        abort(404)
    req.status = "rejected"
    req.admin_note = request.form.get("admin_note", "").strip() or None
    req.resolved_at = datetime.utcnow()
    db.session.commit()
    flash(_("Anfrage abgelehnt."), "info")
    return redirect(url_for("club.pending_requests"))


# ---------------------------------------------------------------------------
# Zeitplan
# ---------------------------------------------------------------------------

def _effective_participant_count(block, counts):
    """Teilnehmerzahl für die Zeitplan-Berechnung: manueller Override am Block
    hat Vorrang vor der aus Registration gezählten Zahl (z.B. extern organisierte
    Events ohne Online-Anmeldung im Portal).

    Gemischte Blöcke (category_code und/oder class_level NULL, z.B. ein Open-Lauf
    über alle Klassen einer Kategorie) summieren über die offene(n) Achse(n):
    NULL = "alle" → zähle jede passende (category_code, class_level)-Gruppe."""
    if block.participant_count_override is not None:
        return block.participant_count_override
    cat, cls = block.category_code, block.class_level
    if cat is not None and cls is not None:
        return counts.get((cat, cls), 0)
    return sum(n for (c, l), n in counts.items()
               if (cat is None or c == cat) and (cls is None or l == cls))


def _participant_counts_for_event(event_id):
    """Gibt {(category_code, class_level): count} für PENDING/SUBMITTED/CONFIRMED-Anmeldungen zurück."""
    from sqlalchemy import func
    rows = db.session.execute(
        db.select(Registration.category_code, Registration.class_level, func.count())
        .filter(
            Registration.event_id == event_id,
            Registration.status.in_([
                RegistrationStatus.PENDING,
                RegistrationStatus.SUBMITTED,
                RegistrationStatus.CONFIRMED,
            ])
        )
        .group_by(Registration.category_code, Registration.class_level)
    ).all()
    return {(r[0], r[1]): r[2] for r in rows}


@club_bp.get("/events/<int:event_id>/schedule")
@login_required
def event_schedule(event_id):
    import json as _json
    from .schedule_utils import (compute_timeline, parse_ring_start_times,
                                  ring_names, auto_title, _split_into_groups,
                                  parse_grossring_rings, parse_final_participants,
                                  final_participant_total)

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    rings = ring_names(event.ring_count or 1)
    start_times = parse_ring_start_times(event.ring_start_times)
    for r in rings:
        start_times.setdefault(r, "08:00")
    grossring_rings = parse_grossring_rings(event.grossring_rings)
    final_participants = parse_final_participants(event.final_participants)
    final_total = final_participant_total(event.final_participants)

    # Alle ScheduleBlocks für dieses Event, sortiert
    all_blocks = db.session.execute(
        db.select(ScheduleBlock).filter_by(event_id=event_id)
        .order_by(ScheduleBlock.ring, ScheduleBlock.sort_index)
    ).scalars().all()

    # Teilnehmerzahlen pro Kategorie+Klasse
    # Richter werden pro EventRun zugewiesen (Event-Detail); der Zeitplan-Block
    # leitet den Richter über seine EventRun-Verknüpfung ab (block.judge).
    counts = _participant_counts_for_event(event_id)
    for block in all_blocks:
        if block.block_type == "final":
            block._participant_count = (
                block.participant_count_override
                if block.participant_count_override is not None else final_total
            )
        else:
            block._participant_count = _effective_participant_count(block, counts)
        block._is_group_leader = False
        block._effective_judge = block.judge
        if block.title:
            block._display_title = block.title
        elif block.block_type == "final":
            block._display_title = _("Finale")
        else:
            block._display_title = auto_title(block.discipline, block.category_code, block.class_level)

    # Blocks nach Ring gruppieren
    blocks_by_ring = {r: [] for r in rings}
    for block in all_blocks:
        if block.ring in blocks_by_ring:
            blocks_by_ring[block.ring].append(block)

    # Ersten Block jeder Lauf-Gruppe markieren — dort steuert der User, ob Umbau
    # und Briefing dieser Gruppe eingerechnet werden (gilt für die ganze Gruppe).
    for ring_blocks in blocks_by_ring.values():
        for gtype, content in _split_into_groups(sorted(ring_blocks, key=lambda b: b.sort_index)):
            if gtype == "run_group" and content:
                content[0]._is_group_leader = True

    # Event-Konfiguration laden
    run_time_cfg   = _get_run_time_config(event)
    startnr_schema = _get_startnumber_schema(event)

    # Timeline berechnen
    event_date = event.starts_at.strftime("%Y-%m-%d") if event.starts_at else datetime.utcnow().strftime("%Y-%m-%d")
    timeline = compute_timeline(blocks_by_ring, start_times, event_date,
                                run_time_config=run_time_cfg)

    # Noch nicht eingeplante EventRuns — sortiert nach L→I→M→S, dann Klasse
    # discipline-Vergleich case-insensitiv (EventRun.run_type ist lowercase,
    # ScheduleBlock.discipline kann je nach Anlage-Weg anders geschrieben sein)
    scheduled_keys = {
        ((b.discipline or "").lower(),
         b.category_code,            # None = gemischt über Kategorien
         b.class_level)              # None = gemischt über Klassen
        for b in all_blocks
    }

    def _run_sched_key(r):
        # Gleicher Schlüssel wie beim Block: Kategorie-Code ("Large") + Klasse,
        # NULL bleibt NULL (gemischt). So verschwindet ein gemischter Lauf aus
        # der Planungsliste, sobald sein Block angelegt ist.
        return ((r.run_type or "").lower(),
                _CATEGORY_CODE_MAP.get(r.category, r.category) if r.category else None,
                r.class_level)

    # Alle noch nicht eingeplanten Läufe — inkl. gemischter Open-/Spiel-Läufe
    # (Kategorie und/oder Klasse NULL). Gemischte Blöcke verknüpfen keinen
    # einzelnen EventRun (Richter am Block, s. link_block_to_run), lassen sich
    # aber ganz normal in den Zeitplan einfügen.
    unscheduled_runs = sorted(
        [r for r in event.runs if _run_sched_key(r) not in scheduled_keys],
        key=lambda r: (r.run_type, _CATEGORY_SORT.get(r.category, 9), r.class_level or 0)
    )

    # Richter des Turniers für den Dropdown
    event_judges = [ej.judge for ej in event.event_judges]

    return render_template(
        "club/schedule.html",
        event=event,
        rings=rings,
        start_times=start_times,
        blocks_by_ring=blocks_by_ring,
        timeline=timeline,
        unscheduled_runs=unscheduled_runs,
        event_judges=event_judges,
        run_time_cfg=run_time_cfg,
        startnr_schema=startnr_schema,
        grossring_rings=grossring_rings,
        final_participants=final_participants,
        final_total=final_total,
        final_categories=["Large", "Intermediate", "Medium", "Small"],
        sn_defaults=_START_NUMBER_SCHEMA_DEFAULT,
        rt_defaults=_RUN_TIME_CONFIG_DEFAULT,
    )


@club_bp.post("/events/<int:event_id>/schedule/rings")
@login_required
def schedule_save_rings(event_id):
    import json as _json
    from .schedule_utils import ring_names

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    ring_count = max(1, min(4, request.form.get("ring_count", 1, type=int)))
    event.ring_count = ring_count

    rings = ring_names(ring_count)
    times = {}
    grossring = []
    for r in rings:
        key = f"start_{r.replace(' ', '_')}"
        val = (request.form.get(key) or "08:00").strip()
        try:
            datetime.strptime(val, "%H:%M")
        except ValueError:
            val = "08:00"
        times[r] = val
        if request.form.get(f"grossring_{r.replace(' ', '_')}"):
            grossring.append(r)
    event.ring_start_times = _json.dumps(times)
    event.grossring_rings = _json.dumps(grossring) if grossring else None
    db.session.commit()
    flash(_("Ringkonfiguration gespeichert."), "success")
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/visibility")
@login_required
def schedule_set_visibility(event_id):
    """Schaltet den Zeitplan öffentlich (sichtbar auf der Event-Landingpage)
    oder wieder privat. Ohne diesen Schalter bleibt die öffentliche
    Zeitplan-Seite auf 403 und der Link auf der Übersicht ausgeblendet."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    event.schedule_public = bool(request.form.get("schedule_public"))
    db.session.commit()
    if event.schedule_public:
        flash(_("Zeitplan ist jetzt öffentlich sichtbar."), "success")
    else:
        flash(_("Zeitplan ist jetzt wieder privat."), "info")
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/settings")
@login_required
def schedule_save_settings(event_id):
    """Speichert Startnummern-Schema und Laufzeit-Konfiguration."""
    import json as _json

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    # ── Startnummern-Schema ────────────────────────────────────────────────
    schema = {}
    for cat in ("Large", "Intermediate", "Medium", "Small"):
        for kl in (1, 2, 3):
            key  = f"{cat}-{kl}"
            val  = request.form.get(f"sn_{cat}_{kl}", type=int)
            base = _START_NUMBER_SCHEMA_DEFAULT[key]
            schema[key] = val if val and val > 0 else base
    event.startnumber_schema = _json.dumps(schema)

    # ── Laufzeit pro Disziplin (inkl. Finale: Sek. pro Finalstarter) ────────
    run_cfg = {}
    for disc in ("agility", "jumping", "open", "tunnel", "final"):
        val = request.form.get(f"rt_{disc}", type=int)
        default = _RUN_TIME_CONFIG_DEFAULT[disc]
        run_cfg[disc] = val if val and val > 0 else default
    event.run_time_config = _json.dumps(run_cfg)

    # ── Finalteilnehmer pro Kategorie (für die Finalblock-Zeitberechnung) ───
    final_part = {}
    for cat in ("Large", "Intermediate", "Medium", "Small"):
        val = request.form.get(f"final_{cat}", type=int)
        if val and val > 0:
            final_part[cat] = val
    event.final_participants = _json.dumps(final_part) if final_part else None

    # ── Startnummern-Regelsatz: pro Kategorie klassenübergreifend? ──────────
    event.start_numbers_rule_set = (
        "per_category" if request.form.get("sn_per_category") else None
    )

    db.session.commit()
    flash(_("Einstellungen gespeichert."), "success")
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/add")
@login_required
def schedule_block_add(event_id):
    from .schedule_utils import auto_title

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    block_type = request.form.get("block_type", "run")
    ring       = request.form.get("ring", "Ring 1")
    judge_id   = request.form.get("judge_id", type=int) or None
    title      = (request.form.get("title") or "").strip() or None

    max_idx = db.session.execute(
        db.select(db.func.max(ScheduleBlock.sort_index))
        .filter_by(event_id=event_id, ring=ring)
    ).scalar() or 0

    if block_type == "rank_announcement":
        block = ScheduleBlock(
            event_id=event_id,
            ring=ring,
            block_type="rank_announcement",
            discipline=None,
            category_code=None,
            class_level=None,
            duration_minutes=None,
            title=title or "Rangverkündigung",
            sort_index=max_idx + 10,
        )
    elif block_type == "final":
        # Finalblock (American/KO): Dauer wird aus den Finalteilnehmern
        # (Einstellungen) × Sek./Finalstarter berechnet, nicht aus Anmeldungen.
        # Kein EventRun-Link (fasst mehrere Kategorien/Klassen zusammen) →
        # Richter wird direkt am Block gesetzt (ScheduleBlock.judge_id).
        block = ScheduleBlock(
            event_id=event_id,
            ring=ring,
            block_type="final",
            discipline=None,
            category_code=None,
            class_level=None,
            judge_id=request.form.get("judge_id", type=int) or None,
            title=title or "Finale",
            sort_index=max_idx + 10,
        )
    else:
        from app.services.schedule_service import link_block_to_run

        run_type    = request.form.get("run_type", "agility")
        # Leere Klasse (gemischter Lauf) → NULL statt Default 1.
        cl_raw      = (request.form.get("class_level") or "").strip()
        class_level = int(cl_raw) if cl_raw.isdigit() else None
        # Preset: alle vier Kategorien in einer Reihenfolge auf einen Klick anlegen.
        category_order = (request.form.get("category_order") or "").strip().upper()
        _ORDER_PRESETS = {"SMIL": ["S", "M", "I", "L"], "LIMS": ["L", "I", "M", "S"]}
        # Leere Kategorie (gemischt über Kategorien) → "" → category_code NULL.
        cats = _ORDER_PRESETS.get(category_order) or [request.form.get("category", "L")]

        created = skipped = 0
        idx = max_idx
        for cat in cats:
            category_code = _CATEGORY_CODE_MAP.get(cat, cat) if cat else None
            # Doppelt eintragen verhindern
            existing = db.session.execute(
                db.select(ScheduleBlock).filter_by(
                    event_id=event_id, discipline=run_type,
                    category_code=category_code, class_level=class_level
                )
            ).scalar_one_or_none()
            if existing:
                skipped += 1
                continue
            idx += 10
            block = ScheduleBlock(
                event_id=event_id,
                ring=ring,
                block_type="run",
                discipline=run_type,
                category_code=category_code,
                class_level=class_level,
                title=title,
                sort_index=idx,
            )
            db.session.add(block)
            # Block mit fachlichem Lauf verknüpfen; Richter (falls gewählt) am Lauf.
            # Gemischter Open-Block (category/class_level NULL) findet keinen EventRun
            # → Richter direkt am Block setzen (sonst ginge er verloren), analog zu
            # schedule_block_set_judge.
            run = link_block_to_run(block)
            if judge_id:
                if run is not None:
                    run.judge_id = judge_id
                else:
                    block.judge_id = judge_id
            created += 1

        db.session.commit()
        if created and skipped:
            flash(_("%(n)d Lauf-Block/-Blöcke hinzugefügt, %(s)d bereits vorhanden übersprungen.",
                    n=created, s=skipped), "info")
        elif created:
            flash(_("%(n)d Lauf-Block/-Blöcke hinzugefügt.", n=created), "success")
        else:
            flash(_("Kein neuer Lauf-Block – alle bereits im Zeitplan."), "warning")
        return redirect(url_for("club.event_schedule", event_id=event_id))

    db.session.add(block)
    db.session.commit()
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/blocks/<int:block_id>/delete")
@login_required
def schedule_block_delete(event_id, block_id):
    block = db.session.get(ScheduleBlock, block_id)
    if not block or block.event_id != event_id:
        abort(404)
    _assert_event_access(db.session.get(Event, event_id))
    db.session.delete(block)
    db.session.commit()
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/blocks/<int:block_id>/toggle")
@login_required
def schedule_block_toggle(event_id, block_id):
    """Umbau bzw. Briefing einer Lauf-Gruppe ein-/ausrechnen (auf dem Gruppen-Leader)."""
    block = db.session.get(ScheduleBlock, block_id)
    if not block or block.event_id != event_id:
        abort(404)
    _assert_event_access(db.session.get(Event, event_id))

    field = request.form.get("field")
    if field == "changeover":
        block.skip_changeover = not block.skip_changeover
    elif field == "briefing":
        block.skip_briefing = not block.skip_briefing
    elif field == "new_group":
        block.force_new_group = not block.force_new_group
    else:
        abort(400)
    db.session.commit()
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/blocks/<int:block_id>/judge")
@login_required
def schedule_block_set_judge(event_id, block_id):
    """Richter eines Lauf-Blocks setzen — synchron zum passenden EventRun."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    block = db.session.get(ScheduleBlock, block_id)
    if not block or block.event_id != event_id:
        abort(404)

    judge_id = request.form.get("judge_id", type=int)
    judge_id = judge_id if judge_id and judge_id != 0 else None

    if block.block_type == "run":
        # Richter wird kanonisch am verknüpften EventRun gesetzt. Fehlt die
        # Verknüpfung noch (Altbestand), wird der passende Lauf verknüpft/angelegt.
        from app.services.schedule_service import link_block_to_run
        run = block.event_run or link_block_to_run(block)
        if run is not None:
            run.judge_id = judge_id
        else:
            # Gemischter Block ohne Kategorie/Klasse (z.B. "Open Best of Day")
            # kann keinem EventRun entsprechen (category/class_level NOT NULL)
            # – Richter direkt am Block setzen, wie beim "final"-Block.
            block.judge_id = judge_id
    elif block.block_type == "final":
        # Kein EventRun-Link → Richter direkt am Block.
        block.judge_id = judge_id
    db.session.commit()
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/blocks/<int:block_id>/participants")
@login_required
def schedule_block_set_participants(event_id, block_id):
    """Manuelle Teilnehmerzahl für die Zeitplan-Berechnung setzen (Override).
    Leer = zurück auf automatische Zählung aus Registration."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    block = db.session.get(ScheduleBlock, block_id)
    if not block or block.event_id != event_id:
        abort(404)

    raw = (request.form.get("participant_count_override") or "").strip()
    block.participant_count_override = int(raw) if raw else None
    db.session.commit()
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/blocks/<int:block_id>/move")
@login_required
def schedule_block_move(event_id, block_id):
    block = db.session.get(ScheduleBlock, block_id)
    if not block or block.event_id != event_id:
        abort(404)
    _assert_event_access(db.session.get(Event, event_id))

    direction = request.form.get("direction", "down")
    ring_blocks = db.session.execute(
        db.select(ScheduleBlock)
        .filter_by(event_id=event_id, ring=block.ring)
        .order_by(ScheduleBlock.sort_index)
    ).scalars().all()

    idx = next((i for i, b in enumerate(ring_blocks) if b.id == block_id), None)
    if idx is None:
        return redirect(url_for("club.event_schedule", event_id=event_id))

    if direction == "up" and idx > 0:
        swap = ring_blocks[idx - 1]
        block.sort_index, swap.sort_index = swap.sort_index, block.sort_index
    elif direction == "down" and idx < len(ring_blocks) - 1:
        swap = ring_blocks[idx + 1]
        block.sort_index, swap.sort_index = swap.sort_index, block.sort_index

    db.session.commit()
    return redirect(url_for("club.event_schedule", event_id=event_id))


@club_bp.post("/events/<int:event_id>/schedule/order")
@login_required
def schedule_block_reorder(event_id):
    """AJAX: Speichert neue Reihenfolge nach Drag & Drop."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    data = request.get_json(silent=True) or {}
    for ring_data in data.get("order", []):
        ring_name = ring_data.get("ring", "Ring 1")
        for idx, bid in enumerate(ring_data.get("blocks", [])):
            blk = db.session.get(ScheduleBlock, int(bid))
            if blk and blk.event_id == event_id:
                blk.ring       = ring_name
                blk.sort_index = idx * 10
    db.session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Öffentliche Live-Seite (kein Login, auto-refresh)
# ---------------------------------------------------------------------------

@club_bp.get("/events/<int:event_id>/live")
def event_live(event_id):
    """Öffentliche Live-Seite: aktuelle Startliste + Ranglisten."""
    event = db.session.get(Event, event_id)
    if not event or event.status not in ("open", "closed", "cancelled"):
        abort(404)
    # Testevents nur für eingeloggte Superadmins sichtbar
    if event.is_test and not (current_user.is_authenticated and current_user.is_superadmin):
        abort(404)
    # American-Finale-Button nur zeigen, wenn die Software schon einen KO-Stand
    # (Finalisten/Bracket) gepusht hat.
    try:
        from app.blueprints.public.routes_events import _event_has_ko_live
        has_ko_final = _event_has_ko_live(event_id)
    except Exception:
        has_ko_final = False
    # Finalisten/Titelverteidiger-Button nur zeigen, wenn es bereits einen
    # EventFinalist-Eintrag gibt (Titelverteidiger ODER Quali-Finalisten) —
    # sonst 404 auf der Zielseite (spiegelt public_overview()).
    has_finalists = db.session.execute(
        db.select(EventFinalist.id).filter_by(event_id=event_id).limit(1)
    ).first() is not None
    return render_template("club/event_live.html", event=event,
                           has_ko_final=has_ko_final, has_finalists=has_finalists)


def _finalist_result_classes(rows, finalists):
    """Importierte `Result`-Zeilen auf `EventFinalist`-Teams gefiltert (Match über
    (handler_name, dog_name)), gruppiert nach (ring, discipline, category, class) —
    gemeinsame Basis für BCCS-SM/SKBS-SM-Ranglisten (live.json + results/print)."""
    from itertools import groupby
    if not finalists:
        return []
    finalist_pairs = {(f.handler_name or "", f.dog_name or "") for f in finalists}
    filtered = [r for r in rows if (r.handler_name or "", r.dog_name or "") in finalist_pairs]
    filtered.sort(key=_result_class_order_key)

    def _ck(r):
        return (r.ring or "", r.discipline or "", r.category_code or "", r.class_level or 0)

    out = []
    for key, grp in groupby(filtered, key=_ck):
        ring, disc, cat, cls = key
        out.append({
            "ring": ring, "discipline": disc,
            "category_code": cat, "class_level": cls,
            "results": [
                {
                    "rank":         r.rank,
                    "dog_name":     r.dog_name or "",
                    "handler_name": r.handler_name or "",
                    "start_no":     r.start_no,
                    "time_s":       r.time_s,
                    "faults":       r.faults,
                    "refusals":     r.refusals,
                    "status":       r.status or "",
                    "eliminated":   r.eliminated,
                }
                for r in sorted(grp, key=_result_sort_key)
            ],
        })
    return out


def _fmbb_runs_for_import(latest_import):
    """FMBB-WM-Quali-Tagesrangliste aus `fmbb.json` neben dem ZIP-Import (liegt dort,
    weil die Wertung nicht aus den rohen `Result`-Zeilen ableitbar ist — s.
    reference_portal_live_sm_fmbb_rankings). [] wenn kein Import/keine Datei."""
    import os as _os
    if not (latest_import and latest_import.zip_path):
        return []
    fmbb_path = _os.path.join(_os.path.dirname(latest_import.zip_path), "fmbb.json")
    if not _os.path.exists(fmbb_path):
        return []
    try:
        with open(fmbb_path, "r", encoding="utf-8") as fh:
            return (_json.load(fh) or {}).get("runs") or []
    except Exception:
        return []


@club_bp.get("/api/events/<int:event_id>/live.json")
def event_live_json(event_id):
    """JSON-API für die öffentliche Live-Seite (polling)."""
    from flask import jsonify
    import json as _j
    from itertools import groupby

    event = db.session.get(Event, event_id)
    if not event or event.status not in ("open", "closed", "cancelled"):
        abort(404)
    if event.is_test and not (current_user.is_authenticated and current_user.is_superadmin):
        abort(404)

    # Letzte LiveUpdates pro Ring (neuestes pro Ring)
    all_updates = (
        db.session.execute(
            db.select(LiveUpdate)
            .filter_by(event_id=event_id)
            .order_by(LiveUpdate.created_at.desc())
            .limit(100)
        ).scalars().all()
    )

    # Neuesten Update pro Ring extrahieren
    ring_state: dict = {}
    ring_last: dict = {}   # ring -> {"rows": [...], "seen": set()}
    for upd in all_updates:   # all_updates ist nach created_at.desc() sortiert
        try:
            p = _j.loads(upd.payload_json or "{}")
        except Exception:
            continue
        ring = p.get("ring") or "Ring 1"
        if ring not in ring_state:
            ring_state[ring] = {
                "ring":            ring,
                "run_name":        p.get("run_name") or "",
                "discipline":      p.get("discipline") or "",
                "category_code":   p.get("category_code") or "",
                "class_level":     p.get("class_level") or 0,
                "startlist":       p.get("startlist") or {},
                "updated_at":      upd.created_at.isoformat() + "Z",
                "last_results":    [],
                "top5":            [],
            }
        # Letzte 5 gespeicherte Resultate pro Ring (ohne DNS), neueste zuerst,
        # dedupliziert nach Lizenznummer (spätere Korrektur gewinnt).
        res = p.get("result")
        if res and (p.get("update_type") or "result") == "result":
            disq = (res.get("disqualifikation") or "").strip().upper()
            if disq != "DNS":
                bucket = ring_last.setdefault(ring, {"rows": [], "seen": set()})
                lic = res.get("license_no") or ""
                if lic not in bucket["seen"] and len(bucket["rows"]) < 5:
                    bucket["seen"].add(lic)
                    bucket["rows"].append(res)
    for _ring, _vals in ring_state.items():
        _vals["last_results"] = (ring_last.get(_ring) or {}).get("rows", [])

    # Aktuellste Ergebnisse aus Result-Import
    from zoneinfo import ZoneInfo
    from datetime import timezone
    latest_import = (
        db.session.execute(
            db.select(ResultImport)
            .filter_by(event_id=event_id)
            .order_by(ResultImport.created_at.desc())
        ).scalars().first()
    )
    result_classes = []
    if latest_import:
        rows = (
            db.session.execute(
                db.select(Result)
                .filter_by(result_import_id=latest_import.id)
            ).scalars().all()
        )
        rows.sort(key=_result_class_order_key)
        def _ck(r):
            return (r.ring or "", r.discipline or "", r.category_code or "", r.class_level or 0)
        for key, grp in groupby(rows, key=_ck):
            ring, disc, cat, cls = key
            result_classes.append({
                "ring": ring, "discipline": disc,
                "category_code": cat, "class_level": cls,
                "results": [
                    {
                        "rank":         r.rank,
                        "dog_name":     r.dog_name or "",
                        "handler_name": r.handler_name or "",
                        "start_no":     r.start_no,
                        "time_s":       r.time_s,
                        "faults":       r.faults,
                        "refusals":     r.refusals,
                        "status":       r.status or "",
                        "eliminated":   r.eliminated,
                    }
                    for r in sorted(grp, key=_result_sort_key)
                ],
            })
        # Timestamp in Zurich-Zeit
        zurich = ZoneInfo("Europe/Zurich")
        created_utc = latest_import.created_at.replace(tzinfo=timezone.utc)
        result_updated = created_utc.astimezone(zurich).strftime("%d.%m.%Y %H:%M")
    else:
        result_updated = None

    # ── BCCS-SM / SKBS-SM Ranglisten (gefiltert nach Finalisten) ────────────────
    bccs_result_classes = []
    if event.has_evaluation("bccs_sm") and latest_import:
        from app.models import EventFinalist
        finalists = db.session.execute(
            db.select(EventFinalist).filter_by(event_id=event_id)
        ).scalars().all()
        bccs_result_classes = _finalist_result_classes(rows, finalists)

    skbs_result_classes = []
    skbs_quali_classes = []
    if event.has_evaluation("skbs_sm") and latest_import:
        from app.models import EventFinalist
        skbs_finalists = db.session.execute(
            db.select(EventFinalist).filter_by(event_id=event_id)
        ).scalars().all()
        skbs_result_classes = _finalist_result_classes(rows, skbs_finalists)
        # SKBS-SM ist Kategorie-Large-only (skbs_sm_qualification.CATEGORY) — der Tag
        # läuft meist kombiniert mit dem normalen Turnier (Small/Medium/Intermediate).
        # Die Quali-Ranglisten ALLER Large-Starter (nicht nur Finalisten) stecken
        # schon unsortiert in result_classes drin; hier nur die Large-Klassen
        # herausfiltern, damit sie als eigener SKBS-Block erscheinen statt in den
        # anderen Kategorien untergehen (Wunsch Chris 05.12.2026).
        skbs_quali_classes = [c for c in result_classes if c["category_code"] == "Large"]

    # ── FMBB-WM-Quali Tagesrangliste (aus dem Import-Paket, fmbb.json) ──────────
    fmbb_runs = _fmbb_runs_for_import(latest_import) if event.allows_fmbb else []

    # ── Zeitplan ──────────────────────────────────────────────────────────────
    from .schedule_utils import (compute_detailed_segments, parse_ring_start_times,
                                  ring_names as _ring_names_live, auto_title as _auto_title_live)
    sched_blocks = (
        db.session.execute(
            db.select(ScheduleBlock).filter_by(event_id=event_id)
            .order_by(ScheduleBlock.ring, ScheduleBlock.sort_index)
        ).scalars().all()
    )
    sched_counts = _participant_counts_for_event(event_id)
    for _sb in sched_blocks:
        _sb._participant_count = _effective_participant_count(_sb, sched_counts)
        _sb._display_title     = _sb.title or _auto_title_live(
            _sb.discipline, _sb.category_code, _sb.class_level)

    _rings_live  = _ring_names_live(event.ring_count or 1)
    _start_times = parse_ring_start_times(event.ring_start_times or "")
    for _r in _rings_live:
        _start_times.setdefault(_r, "08:00")
    _sched_by_ring: dict = {_r: [] for _r in _rings_live}
    for _sb in sched_blocks:
        if _sb.ring in _sched_by_ring:
            _sched_by_ring[_sb.ring].append(_sb)

    _event_date = (
        event.starts_at.strftime("%Y-%m-%d") if event.starts_at
        else datetime.utcnow().strftime("%Y-%m-%d")
    )
    _timeline = compute_detailed_segments(
        _sched_by_ring, _start_times, _event_date, round_minutes=5,
        run_time_config=_get_run_time_config(event))

    # Serialisieren (Block-Objekte → plain dicts)
    schedule_json: dict = {}
    for _ring, _items in _timeline.items():
        schedule_json[_ring] = []
        for _it in _items:
            _blk = _it["block"]
            # Richter wie im export.zip: b.judge leitet den Richter ab (verknüpfter
            # EventRun ODER direkt am gemischten/Open-Block). Null-sicher, da
            # Nicht-Lauf-Segmente (Umbau/Briefing) keinen Block/Richter haben.
            _blk_judge = getattr(_blk, "judge", None)
            schedule_json[_ring].append({
                "segment":      _it["segment"],
                "label":        _it["label"],
                "start_time":   _it["start_time"],
                "end_time":     _it["end_time"],
                "participants": _it["participants"],
                "discipline":   getattr(_blk, "discipline", None),
                "category_code":getattr(_blk, "category_code", None),
                "class_level":  getattr(_blk, "class_level", None),
                "block_type":   getattr(_blk, "block_type", "run"),
                "judge_ais_id": _blk_judge.ais_judge_id if _blk_judge else None,
                "judge_name":   _blk_judge.full_name if _blk_judge else None,
            })

    # ── Hochgeladene PDFs ─────────────────────────────────────────────────────
    from flask import url_for as _url_for
    pdfs_db = (
        db.session.execute(
            db.select(ResultPDF)
            .filter_by(event_id=event_id)
            .order_by(ResultPDF.ring, ResultPDF.discipline,
                      ResultPDF.category_code, ResultPDF.class_level)
        ).scalars().all()
    )
    pdfs_json = [
        {
            "id":            p.id,
            "run_name":      p.run_name or "",
            "ring":          p.ring or "",
            "discipline":    p.discipline or "",
            "category_code": p.category_code or "",
            "class_level":   p.class_level or 0,
            "is_final":      p.is_final,
            "url":           _url_for("club.event_results_pdf",
                                      event_id=event_id, pdf_id=p.id),
        }
        for p in pdfs_db
    ]

    # Top 5 pro Ring aus der aktuellsten Rangliste (passende Klasse zum Ring-Lauf)
    def _norm_key(v):
        return str(v if v is not None else "").strip().lower()
    _top5_lookup = {}
    for _rc in result_classes:
        _k = (_norm_key(_rc["ring"]), _norm_key(_rc["discipline"]),
              _norm_key(_rc["category_code"]), _norm_key(_rc["class_level"]))
        _top5_lookup[_k] = [r for r in _rc["results"] if r.get("rank")][:5]
    for _vals in ring_state.values():
        _k = (_norm_key(_vals["ring"]), _norm_key(_vals["discipline"]),
              _norm_key(_vals["category_code"]), _norm_key(_vals["class_level"]))
        _vals["top5"] = _top5_lookup.get(_k, [])

    # ── AgilityEvents-Integration (agilityevents.ch spiegelt uns read-only) ──────
    # registration_url: exakt die URL, die auch der öffentliche „Zur Anmeldung"-
    # Button rendert (public/overview.html) — heute nur der externe Veranstalter-
    # Link. None, wenn kein externer Anmeldelink gesetzt ist.
    if event.registration_external and event.registration_url:
        registration_url = event.registration_url
        registration_label = _("Zur Anmeldung")
    else:
        registration_url = None
        registration_label = None

    # startlist_classes: alle Klassen mit (nicht stornierten) Anmeldungen, auch VOR
    # der Auslosung (wo noch kein schedule existiert, aus dem AgilityEvents sonst
    # die Startlisten-Links ableitet). has_startnumbers spiegelt die 3-stufige
    # Logik aus public._collect_startlist_rows (StartNumber-Rücksync ODER bereits
    # an Anmeldungen vergebene Portal-Nummern) → Beschriftung Meldeliste vs.
    # Startliste.
    _has_startnumbers = (
        db.session.execute(
            db.select(StartNumber.id).filter_by(event_id=event_id).limit(1)
        ).first() is not None
        or db.session.execute(
            db.select(Registration.id).filter(
                Registration.event_id == event_id,
                Registration.status == RegistrationStatus.CONFIRMED,
                Registration.start_number.isnot(None),
            ).limit(1)
        ).first() is not None
    )
    _reg_class_rows = db.session.execute(
        db.select(Registration.category_code, Registration.class_level)
        .filter(Registration.event_id == event_id,
                Registration.status != RegistrationStatus.CANCELLED)
        .distinct()
    ).all()
    _CAT_ORDER = {"Small": 0, "Medium": 1, "Intermediate": 2, "Large": 3}
    startlist_classes = [
        {"category_code": _cat, "class_level": _cls,
         "has_startnumbers": _has_startnumbers}
        for (_cat, _cls) in sorted(
            {(c, l) for c, l in _reg_class_rows if c},
            key=lambda ck: (_CAT_ORDER.get(ck[0], 99), ck[1] or 0),
        )
    ]

    return jsonify({
        "event_name":     event.name,
        "rings":          list(ring_state.values()),
        "result_classes": result_classes,
        "bccs_result_classes": bccs_result_classes if event.has_evaluation("bccs_sm") else [],
        "skbs_result_classes": skbs_result_classes if event.has_evaluation("skbs_sm") else [],
        "skbs_quali_classes": skbs_quali_classes,
        "fmbb_runs": fmbb_runs,
        "result_updated": result_updated,
        "final":          latest_import.final if latest_import else False,
        "schedule":       schedule_json,
        "pdfs":           pdfs_json,
        "registration_url":   registration_url,
        "registration_label": registration_label,
        "startlist_classes":  startlist_classes,
    })


# ---------------------------------------------------------------------------
# Offizielle Rangliste — druckbare Seite (kein Login nötig)
# ---------------------------------------------------------------------------

@club_bp.get("/events/<int:event_id>/results/print")
def event_results_print(event_id):
    """Druckfertige Rangliste (alle Klassen des aktuellsten Imports)."""
    from zoneinfo import ZoneInfo
    from datetime import timezone as _tz
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    if event.is_test and not (current_user.is_authenticated and current_user.is_superadmin):
        abort(404)

    latest_import = (
        db.session.execute(
            db.select(ResultImport)
            .filter_by(event_id=event_id)
            .order_by(ResultImport.created_at.desc())
        ).scalars().first()
    )
    if not latest_import:
        abort(404)

    from itertools import groupby
    rows = (
        db.session.execute(
            db.select(Result)
            .filter_by(result_import_id=latest_import.id)
        ).scalars().all()
    )
    rows.sort(key=_result_class_order_key)

    def _ck(r):
        return (r.ring or "", r.discipline or "", r.category_code or "", r.class_level or 0)

    result_classes = []
    for key, grp in groupby(rows, key=_ck):
        ring, disc, cat, cls = key
        result_classes.append({
            "ring": ring, "discipline": disc,
            "category_code": cat, "class_level": cls,
            "results": sorted(grp, key=_result_sort_key),
        })

    zurich = ZoneInfo("Europe/Zurich")
    created_utc = latest_import.created_at.replace(tzinfo=_tz.utc)
    result_updated = created_utc.astimezone(zurich).strftime("%d.%m.%Y %H:%M")

    event_logo_url = url_for("club.event_logo_serve", event_id=event_id, logo_type="event_logo") if event.event_logo_filename else None
    club_logo_url  = url_for("club.event_logo_serve", event_id=event_id, logo_type="club_logo")  if event.club_logo_filename  else None

    # SKBS-SM-/FMBB-WM-Quali-Sonderranglisten auch auf der dauerhaften, login-freien
    # Ranglisten-Seite zeigen — bisher nur auf der transienten Live-Seite
    # (event_live_json), Wunsch Chris 05.12.2026.
    skbs_result_classes = []
    skbs_quali_classes = []
    if event.has_evaluation("skbs_sm"):
        from app.models import EventFinalist
        skbs_finalists = db.session.execute(
            db.select(EventFinalist).filter_by(event_id=event_id)
        ).scalars().all()
        skbs_result_classes = _finalist_result_classes(rows, skbs_finalists)
        # Quali-Ranglisten ALLER Large-Starter (nicht nur Finalisten) — s. Kommentar
        # in event_live_json, derselbe Grund (SKBS-SM ist Large-only, Tag läuft
        # kombiniert mit anderen Kategorien).
        skbs_quali_classes = [c for c in result_classes if c["category_code"] == "Large"]
    fmbb_runs = _fmbb_runs_for_import(latest_import) if event.allows_fmbb else []

    return render_template(
        "club/event_results_print.html",
        event=event,
        result_classes=result_classes,
        skbs_result_classes=skbs_result_classes,
        skbs_quali_classes=skbs_quali_classes,
        fmbb_runs=fmbb_runs,
        latest_import=latest_import,
        result_updated=result_updated,
        event_logo_url=event_logo_url,
        club_logo_url=club_logo_url,
    )


# ---------------------------------------------------------------------------
# Teilbare Links — Übersicht aller öffentlichen Links zum Turnier
# ---------------------------------------------------------------------------

@club_bp.get("/events/<int:event_id>/links")
@login_required
def event_links(event_id):
    """Sammelt alle öffentlich teilbaren Links zu diesem Turnier als absolute
    URLs (zum Kopieren/Weitergeben durch den Veranstalter). Es werden nur die
    Links aufgeführt, die aktuell auch wirklich eine Seite anzeigen."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    has_results = db.session.execute(
        db.select(ResultImport.id).filter_by(event_id=event_id).limit(1)
    ).first() is not None
    has_finalists = db.session.execute(
        db.select(EventFinalist.id).filter_by(event_id=event_id).limit(1)
    ).first() is not None
    start_numbers_assigned = db.session.execute(
        db.select(StartNumber.id).filter_by(event_id=event_id).limit(1)
    ).first() is not None

    links = []
    # Haupt-Landingpage (Ziel des Website-Syncs) + Unterseiten
    links.append({
        "label": _("Event-Übersicht"),
        "desc": _("Öffentliche Landingpage mit allen Infos und Unterseiten"),
        "url": url_for("public_events.public_overview", event_id=event.id, _external=True),
        "available": event.is_published,
    })
    from app.blueprints.public.routes_events import (
        _collect_startlist_rows, _group_startlist_rows, _event_merges_classes,
    )
    startlist_rows, _has_numbers = _collect_startlist_rows(event_id)
    startlist_groups = _group_startlist_rows(
        startlist_rows, merge_classes=_event_merges_classes(event))

    links.append({
        "label": _("Startliste") if start_numbers_assigned else _("Meldeliste"),
        "desc": _("Teilnehmer mit Startnummern") if start_numbers_assigned else _("Angemeldete Teilnehmer"),
        "url": url_for("public_events.public_startlist", event_id=event.id, _external=True),
        "available": event.is_published,
        "children": [
            {
                "label": f"{g['category_code']}" + (f" – {_('Klasse')} {g['class_level']}" if g["class_level"] else ""),
                "url": url_for(
                    "public_events.public_startlist", event_id=event.id,
                    cat=g["category_code"], cls=g["class_level"], _external=True,
                ),
            }
            for g in startlist_groups
        ],
    })
    # BCCS-SM: Separate Startliste nur mit BCCS-Teilnehmern
    if event.has_evaluation("bccs_sm"):
        bccs_startlist_rows, _has_numbers = _collect_startlist_rows(event_id, only_bccs_sm=True)
        bccs_groups = _group_startlist_rows(
            bccs_startlist_rows, merge_classes=_event_merges_classes(event))
        if bccs_groups:
            links.append({
                "label": _("BCCS-Startliste"),
                "desc": _("Nur BCCS-SM-Anmeldungen"),
                "url": url_for("public_events.public_startlist", event_id=event.id, bccs=1, _external=True),
                "available": event.is_published,
                "children": [
                    {
                        "label": f"{g['category_code']}" + (f" – {_('Klasse')} {g['class_level']}" if g["class_level"] else ""),
                        "url": url_for(
                            "public_events.public_startlist", event_id=event.id,
                            cat=g["category_code"], cls=g["class_level"], bccs=1, _external=True,
                        ),
                    }
                    for g in bccs_groups
                ],
            })
    # SM-/FMBB-Meldelisten (nur verlinken, wenn es tatsächlich Teilnehmer gibt)
    from app.blueprints.public.routes_events import (
        _collect_meldeliste_rows, _MELDELISTE_KINDS,
    )
    _meldeliste_kinds_for_event = []
    if event.has_evaluation("skbs_sm"):
        _meldeliste_kinds_for_event.append("sm")
    if event.allows_fmbb:
        _meldeliste_kinds_for_event.append("fmbb")
    if event.has_evaluation("bccs_sm"):
        _meldeliste_kinds_for_event.append("bccs")
    for _kind in _meldeliste_kinds_for_event:
        _flag_attr, _title = _MELDELISTE_KINDS[_kind]
        if _collect_meldeliste_rows(event_id, _flag_attr):
            links.append({
                "label": _title,
                "desc": _("Nur für diese Quali gemeldete Teilnehmer"),
                "url": url_for("public_events.public_meldeliste", event_id=event.id,
                               kind=_kind, _external=True),
                "available": event.is_published,
            })
    if event.schedule_public:
        links.append({
            "label": _("Zeitplan"),
            "desc": _("Ringe, Läufe und Startzeiten"),
            "url": url_for("public_events.public_schedule", event_id=event.id, _external=True),
            "available": event.is_published,
        })
    if event.status in ("open", "closed", "cancelled"):
        links.append({
            "label": _("Live-Seite"),
            "desc": _("Aktuelle Startliste und Ranglisten (Event-Tag)"),
            "url": url_for("club.event_live", event_id=event.id, _external=True),
            "available": True,
        })
    if has_results:
        links.append({
            "label": _("Rangliste"),
            "desc": _("Offizielle Ergebnisse"),
            "url": url_for("club.event_results_print", event_id=event.id, _external=True),
            "available": True,
        })
    if has_finalists:
        links.append({
            "label": _("Finalisten"),
            "desc": _("Qualifizierte Teams"),
            "url": url_for("public_events.public_finalists", event_id=event.id, _external=True),
            "available": event.is_published,
        })
    if event.registration_external and event.registration_url:
        links.append({
            "label": _("Anmeldung (extern)"),
            "desc": _("Externes Anmeldeportal des Veranstalters"),
            "url": event.registration_url,
            "available": True,
        })

    return render_template("club/event_links.html", event=event, links=links)


# ---------------------------------------------------------------------------
# Ranglisten-PDF ausliefern (von AgilitySoftware hochgeladen)
# ---------------------------------------------------------------------------

def _result_pdf_filename(pdf):
    parts = filter(None, [
        pdf.run_name or pdf.ring,
        pdf.category_code,
        f"Kl{pdf.class_level}" if pdf.class_level else None,
    ])
    return ("Rangliste_" + "_".join(parts) + ".pdf").replace(" ", "_").replace("/", "-")


@club_bp.get("/events/<int:event_id>/results/pdf/<int:pdf_id>")
def event_results_pdf(event_id, pdf_id):
    """Liefert ein gespeichertes Ranglisten-PDF aus."""
    pdf = db.session.execute(
        db.select(ResultPDF).filter_by(id=pdf_id, event_id=event_id)
    ).scalar_one_or_none()
    if not pdf:
        abort(404)

    if pdf.event and pdf.event.is_test:
        if not (current_user.is_authenticated and current_user.is_superadmin):
            abort(404)

    return Response(
        pdf.pdf_data,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{_result_pdf_filename(pdf)}"'},
    )


@club_bp.get("/events/<int:event_id>/results/pdfs.zip")
@login_required
def event_results_pdfs_zip(event_id):
    """Export aller Ranglisten-PDFs eines Turniers als ZIP. Nur für den
    veranstaltenden Club (gleicher organiser_club_id) oder Superadmin."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    pdfs = db.session.execute(
        db.select(ResultPDF)
        .filter_by(event_id=event_id)
        .order_by(ResultPDF.ring, ResultPDF.discipline,
                  ResultPDF.category_code, ResultPDF.class_level)
    ).scalars().all()
    if not pdfs:
        abort(404)

    buf = io.BytesIO()
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for pdf in pdfs:
            name = _result_pdf_filename(pdf)
            if name in used_names:
                stem, _dot, ext = name.rpartition(".")
                name = f"{stem}_{pdf.id}.{ext}"
            used_names.add(name)
            zf.writestr(name, pdf.pdf_data)
    buf.seek(0)

    safe_event_name = (event.name or "Event").replace(" ", "_").replace("/", "-")
    filename = f"Ranglisten_{safe_event_name}.zip"

    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Event-Logo hochladen und ausliefern
# ---------------------------------------------------------------------------

def _logo_dir(event_id: int):
    from flask import current_app
    import os
    folder = os.path.join(current_app.instance_path, LOGO_UPLOAD_FOLDER, str(event_id))
    os.makedirs(folder, exist_ok=True)
    return folder


@club_bp.post("/events/<int:event_id>/logo/upload")
@club_admin_required
def event_logo_upload(event_id):
    """Lädt Event-Logo oder Vereins-Logo hoch und speichert den Dateinamen am Event."""
    import os
    from werkzeug.utils import secure_filename

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    logo_type = request.form.get("logo_type")  # "event_logo" or "club_logo"
    if logo_type not in ("event_logo", "club_logo"):
        flash(_("Ungültiger Logo-Typ."), "danger")
        return redirect(url_for("club.event_detail", event_id=event_id))

    file = request.files.get("logo_file")
    if not file or not file.filename:
        flash(_("Keine Datei ausgewählt."), "danger")
        return redirect(url_for("club.event_detail", event_id=event_id))

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ALLOWED_LOGO_EXTS:
        flash(_("Ungültiges Dateiformat. Erlaubt: %(formats)s", formats=', '.join(ALLOWED_LOGO_EXTS)), "danger")
        return redirect(url_for("club.event_detail", event_id=event_id))

    filename = secure_filename(f"{logo_type}{ext}")
    save_path = os.path.join(_logo_dir(event_id), filename)
    file.save(save_path)

    if logo_type == "event_logo":
        event.event_logo_filename = filename
    else:
        event.club_logo_filename = filename
    db.session.commit()

    flash(_("Logo gespeichert."), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.post("/events/<int:event_id>/logo/delete")
@club_admin_required
def event_logo_delete(event_id):
    """Löscht ein Logo (Event-Logo oder Vereins-Logo)."""
    import os

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    logo_type = request.form.get("logo_type")
    if logo_type == "event_logo" and event.event_logo_filename:
        path = os.path.join(_logo_dir(event_id), event.event_logo_filename)
        if os.path.exists(path):
            os.remove(path)
        event.event_logo_filename = None
        db.session.commit()
        flash(_("Event-Logo gelöscht."), "success")
    elif logo_type == "club_logo" and event.club_logo_filename:
        path = os.path.join(_logo_dir(event_id), event.club_logo_filename)
        if os.path.exists(path):
            os.remove(path)
        event.club_logo_filename = None
        db.session.commit()
        flash(_("Vereins-Logo gelöscht."), "success")
    else:
        flash(_("Kein Logo zum Löschen gefunden."), "warning")

    return redirect(url_for("club.event_detail", event_id=event_id))


@club_bp.get("/events/<int:event_id>/logo/<logo_type>")
def event_logo_serve(event_id, logo_type):
    """Liefert das gespeicherte Logo als Bild aus (öffentlich zugänglich)."""
    import os
    from flask import send_file

    if logo_type not in ("event_logo", "club_logo"):
        abort(404)

    event = db.session.get(Event, event_id)
    if not event:
        abort(404)

    filename = event.event_logo_filename if logo_type == "event_logo" else event.club_logo_filename
    if not filename:
        abort(404)

    path = os.path.join(_logo_dir(event_id), filename)
    if not os.path.exists(path):
        abort(404)

    return send_file(path)


# ── Zahlungsinfos speichern ──────────────────────────────────────────────────

@club_bp.post("/events/<int:event_id>/payment-info")
@login_required
def event_payment_info_save(event_id):
    """Speichert die Zahlungsinfos (IBAN, Empfänger, Verwendungszweck) am Event."""
    from flask import current_app
    if not current_app.config.get("ORGANIZER_PAYMENT_INFO_ENABLED"):
        abort(404)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    event.payment_info = request.form.get("payment_info", "").strip() or None
    db.session.commit()
    flash(_("Zahlungsinfos gespeichert."), "success")
    return redirect(url_for("club.event_detail", event_id=event_id))


# ── Sammelmail ───────────────────────────────────────────────────────────────

# Laufende Jobs: job_id → BulkEmailJob (in-process, reicht für einen Worker)
_bulk_jobs: dict = {}


@club_bp.post("/events/<int:event_id>/email/send")
@login_required
def event_bulk_email_send(event_id):
    """Startet den Sammelmail-Versand im Hintergrund."""
    import uuid
    from flask import current_app
    if not current_app.config.get("ORGANIZER_BULK_EMAIL_ENABLED"):
        abort(404)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    subject   = request.form.get("subject", "").strip()
    body_text = request.form.get("body", "").strip()
    status_filter = request.form.get("status_filter", "all")  # all | pending | confirmed

    if not subject or not body_text:
        flash(_("Betreff und Text dürfen nicht leer sein."), "warning")
        return redirect(url_for("club.event_detail", event_id=event_id))

    # Empfänger filtern
    query = db.select(Registration).filter_by(event_id=event_id)
    if status_filter == "pending":
        query = query.filter(Registration.status == RegistrationStatus.PENDING)
    elif status_filter == "confirmed":
        query = query.filter(Registration.status == RegistrationStatus.CONFIRMED)
    else:
        # Alle ausser Storniert
        query = query.filter(Registration.status != RegistrationStatus.CANCELLED)

    registrations = db.session.execute(query).scalars().all()

    if not registrations:
        flash(_("Keine Empfänger gefunden."), "warning")
        return redirect(url_for("club.event_detail", event_id=event_id))

    from app.services.email_service import send_bulk_email
    from flask import current_app as _app
    job_id = uuid.uuid4().hex
    job = send_bulk_email(event, subject, body_text, registrations, _app._get_current_object())
    _bulk_jobs[job_id] = job

    flash(
        _("Versand gestartet: %(n)d Empfänger · Job-ID: %(id)s", n=job.total, id=job_id[:8]),
        "info",
    )
    return redirect(url_for("club.event_bulk_email_status", event_id=event_id, job_id=job_id))


@club_bp.get("/events/<int:event_id>/email/status/<job_id>")
@login_required
def event_bulk_email_status(event_id, job_id):
    """Zeigt den Fortschritt eines laufenden Sammelmail-Versands."""
    from flask import current_app
    if not current_app.config.get("ORGANIZER_BULK_EMAIL_ENABLED"):
        abort(404)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    job = _bulk_jobs.get(job_id)
    if not job:
        flash(_("Job nicht gefunden (Server wurde möglicherweise neugestartet)."), "warning")
        return redirect(url_for("club.event_detail", event_id=event_id))
    return render_template(
        "club/email_status.html",
        event=event,
        job=job.status,
        job_id=job_id,
    )


@club_bp.get("/events/<int:event_id>/email/status/<job_id>/json")
@login_required
def event_bulk_email_status_json(event_id, job_id):
    """JSON-Polling für den Fortschritt."""
    from flask import jsonify, current_app
    if not current_app.config.get("ORGANIZER_BULK_EMAIL_ENABLED"):
        abort(404)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    job = _bulk_jobs.get(job_id)
    if not job:
        return jsonify({"error": "not found"}), 404
    return jsonify(job.status)


# ---------------------------------------------------------------------------
# Event-Benachrichtigungen: Startnummern / Zeitplan (Vorschau → Freigabe → Versand)
# Empfänger = NUR bestätigte Anmeldungen DIESES Events. Auto-Links. Zeitplan-Mail
# enthält pro Empfänger die erste Briefing-Zeit seiner Klasse.
# ---------------------------------------------------------------------------

_NOTIFY_KINDS = {
    "startnumbers": {"label": "Startnummern", "public_flag": "startlist_public",
                     "public_label": "Startliste"},
    "schedule":     {"label": "Zeitplan", "public_flag": "schedule_public",
                     "public_label": "Zeitplan"},
}


def _notify_prepare(event_id, kind):
    """Gemeinsame Guards + Kontext für Preview/Send. Gibt (event, meta) zurück."""
    if not current_app.config.get("ORGANIZER_BULK_EMAIL_ENABLED"):
        abort(404)
    if kind not in _NOTIFY_KINDS:
        abort(404)
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)
    return event, _NOTIFY_KINDS[kind]


@club_bp.get("/events/<int:event_id>/notify/<kind>")
@login_required
def event_notify_preview(event_id, kind):
    """Vorschau der Benachrichtigung + Empfängerzahl, mit Freigabe-Button."""
    event, meta = _notify_prepare(event_id, kind)
    from app.services.event_schedule_info import (
        confirmed_recipients, public_startlist_url, public_schedule_url,
        first_briefing_times_by_class)

    recipients = confirmed_recipients(event)
    public_ok = bool(getattr(event, meta["public_flag"], False))
    numbers_ready = event.start_numbers_generated_at is not None

    if kind == "startnumbers":
        link = public_startlist_url(event)
        preview_html = render_template("email/startnumbers_notification.html",
                                       event=event, startlist_url=link)
    else:
        link = public_schedule_url(event)
        briefings = first_briefing_times_by_class(event)
        sample = sorted(briefings.values())[0] if briefings else None
        preview_html = render_template("email/schedule_notification.html",
                                       event=event, schedule_url=link,
                                       first_briefing=sample)

    return render_template(
        "club/notify_preview.html",
        event=event, kind=kind, meta=meta,
        recipient_count=len(recipients),
        link=link, public_ok=public_ok, numbers_ready=numbers_ready,
        preview_html=preview_html,
    )


@club_bp.post("/events/<int:event_id>/notify/<kind>")
@login_required
def event_notify_send(event_id, kind):
    """Freigabe → startet den Benachrichtigungs-Versand im Hintergrund."""
    import uuid
    event, meta = _notify_prepare(event_id, kind)
    from app.services.event_schedule_info import confirmed_recipients
    from app.services import email_service

    # Der gemailte Link muss funktionieren → Ziel-Seite muss öffentlich sein.
    if not getattr(event, meta["public_flag"], False):
        flash(_("Bitte zuerst die %(what)s öffentlich schalten — sonst führt der "
                "Mail-Link ins Leere.", what=meta["public_label"]), "warning")
        return redirect(url_for("club.event_notify_preview", event_id=event_id, kind=kind))

    if kind in ("startnumbers", "schedule") and event.start_numbers_generated_at is None:
        flash(_("Startnummern sind noch nicht vergeben."), "warning")
        return redirect(url_for("club.event_notify_preview", event_id=event_id, kind=kind))

    recipients = confirmed_recipients(event)
    if not recipients:
        flash(_("Keine bestätigten Teilnehmer — keine Empfänger."), "warning")
        return redirect(url_for("club.event_notify_preview", event_id=event_id, kind=kind))

    app_obj = current_app._get_current_object()
    if kind == "startnumbers":
        job = email_service.send_startnumbers_notification(event, app_obj)
    else:
        job = email_service.send_schedule_notification(event, app_obj)

    job_id = uuid.uuid4().hex
    _bulk_jobs[job_id] = job
    flash(_("Versand gestartet: %(n)d Empfänger · Job-ID: %(id)s",
            n=job.total, id=job_id[:8]), "info")
    return redirect(url_for("club.event_bulk_email_status", event_id=event_id, job_id=job_id))

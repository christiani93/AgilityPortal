"""
Lizenzcheck — TKAMO-Workflow.

Ablauf:
  1. GET  /events/<id>/lizenzcheck/csv        → CSV aus Anmeldungen (→ an TKAMO)
  2. POST /events/<id>/lizenzcheck            → TKAMO-Antworttext einfügen & verarbeiten
  3. GET  /lizenzcheck/confirm/<token>        → Teilnehmer bestätigt Klasse per Link (öffentlich)

Automatische Aktionen beim Einfügen des TKAMO-Texts:
  - Hundename abweichend  → direkt in DB übernehmen
  - Falsche Klasse        → Mail mit zwei Bestätigungs-Links an Teilnehmer
  - Inaktive Lizenz       → wird im Bericht rot markiert (kein Start erlaubt)
"""

import csv
import io
import re
import time
from datetime import datetime

from flask import abort, current_app, render_template, request, Response, url_for
from flask_babel import _
from flask_login import login_required, current_user
from itsdangerous import URLSafeSerializer, BadSignature

from app.extensions import db
from app.ioc_codes import IOC_COUNTRIES
from app.models import Club, Dog, Event, LicenseKind, Person, Registration, RegistrationStatus, User, split_events_upcoming_past
from .routes import club_bp, _assert_event_access

# ── Hilfsfunktionen ──────────────────────────────────────────────────────────

_CAT_LABEL = {"L": "Large", "I": "Intermediate", "M": "Medium", "S": "Small"}
_CAT_FROM_CODE = {"L": "L", "I": "I", "M": "M", "S": "S"}


def _get_serializer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="lizenzcheck-confirm")


def _make_confirm_token(event_id: int | list[int], dog_id: int, cat: str, cls: int) -> str:
    """
    Erzeugt einen Bestätigungs-Token.
    event_id kann ein einzelnes Event (int) oder eine Liste von Events (list[int]) sein.
    Backward-compatible: single event_id wird als 'event_id' gespeichert.
    """
    if isinstance(event_id, list):
        data = {"event_ids": event_id, "dog_id": dog_id, "cat": cat, "cls": cls}
    else:
        data = {"event_id": event_id, "dog_id": dog_id, "cat": cat, "cls": cls}
    return _get_serializer().dumps(data)


def _decode_confirm_token(token: str) -> dict | None:
    try:
        return _get_serializer().loads(token)
    except BadSignature:
        return None


def _make_club_mismatch_token(event_ids: list[int], handler_id: int, action: str) -> str:
	"""Token für Club-Mismatch-Bestätigung.
	action: 'tkamo_updated' oder 'portal_adjust'"""
	data = {"event_ids": event_ids, "handler_id": handler_id, "action": action}
	return _get_serializer().dumps(data)


def _decode_club_mismatch_token(token: str) -> dict | None:
	try:
		return _get_serializer().loads(token)
	except BadSignature:
		return None


_LIZENZCHECK_STATUSES = (
    RegistrationStatus.PENDING,
    RegistrationStatus.CONFIRMED,
    RegistrationStatus.SUBMITTED,
)


def _lizenzcheck_rows(event_ids: list[int]) -> list[tuple[int, Registration]]:
    """Geordnete Zeilenliste für CSV-Export UND Parser — EINE Zeile je
    eindeutiger CH-Lizenznummer (erste verwendbare Anmeldung gewinnt). FOREIGN
    sowie Anmeldungen ohne Hund/Hundeführer werden übersprungen.

    Builder und Parser rufen DIESELBE Funktion auf, damit die Zeilennummer N im
    TKAMO-Bericht immer auf dieselbe Lizenz zeigt. Reihenfolge innerhalb eines
    Events: Kategorie, Klasse, id — Events in der übergebenen Reihenfolge.

    Dedup auf Lizenz (Wunsch Chris 2026-11-27): ein Hund, der an mehreren Events
    eines Wochenendes gemeldet ist, wurde sonst mehrfach an TKAMO geschickt → pro
    Event derselbe Fehler. Eine Klassen-/Namenskorrektur wirkt weiterhin auf ALLE
    Events des Hundes (der Rückweg sucht über die Lizenz/den Hund)."""
    rows: list[tuple[int, Registration]] = []
    seen: set[str] = set()
    for event_id in event_ids:
        regs = db.session.execute(
            db.select(Registration)
            .filter_by(event_id=event_id)
            .filter(Registration.status.in_(_LIZENZCHECK_STATUSES))
            .order_by(Registration.category_code, Registration.class_level, Registration.id)
        ).scalars().all()
        for reg in regs:
            dog = reg.dog
            if not dog or not reg.handler:
                continue
            if dog.license_kind == LicenseKind.FOREIGN:
                continue
            # Oldies gehoeren laut TKAMO-Weisung 2027 §2.2.2 NICHT in den
            # Lizenzcheck-Upload ("alle Oldies-Lizenznummern im File loeschen").
            if dog.is_oldie:
                continue
            lic = (dog.license_no or "").strip()
            if not lic or lic in seen:
                continue
            seen.add(lic)
            rows.append((event_id, reg))
    return rows


# ── 0. Lizenzcheck-Auswahl (Multi-Event) ─────────────────────────────────────

@club_bp.get("/lizenzcheck")
@login_required
def club_lizenzcheck_select():
	"""
	Seite zur Auswahl von Events für Wochenend-Lizenzcheck.
	Zeigt Events mit Checkboxen für Multi-Event-Bundle.
	"""
	if not current_user.can_manage_club:
		abort(403)

	# Offene Events nach Datum splitten (Referenz ends_at/starts_at, siehe
	# split_events_upcoming_past) statt nach exaktem Zeitstempel zu filtern —
	# sonst verschwindet das heutige Turnier, sobald seine Startzeit vorbei ist.
	all_open = db.session.execute(
		db.select(Event)
		.filter_by(status='open')
		.order_by(Event.starts_at.asc())
	).scalars().all()
	events, _past = split_events_upcoming_past(all_open)

	return render_template(
		"club/lizenzcheck_select.html",
		events=events,
	)


# ── 1. CSV-Export für TKAMO ──────────────────────────────────────────────────

@club_bp.get("/events/<int:event_id>/lizenzcheck/csv")
@login_required
def event_lizenzcheck_csv(event_id):
    """Exportiert Anmeldungen als CSV im TKAMO-Format (nur CH-Lizenzen)."""
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Lizenznummer", "Kategorie", "Klasse", "Hundename",
                     "Vereinsnummer", "Vorname", "Nachname", "HF-Mail"])

    # Eine Zeile je eindeutiger CH-Lizenz (shared helper = identisch zum Parser).
    for _ev_id, reg in _lizenzcheck_rows([event_id]):
        dog     = reg.dog
        handler = reg.handler

        # Vereinsnummer: primär aus dem AOA/SportyDog-Import (reg.club_name,
        # befüllt mit der dortigen "Vereinsnummer"-Spalte) — die meisten
        # Teilnehmer sind Gäste ohne Portal-Login und haben keinen User-Account.
        # Fallback: eigene Portal-Mitglieder über User → Club.
        vereinsnummer = (reg.club_name or "").strip()
        if not vereinsnummer:
            user = db.session.execute(
                db.select(User).filter_by(person_id=handler.id)
            ).scalar_one_or_none()
            vereinsnummer = (user.club.vereinsnummer if user and user.club else "") or ""

        cat_csv = _CAT_LABEL.get(
            reg.category_code[:1].upper() if reg.category_code else "", reg.category_code or ""
        )
        writer.writerow([
            dog.license_no or "",
            cat_csv,
            reg.class_level or "",
            dog.tka_name or dog.name or "",
            vereinsnummer,
            handler.first_name or "",
            handler.last_name or "",
            handler.email or "",
        ])

    # TKAMO liest die Datei als Windows-1252 (nicht UTF-8) ein — bei UTF-8-Encoding
    # entstehen Mojibake-Artefakte bei Umlauten/Akzenten (z.B. "Taïgan" → "TaÃ¯gan").
    # errors="replace" verhindert einen Crash bei Zeichen ausserhalb von cp1252
    # (z.B. seltene Sonderzeichen in Hundenamen).
    return Response(
        output.getvalue().encode("cp1252", errors="replace"),
        content_type="text/csv; charset=windows-1252",
        headers={"Content-Disposition": f'attachment; filename="lizenzcheck_{event_id}.csv"'},
    )


# ── 1a. Teilnehmerliste nach Tierschutzverordnung (SW-Guide M-10 / TSchV Art. 30a) ──

@club_bp.get("/events/<int:event_id>/tierschutzliste/csv")
@login_required
def event_tierschutzliste_csv(event_id):
    """SW-Guide M-10 (TSchV Art. 30a Abs. 2 lit. a / Abs. 6): Teilnehmerliste fürs
    Veterinäramt. Pro teilnehmende Person (Hundeführer) Name, Adresse und
    Nationalität plus Anzahl und Mikrochip-Identifikation der mitgeführten Hunde.

    Anders als der Lizenzcheck werden hier ALLE aktiven Anmeldungen gelistet —
    auch ausländische Hunde und Oldies (tierschutzrelevant) und ohne Lizenz-Dedup.
    """
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    ioc_label = dict(IOC_COUNTRIES)   # IOC-Code → deutscher Klarname

    regs = db.session.execute(
        db.select(Registration)
        .filter_by(event_id=event_id)
        .filter(Registration.status.in_(_LIZENZCHECK_STATUSES))
    ).scalars().all()

    # Nach teilnehmender Person (handler) gruppieren, Hunde je Person sammeln.
    # Ein Hund kann pro Person mehrfach gemeldet sein (mehrere Läufe) → dedup per dog.id.
    people: dict[int, dict] = {}
    for reg in regs:
        handler = reg.handler
        dog = reg.dog
        if not handler or not dog:
            continue
        entry = people.setdefault(handler.id, {"person": handler, "dogs": []})
        if dog.id not in {d.id for d in entry["dogs"]}:
            entry["dogs"].append(dog)

    def _person_key(e):
        p = e["person"]
        return ((p.last_name or "").lower(), (p.first_name or "").lower())

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow([
        "Nachname", "Vorname", "Adresse", "PLZ", "Ort", "Nationalität",
        "Anzahl Hunde", "Hundename", "Mikrochipnummer", "Lizenznummer",
    ])

    for entry in sorted(people.values(), key=_person_key):
        p = entry["person"]
        dogs = sorted(entry["dogs"], key=lambda d: (d.name or "").lower())
        nat = ioc_label.get((p.nationality or "").upper(), p.nationality or "")
        n_dogs = len(dogs)
        # Eine Zeile pro Hund (Personendaten wiederholt) → das Veterinäramt kann
        # je Tier die Chipnummer abgleichen; die Spalte "Anzahl Hunde" fasst zusammen.
        for dog in dogs:
            writer.writerow([
                p.last_name or "",
                p.first_name or "",
                p.street or "",
                p.postal_code or "",
                p.city or "",
                nat,
                n_dogs,
                dog.name or "",
                dog.microchip or "",
                dog.license_no or "",
            ])

    # utf-8-sig: diese Liste liest der Veranstalter selbst (Excel) — BOM sorgt für
    # korrekte Umlaut-Darstellung; KEIN cp1252 wie beim TKAMO-Lizenzcheck.
    filename = f"teilnehmerliste_tierschutz_{event_id}.csv"
    return Response(
        output.getvalue().encode("utf-8-sig"),
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── 1b. Multi-Event CSV-Export (Wochenend-Bundle) ────────────────────────────

@club_bp.get("/lizenzcheck-multi/csv")
@login_required
def club_lizenzcheck_multi_csv():
    """
    Exportiert Anmeldungen aus mehreren Events als kombiniertes CSV.
    Input: ?events=34,35 (komma-separierte Event-IDs)
    Output: CSV mit zusätzlicher Spalte "Event"
    """
    events_param = request.args.get("events", "").strip()
    if not events_param:
        abort(400)

    try:
        event_ids = [int(x.strip()) for x in events_param.split(",")]
    except ValueError:
        abort(400)

    if not event_ids:
        abort(400)

    # Access-Check: aktueller User muss auf alle Events Zugriff haben
    events = []
    for event_id in event_ids:
        event = db.session.get(Event, event_id)
        if not event:
            abort(404)
        _assert_event_access(event)
        events.append(event)

    events_by_id = {e.id: e for e in events}

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    # Header + "Event"-Spalte
    writer.writerow(["Event", "Lizenznummer", "Kategorie", "Klasse", "Hundename",
                     "Vereinsnummer", "Vorname", "Nachname", "HF-Mail"])

    # Eine Zeile je eindeutiger CH-Lizenz ÜBER ALLE Events (shared helper =
    # identisch zum Parser): ein Hund an mehreren Wochenend-Events wird nur EINMAL
    # an TKAMO geschickt, statt pro Event denselben Fehler zu erzeugen.
    for event_id, reg in _lizenzcheck_rows(event_ids):
        dog     = reg.dog
        handler = reg.handler

        # Event-Name oder Datum (repräsentatives Event der Lizenz)
        event = events_by_id.get(event_id)
        event_label = event.name if event else f"Event {event_id}"

        # Vereinsnummer (wie im Single-Event-Export)
        vereinsnummer = (reg.club_name or "").strip()
        if not vereinsnummer:
            user = db.session.execute(
                db.select(User).filter_by(person_id=handler.id)
            ).scalar_one_or_none()
            vereinsnummer = (user.club.vereinsnummer if user and user.club else "") or ""

        cat_csv = _CAT_LABEL.get(
            reg.category_code[:1].upper() if reg.category_code else "", reg.category_code or ""
        )
        writer.writerow([
            event_label,
            dog.license_no or "",
            cat_csv,
            reg.class_level or "",
            dog.tka_name or dog.name or "",
            vereinsnummer,
            handler.first_name or "",
            handler.last_name or "",
            handler.email or "",
        ])

    return Response(
        output.getvalue().encode("cp1252", errors="replace"),
        content_type="text/csv; charset=windows-1252",
        headers={"Content-Disposition": f'attachment; filename="lizenzcheck_multi_{len(event_ids)}_events.csv"'},
    )


# ── 2. TKAMO-Antwort verarbeiten ─────────────────────────────────────────────

def _send_club_mismatch_emails(club_mismatch_by_handler: dict, events: list, event_ids: list, test_mode: bool = False) -> list:
	"""Versendet Club-Mismatch-Benachrichtigungen und gibt Status-Meldungen zurück.
	test_mode=True: Idempotency-Key mit Timestamp versehen (erlaubt wiederholte Tests)."""
	status_msgs = []
	for handler_id, cm_data in club_mismatch_by_handler.items():
		handler = cm_data["handler"]
		if not handler or not handler.email:
			continue
		try:
			from app.services import mailer
			handler_name = f"{handler.first_name} {handler.last_name}".strip() or handler.email
			event_ids_for_dog = sorted(list(cm_data["event_ids"]))

			dogs_with_clubs = []
			for dog_data in cm_data["dogs"]:
				dog = db.session.get(Dog, dog_data["dog_id"])
				if dog:
					# Club-Name aus Vereinsnummer (nicht Veranstalter!)
					club_number = dog_data["club_number"]
					club = db.session.execute(
						db.select(Club).filter_by(vereinsnummer=club_number)
					).scalar_one_or_none() if club_number else None
					club_name = club.name if club else (club_number or "")
					dogs_with_clubs.append({
						"dog_name": dog_data["dog_name"],
						"license_no": dog_data["license_no"],
						"club_number": dog_data["club_number"],
						"club_name": club_name,
					})

			token_tkamo = _make_club_mismatch_token(event_ids_for_dog, handler_id, "tkamo_updated")
			url_confirm_tkamo = url_for("club.lizenzcheck_confirm_club_mismatch", token=token_tkamo, action="tkamo", _external=True)
			url_portal_edit = url_for("club.event_detail", event_id=event_ids_for_dog[0], _anchor="ap-quick-add", _external=True)

			html = render_template(
				"email/club_mismatch_notification.html",
				handler_name=handler_name,
				dogs=dogs_with_clubs,
				url_confirm_tkamo=url_confirm_tkamo,
				url_portal_edit=url_portal_edit,
			)
			subject = "Verein-Nichtübereinstimmung / Discordance d'association"
			idem_key = f"lic-club-mismatch-{handler_id}-{'-'.join(str(eid) for eid in event_ids_for_dog)}"
			if test_mode:
				idem_key += f"-test-{int(time.time())}"
			reply_to = events[0].organiser_club.email if events[0].organiser_club else None

			ok = mailer.send_email(
				to=handler.email, subject=subject, html=html,
				reply_to=reply_to, to_name=handler_name,
				tags=["agilityportal", "lizenzcheck", "club_mismatch"],
				idempotency_key=idem_key,
			)
			if ok:
				status_msgs.append(
					f"📧 Club-Mismatch-Mail gesendet an {handler.email} — "
					f"{len(dogs_with_clubs)} Hund(e)"
				)
			else:
				status_msgs.append(f"⚠️ Club-Mismatch-Mail-Fehler für {handler.email}")
			time.sleep(0.5)
		except Exception as exc:
			status_msgs.append(f"⚠️ Club-Mismatch-Mail-Fehler: {exc}")
	return status_msgs


def _parse_and_apply_tkamo_multi(events: list, report_text: str, test_mode: bool = False) -> tuple[list, list, list, list]:
	"""
	Parst TKAMO-Text für mehrere Events zusammen.
	Ähnlich wie Single-Event, aber verarbeitet Anmeldungen aus allen Events.

	Rückgabe: (name_changes, class_emails, club_mismatch_emails, inactive_licenses)
	test_mode: Wenn True, Idempotency-Keys mit Timestamp versehen (erlaubt Tests)
	"""
	event_ids = [e.id for e in events]

	# Zeilennummer → (license_no, event_id) — IDENTISCHE Dedup/Reihenfolge wie der
	# CSV-Export (shared helper), damit "Zeile N" immer auf dieselbe Lizenz zeigt.
	row_to_license_event: dict[int, tuple[str, int]] = {}
	for _i, (event_id, reg) in enumerate(_lizenzcheck_rows(event_ids)):
		row_to_license_event[_i + 2] = (reg.dog.license_no, event_id)

	# Reply-To vom ersten Event
	reply_to = None
	if events[0].organiser_club and events[0].organiser_club.email:
		reply_to = events[0].organiser_club.email

	name_changes:        list[str] = []
	class_emails:        list[str] = []
	club_mismatch_emails: list[str] = []
	inactive_licenses:   list[str] = []

	# Sammle club-mismatch Fälle pro Handler
	club_mismatch_by_handler: dict[int, dict] = {}  # handler_id → {dog_ids, event_ids, ...}

	for line in report_text.splitlines():
		line = line.strip()
		if not line:
			continue

		# ── Club-Mismatch: "Verein ... stimmt auf Zeile N nicht mit Hundeführer überein" ───
		if re.search(r'nicht mit Hundeführer überein', line, re.IGNORECASE):
			m_row = re.search(r'Zeile\s+(\d+)', line, re.IGNORECASE)
			if m_row:
				row_num = int(m_row.group(1))
				if row_num in row_to_license_event:
					license_no, event_id = row_to_license_event[row_num]
					dog = db.session.execute(
						db.select(Dog).filter_by(license_no=license_no)
					).scalar_one_or_none()
					if dog:
						# Handler aus einer Registration des Hundes
						reg = db.session.execute(
							db.select(Registration).filter(
								Registration.dog_id == dog.id,
								Registration.event_id.in_(event_ids)
							)
						).scalar_one_or_none()
						if reg and reg.handler:
							handler_id = reg.handler.id
							if handler_id not in club_mismatch_by_handler:
								club_mismatch_by_handler[handler_id] = {
									"handler": reg.handler,
									"dogs": [],
									"event_ids": set(event_ids),
								}
							club_mismatch_by_handler[handler_id]["dogs"].append({
								"dog_id": dog.id,
								"dog_name": dog.name,
								"license_no": license_no,
								"club_number": (reg.club_name or "").strip(),
							})
							# Flag setzen: club_mismatch_acknowledged = False (offen)
							reg.club_mismatch_acknowledged = False
			continue

		if line.lower().startswith('warnung'):
			class_emails.append(f"ℹ️ {line}")
			continue

		if re.search(r'inaktiv|nicht aktiv|gesperrt|inactif|inactive', line, re.IGNORECASE):
			m_lic = re.search(r'Lizenz\s+(\S+)', line, re.IGNORECASE)
			license_no = m_lic.group(1).rstrip('.,') if m_lic else "?"
			inactive_licenses.append(f"⛔ Inaktive Lizenz {license_no} — nicht startberechtigt!")
			continue

		# Falsche Klasse → Multi-Event-Token generieren (flexibel parsen)
		if 'Klasse im System' in line:
			m_cls = re.search(
				r'Lizenz\s+([^\s.]+(?:\s+\S+)?).*?Klasse im System:\s*(\S+)',
				line, re.IGNORECASE
			)
		else:
			m_cls = None
		if m_cls and 'Klasse im System' in line:
			# Lizenz: nur erste Wort nehmen (z.B. "1 Lord" → "1")
			license_no = m_cls.group(1).rstrip('.').split()[0]
			sys_code = m_cls.group(2).upper()

			# Versuche sys_code zu parsen: "L1" (Kategorie+Klasse) oder "LA" (Kategorie+Level) etc.
			m_sys = re.match(r'([SMIL])(\d|[A-Z])', sys_code)
			if m_sys:
				sys_cat_raw = m_sys.group(1)
				sys_cat = _CAT_FROM_CODE.get(sys_cat_raw, sys_cat_raw)
				level_code = m_sys.group(2)
				# Versuche zu parsen: Ziffer = Klasse, Buchstabe = Level
				try:
					sys_cls = int(level_code)
				except ValueError:
					sys_cls = 0  # Buchstabe: kein numerisches Level
			else:
				# Fallback: Ganzer Code ist Kategorie (für alternative Formate)
				sys_cat = sys_code
				sys_cls = 0

			# Import-Klasse aus der Zeile lesen (flexibel: "L1" oder "LA" etc.)
			m_imp = re.search(r'Klasse im Import:\s*(\S+)', line, re.IGNORECASE)
			if m_imp:
				imp_code = m_imp.group(1).upper()
				m_imp_parse = re.match(r'([SMIL])(\d|[A-Z])', imp_code)
				if m_imp_parse:
					imp_cat = _CAT_FROM_CODE.get(m_imp_parse.group(1), m_imp_parse.group(1))
					level_code = m_imp_parse.group(2)
					try:
						imp_cls = int(level_code)
					except ValueError:
						imp_cls = 0
				else:
					imp_cat = imp_code
					imp_cls = 0
			else:
				imp_cat, imp_cls = sys_cat, sys_cls

			dog = db.session.execute(
				db.select(Dog).filter_by(license_no=license_no)
			).scalar_one_or_none()

			if not dog:
				class_emails.append(f"Lizenz {license_no} nicht im System — Mail nicht gesendet.")
				continue

			# Alle Events mit diesem Dog sammeln
			event_ids_for_dog = []
			for event_id in event_ids:
				reg = db.session.execute(
					db.select(Registration).filter_by(event_id=event_id, dog_id=dog.id)
				).scalar_one_or_none()
				if reg:
					event_ids_for_dog.append(event_id)

			if not event_ids_for_dog:
				class_emails.append(f"Lizenz {license_no} in keinem Event — Mail nicht gesendet.")
				continue

			# Handler aus einer beliebigen Registration
			reg = db.session.execute(
				db.select(Registration).filter_by(dog_id=dog.id).filter(Registration.event_id.in_(event_ids_for_dog))
			).scalars().first()

			handler_email = reg.handler.email if reg and reg.handler else None
			handler_name  = (
				f"{reg.handler.first_name} {reg.handler.last_name}".strip()
				if reg and reg.handler else license_no
			)

			# Multi-Event-Token
			token_import = _make_confirm_token(event_ids_for_dog, dog.id, imp_cat, imp_cls)
			token_system = _make_confirm_token(event_ids_for_dog, dog.id, sys_cat, sys_cls)

			if handler_email:
				try:
					from app.services import mailer
					url_import = url_for(
						"club.lizenzcheck_confirm", token=token_import, _external=True
					)
					url_system = url_for(
						"club.lizenzcheck_confirm", token=token_system, _external=True
					)
					html = render_template(
						"email/class_confirm.html",
						event=events[0],  # Primary event
						handler_name=handler_name,
						dog_name=dog.name,
						license_no=license_no,
						cat_import_label=_CAT_LABEL.get(imp_cat, imp_cat),
						cls_import=imp_cls,
						cat_system_label=_CAT_LABEL.get(sys_cat, sys_cat),
						cls_system=sys_cls,
						url_confirm_import=url_import,
						url_confirm_system=url_system,
					)
					subject = f"Klassen-Bestätigung / Confirmation de classe – Wochenende"
					idem_key = f"lic-{license_no}-classchange-{'-'.join(str(eid) for eid in sorted(event_ids_for_dog))}"
					ok = mailer.send_email(
						to=handler_email, subject=subject, html=html,
						reply_to=reply_to, to_name=handler_name,
						tags=["agilityportal", "lizenzcheck", "classchange"],
						idempotency_key=idem_key,
					)
					if ok:
						event_count = len(event_ids_for_dog)
						class_emails.append(
							f"📧 Mail gesendet an {handler_email} — {dog.name} ({license_no}): "
							f"{_CAT_LABEL.get(imp_cat, imp_cat)} Kl.{imp_cls} vs. "
							f"{_CAT_LABEL.get(sys_cat, sys_cat)} Kl.{sys_cls} ({event_count} Events)"
						)
					else:
						class_emails.append(f"⚠️ Mail-Fehler {license_no}: Versand fehlgeschlagen")
					time.sleep(0.5)
				except Exception as exc:
					class_emails.append(f"⚠️ Mail-Fehler {license_no}: {exc}")
			else:
				class_emails.append(
					f"Keine Mail-Adresse für {license_no} — Klasse offen: "
					f"{_CAT_LABEL.get(imp_cat, imp_cat)} Kl.{imp_cls} vs. "
					f"{_CAT_LABEL.get(sys_cat, sys_cat)} Kl.{sys_cls}"
				)
			continue

		# Hundename
		if 'Hundename' in line:
			m_name = re.search(r'Im System\s+(.+)$', line, re.IGNORECASE)
			if not m_name:
				continue
			system_name = m_name.group(1).strip()

			license_no = None
			m_lic = re.search(r'Lizenz\s+(\S+)', line, re.IGNORECASE)
			if m_lic:
				license_no = m_lic.group(1).rstrip('.,')
			else:
				# Zeilennummer verwenden, wenn Lizenz nicht in der Zeile ist
				m_row = re.search(r'Zeile\s+(\d+)', line, re.IGNORECASE)
				if m_row:
					row_num_lookup = int(m_row.group(1))
					if row_num_lookup in row_to_license_event:
						license_no = row_to_license_event[row_num_lookup][0]

			if license_no:
				dog = db.session.execute(
					db.select(Dog).filter_by(license_no=license_no)
				).scalar_one_or_none()
				if dog:
					old_tka_name = dog.tka_name
					dog.tka_name = system_name
					if old_tka_name != system_name:
						name_changes.append(
							f"✏️ TKAMO-Name: {license_no} '{old_tka_name or dog.name}' → '{system_name}'"
						)
					else:
						name_changes.append(
							f"✏️ TKAMO-Name: {license_no} '{system_name}' (Schreibweise bestätigt)"
						)

	db.session.commit()

	# Club-Mismatch-Mails versenden
	cm_emails = _send_club_mismatch_emails(club_mismatch_by_handler, events, event_ids, test_mode=test_mode)
	club_mismatch_emails.extend(cm_emails)

	return name_changes, class_emails, club_mismatch_emails, inactive_licenses


def _parse_and_apply_tkamo(event, report_text: str, test_mode: bool = False) -> tuple[list, list, list, list]:
    """
    Parst TKAMO-Text und führt automatische Aktionen aus.

    Rückgabe: (name_changes, class_emails, club_mismatch_emails, inactive_licenses)
      name_changes        : Liste von Strings (was geändert wurde)
      class_emails        : Liste von Strings (Klassen-Bestätigungsmails)
      club_mismatch_emails: Liste von Strings (Club-Mismatch-Mails)
      inactive_licenses   : Liste von Strings (inaktive Lizenzen → nicht startberechtigt)
    test_mode: Wenn True, Idempotency-Keys mit Timestamp versehen (erlaubt Tests)
    """
    event_id = event.id

    # Zeilennummer → Lizenznummer — IDENTISCHE Dedup/Reihenfolge wie der
    # CSV-Export (shared helper), damit "Zeile N" immer auf dieselbe Lizenz zeigt.
    row_to_license: dict[int, str] = {}
    for _i, (_ev_id, reg) in enumerate(_lizenzcheck_rows([event_id])):
        row_to_license[_i + 2] = reg.dog.license_no

    # Reply-To = Vereins-E-Mail des Veranstalters
    reply_to = None
    if event.organiser_club and event.organiser_club.email:
        reply_to = event.organiser_club.email

    name_changes:        list[str] = []
    class_emails:        list[str] = []
    club_mismatch_emails: list[str] = []
    inactive_licenses:   list[str] = []

    # Club-mismatch Sammlung (wie Multi-Event)
    club_mismatch_by_handler: dict[int, dict] = {}

    for line in report_text.splitlines():
        line = line.strip()
        if not line:
            continue

        # ── Club-Mismatch: "Verein ... stimmt auf Zeile N nicht mit Hundeführer überein" ───
        if re.search(r'nicht mit Hundeführer überein', line, re.IGNORECASE):
        	m_row = re.search(r'Zeile\s+(\d+)', line, re.IGNORECASE)
        	if m_row:
        		row_num = int(m_row.group(1))
        		if row_num in row_to_license:
        			license_no = row_to_license[row_num]
        			dog = db.session.execute(
        				db.select(Dog).filter_by(license_no=license_no)
        			).scalar_one_or_none()
        			if dog:
        				reg = db.session.execute(
        					db.select(Registration).filter_by(event_id=event_id, dog_id=dog.id)
        				).scalar_one_or_none()
        				if reg and reg.handler:
        					handler_id = reg.handler.id
        					if handler_id not in club_mismatch_by_handler:
        						club_mismatch_by_handler[handler_id] = {
        							"handler": reg.handler,
        							"dogs": [],
        							"event_ids": {event_id},
        						}
        					club_mismatch_by_handler[handler_id]["dogs"].append({
        						"dog_id": dog.id,
        						"dog_name": dog.name,
        						"license_no": license_no,
        						"club_number": (reg.club_name or "").strip(),
        					})
        					reg.club_mismatch_acknowledged = False
        	continue

        # ── Warnung (z.B. Oldie) → als Info in class_emails ──────────────────
        if line.lower().startswith('warnung'):
            class_emails.append(f"ℹ️ {line}")
            continue

        # ── Inaktive Lizenz ───────────────────────────────────────────────────
        if re.search(r'inaktiv|nicht aktiv|gesperrt|inactif|inactive', line, re.IGNORECASE):
            m_lic = re.search(r'Lizenz\s+(\S+)', line, re.IGNORECASE)
            license_no = m_lic.group(1).rstrip('.,') if m_lic else "?"
            inactive_licenses.append(f"⛔ Inaktive Lizenz {license_no} — nicht startberechtigt!")
            continue

        # ── Falsche Klasse → Mail mit Bestätigungs-Links ─────────────────────
        if 'Klasse im System' in line:
            # Flexible Regex: Lizenz kann mehrere Wörter sein, Klasse wird flexibel geparst
            m_cls = re.search(
                r'Lizenz\s+([^\s.]+(?:\s+\S+)?).*?Klasse im System:\s*(\S+)',
                line, re.IGNORECASE
            )
        else:
            m_cls = None
        if m_cls and 'Klasse im System' in line:
            # Lizenz: nur erste Wort nehmen (z.B. "1 Lord" → "1")
            license_no = m_cls.group(1).rstrip('.').split()[0]
            sys_code = m_cls.group(2).upper()

            # Versuche sys_code zu parsen: "L1" (Kategorie+Klasse) oder "LA" (Kategorie+Level) etc.
            m_sys = re.match(r'([SMIL])(\d|[A-Z])', sys_code)
            if m_sys:
                sys_cat_raw = m_sys.group(1)
                sys_cat = _CAT_FROM_CODE.get(sys_cat_raw, sys_cat_raw)
                level_code = m_sys.group(2)
                # Versuche zu parsen: Ziffer = Klasse, Buchstabe = Level
                try:
                    sys_cls = int(level_code)
                except ValueError:
                    sys_cls = 0  # Buchstabe: kein numerisches Level
            else:
                # Fallback: Ganzer Code ist Kategorie (für alternative Formate)
                sys_cat = sys_code
                sys_cls = 0

            # Import-Klasse aus der Zeile lesen (flexibel)
            m_imp = re.search(r'Klasse im Import:\s*(\S+)', line, re.IGNORECASE)
            if m_imp:
                imp_code = m_imp.group(1).upper()
                m_imp_parse = re.match(r'([SMIL])(\d)', imp_code)
                if m_imp_parse:
                    imp_cat = _CAT_FROM_CODE.get(m_imp_parse.group(1), m_imp_parse.group(1))
                    imp_cls = int(m_imp_parse.group(2))
                else:
                    imp_cat = imp_code
                    imp_cls = 0
            else:
                imp_cat, imp_cls = sys_cat, sys_cls

            dog = db.session.execute(
                db.select(Dog).filter_by(license_no=license_no)
            ).scalar_one_or_none()

            if not dog:
                class_emails.append(f"Lizenz {license_no} nicht im System — Mail nicht gesendet.")
                continue

            # Handler für dieses Event finden
            reg = db.session.execute(
                db.select(Registration).filter_by(event_id=event_id, dog_id=dog.id)
            ).scalar_one_or_none()

            handler_email = reg.handler.email if reg and reg.handler else None
            handler_name  = (
                f"{reg.handler.first_name} {reg.handler.last_name}".strip()
                if reg and reg.handler else license_no
            )

            # Tokens für beide Optionen
            token_import = _make_confirm_token(event_id, dog.id, imp_cat, imp_cls)
            token_system = _make_confirm_token(event_id, dog.id, sys_cat, sys_cls)

            # URLs — wir sind bereits im Request-Kontext, _external=True genügt
            url_import = url_for(
                "club.lizenzcheck_confirm", token=token_import, _external=True
            )
            url_system = url_for(
                "club.lizenzcheck_confirm", token=token_system, _external=True
            )

            if handler_email:
                try:
                    from app.services import mailer
                    html = render_template(
                        "email/class_confirm.html",
                        event=event,
                        handler_name=handler_name,
                        dog_name=dog.name,
                        license_no=license_no,
                        cat_import_label=_CAT_LABEL.get(imp_cat, imp_cat),
                        cls_import=imp_cls,
                        cat_system_label=_CAT_LABEL.get(sys_cat, sys_cat),
                        cls_system=sys_cls,
                        url_confirm_import=url_import,
                        url_confirm_system=url_system,
                    )
                    subject = f"Klassen-Bestätigung / Confirmation de classe – {event.name}"
                    idem_key = f"lic-{license_no}-classchange-{event_id}"
                    ok = mailer.send_email(
                        to=handler_email, subject=subject, html=html,
                        reply_to=reply_to, to_name=handler_name,
                        tags=["agilityportal", "lizenzcheck", "classchange"],
                        idempotency_key=idem_key,
                    )
                    if ok:
                        class_emails.append(
                            f"📧 Mail gesendet an {handler_email} — {dog.name} ({license_no}): "
                            f"{_CAT_LABEL.get(imp_cat, imp_cat)} Kl.{imp_cls} vs. "
                            f"{_CAT_LABEL.get(sys_cat, sys_cat)} Kl.{sys_cls}"
                        )
                    else:
                        class_emails.append(f"⚠️ Mail-Fehler {license_no}: Versand fehlgeschlagen")
                    time.sleep(0.5)
                except Exception as exc:
                    class_emails.append(f"⚠️ Mail-Fehler {license_no}: {exc}")
            else:
                class_emails.append(
                    f"Keine Mail-Adresse für {license_no} — Klasse offen: "
                    f"{_CAT_LABEL.get(imp_cat, imp_cat)} Kl.{imp_cls} vs. "
                    f"{_CAT_LABEL.get(sys_cat, sys_cat)} Kl.{sys_cls}"
                )
            continue

        # ── Hundename → TKAMO-System-Namen in tka_name übernehmen ───────────
        # Lizenz ist NIE in dieser Zeile — immer nur Zeile N.
        # Schreibt NICHT mehr in dog.name (das bleibt der AOA-Name für alle
        # normalen Listen) — sondern in das eigene tka_name-Feld, das nur
        # beim TKAMO-CSV-Export verwendet wird.
        if 'Hundename' in line:
            m_name = re.search(r'Im System\s+(.+)$', line, re.IGNORECASE)
            if not m_name:
                continue
            system_name = m_name.group(1).strip()

            license_no = None
            m_lic = re.search(r'Lizenz\s+(\S+)', line, re.IGNORECASE)
            if m_lic:
                license_no = m_lic.group(1).rstrip('.,')
            else:
                m_row = re.search(r'Zeile\s+(\d+)', line, re.IGNORECASE)
                if m_row:
                    license_no = row_to_license.get(int(m_row.group(1)))

            if license_no:
                dog = db.session.execute(
                    db.select(Dog).filter_by(license_no=license_no)
                ).scalar_one_or_none()
                if dog:
                    old_tka_name = dog.tka_name
                    dog.tka_name = system_name  # immer übernehmen
                    if old_tka_name != system_name:
                        name_changes.append(
                            f"✏️ TKAMO-Name: {license_no} '{old_tka_name or dog.name}' → '{system_name}'"
                        )
                    else:
                        name_changes.append(
                            f"✏️ TKAMO-Name: {license_no} '{system_name}' (Schreibweise bestätigt)"
                        )

    db.session.commit()

    # Club-Mismatch-Mails versenden
    cm_emails = _send_club_mismatch_emails(club_mismatch_by_handler, [event], [event.id], test_mode=test_mode)
    club_mismatch_emails.extend(cm_emails)

    return name_changes, class_emails, club_mismatch_emails, inactive_licenses


@club_bp.post("/lizenzcheck-multi")
@login_required
def club_lizenzcheck_multi():
	"""
	Multi-Event TKAMO-Import.
	Input: ?events=34,35 + tkamo_result im Body
	Verarbeitet Lizenzcheck für alle Events zusammen.
	"""
	events_param = request.args.get("events", "").strip()
	if not events_param:
		abort(400)

	try:
		event_ids = [int(x.strip()) for x in events_param.split(",")]
	except ValueError:
		abort(400)

	if not event_ids:
		abort(400)

	# Access-Check
	events = []
	for event_id in event_ids:
		event = db.session.get(Event, event_id)
		if not event:
			abort(404)
		_assert_event_access(event)
		events.append(event)

	report_text = request.form.get("tkamo_result", "").strip()
	if not report_text:
		from flask import redirect, url_for, flash
		flash(_("Bitte TKAMO-Ergebnis einfügen."), "warning")
		return redirect(url_for("club.dashboard"))

	# test_mode aus Form-Parameter oder Query-Parameter
	test_mode = request.form.get("test_mode") or request.args.get("test_mode", "")
	test_mode = test_mode.lower() in ("1", "true", "yes")
	name_changes, class_emails, club_mismatch_emails, inactive_licenses = _parse_and_apply_tkamo_multi(events, report_text, test_mode=test_mode)

	# Speichere Lizenzcheck für alle Events
	for event in events:
		event.lizenzcheck_done_at = datetime.utcnow()
		event.lizenzcheck_report  = report_text
	db.session.commit()

	return render_template(
		"club/lizenzcheck_result_multi.html",
		events=events,
		report_text=report_text,
		name_changes=name_changes,
		class_emails=class_emails,
		club_mismatch_emails=club_mismatch_emails,
		inactive_licenses=inactive_licenses,
	)


@club_bp.post("/events/<int:event_id>/lizenzcheck")
@login_required
def event_lizenzcheck(event_id):
    event = db.session.get(Event, event_id)
    if not event:
        abort(404)
    _assert_event_access(event)

    report_text = request.form.get("tkamo_result", "").strip()
    if not report_text:
        from flask import redirect, url_for, flash
        flash(_("Bitte TKAMO-Ergebnis einfügen."), "warning")
        return redirect(url_for("club.event_detail", event_id=event_id))

    # test_mode aus Form-Parameter oder Query-Parameter
    test_mode = request.form.get("test_mode") or request.args.get("test_mode", "")
    test_mode = test_mode.lower() in ("1", "true", "yes")
    name_changes, class_emails, club_mismatch_emails, inactive_licenses = _parse_and_apply_tkamo(event, report_text, test_mode=test_mode)

    event.lizenzcheck_done_at = datetime.utcnow()
    event.lizenzcheck_report  = report_text
    db.session.commit()

    return render_template(
        "club/lizenzcheck_result.html",
        event=event,
        report_text=report_text,
        name_changes=name_changes,
        class_emails=class_emails,
        club_mismatch_emails=club_mismatch_emails,
        inactive_licenses=inactive_licenses,
    )


# ── 3. Bestätigung durch Teilnehmer (öffentlich) ─────────────────────────────

@club_bp.get("/lizenzcheck/confirm/<token>")
def lizenzcheck_confirm(token):
    """
    Öffentliche Route — Teilnehmer klickt Link in der Mail.
    Token enthält event_id (oder event_ids für Multi-Event), dog_id, cat, cls.
    Backward-compatible mit alten Single-Event-Tokens.
    """
    data = _decode_confirm_token(token)
    if not data:
        abort(400)

    dog = db.session.get(Dog, data["dog_id"])
    if not dog:
        abort(404)

    # Backward-compatibility: event_id (single) oder event_ids (multi)
    event_ids = data.get("event_ids") or [data.get("event_id")]
    if not event_ids or None in event_ids:
        abort(400)

    # Mindestens ein Event-Lookup für die Template-Anzeige (primary event)
    primary_event = db.session.get(Event, event_ids[0])
    if not primary_event:
        abort(404)

    new_cat = data["cat"]
    new_cls = data["cls"]

    # Dog aktualisieren
    dog.category    = new_cat
    dog.class_level = new_cls

    # Anmeldungen aktualisieren (für alle Events im Token)
    cat_full = _CAT_LABEL.get(new_cat, new_cat)
    for event_id in event_ids:
        regs = db.session.execute(
            db.select(Registration).filter_by(event_id=event_id, dog_id=dog.id)
        ).scalars().all()
        for reg in regs:
            reg.class_level   = new_cls
            reg.category_code = cat_full

    db.session.commit()

    return render_template(
        "club/lizenzcheck_confirm.html",
        event=primary_event,
        num_events=len(event_ids),
        dog_name=dog.name,
        license_no=dog.license_no,
        cat_label=cat_full,
        cls=new_cls,
    )


# ── 3c. Club-Mismatch-Bestätigung ───────────────────────────────────────────────

@club_bp.get("/lizenzcheck/confirm-club-mismatch/<token>")
def lizenzcheck_confirm_club_mismatch(token):
	"""Bestätigung für Club-Mismatch (beide Buttons in der Mail)."""
	data = _decode_club_mismatch_token(token)
	if not data:
		abort(400)

	event_ids = data.get("event_ids", [])
	handler_id = data.get("handler_id")
	action = data.get("action")

	if not event_ids or not handler_id or not action:
		abort(400)

	# Primary event für Template
	primary_event = db.session.get(Event, event_ids[0])
	if not primary_event:
		abort(404)

	# Alle Registrationen dieses Handlers mit club_mismatch aktualisieren
	handler = db.session.get(Person, handler_id)
	if not handler:
		abort(404)

	regs = db.session.execute(
		db.select(Registration).filter(
			Registration.handler_id == handler_id,
			Registration.event_id.in_(event_ids),
			Registration.club_mismatch_acknowledged == False
		)
	).scalars().all()

	for reg in regs:
		reg.club_mismatch_acknowledged = True

	db.session.commit()

	return render_template(
		"club/lizenzcheck_club_mismatch_confirm.html",
		event=primary_event,
		action=action,
		handler_name=f"{handler.first_name} {handler.last_name}".strip() or handler.email,
		num_registrations=len(regs),
	)

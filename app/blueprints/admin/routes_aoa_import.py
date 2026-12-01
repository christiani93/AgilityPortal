"""
AOA-Import – Registrierungen aus einem AOA-/SportyDog-CSV-Export importieren.

Das CSV-Format entspricht dem SportyDog-Export (Turnierplattform).
Importierte Datensätze werden direkt als CONFIRMED eingetragen,
der TKA-Lizenzcheck wird auf PENDING gesetzt (noch nicht geprüft).
Es werden keine E-Mails versendet.
"""
import csv
import io
import json
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, redirect,
                   render_template, request, url_for)
from flask_login import current_user

from app.extensions import db
from app.models import (Dog, DogOwner, DogOwnerRole, Event, LicenseKind, Person,
                        Registration, RegistrationStatus, TkaEventCheckStatus)

aoa_import_bp = Blueprint("aoa_import", __name__)


# ── Auth (gleich wie cups_admin) ──────────────────────────────────────────────

def _require_admin_key(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if current_user.is_authenticated and getattr(current_user, 'is_superadmin', False):
            return func(*args, **kwargs)
        expected = current_app.config.get("ADMIN_KEY")
        provided = request.args.get("key") or request.headers.get("X-Admin-Key")
        if not expected or provided != expected:
            abort(403)
        return func(*args, **kwargs)
    return wrapper


def _admin_key():
    if current_user.is_authenticated and getattr(current_user, 'is_superadmin', False):
        return ""
    return request.args.get("key") or ""


# ── Konstanten ────────────────────────────────────────────────────────────────

CATEGORY_MAP = {
    "large": "Large",
    "l": "Large",
    "intermediate": "Intermediate",
    "i": "Intermediate",
    "medium": "Medium",
    "m": "Medium",
    "small": "Small",
    "s": "Small",
}

# Geschlecht (TKAMO: "Weiblich"/"Männlich") → Dog.sex (M/F)
SEX_MAP = {
    "m": "M", "männlich": "M", "maennlich": "M", "mannlich": "M", "male": "M",
    "rüde": "M", "rude": "M",
    "f": "F", "w": "F", "weiblich": "F", "female": "F", "hündin": "F", "huendin": "F",
}

# Kurzpräfixe → 3-Zeichen IOC-Ländercode (Dog-Validator braucht genau 3 Buchstaben).
# ACHTUNG IOC ≠ ISO-3166: Deutschland=GER (nicht DEU), Niederlande=NED (nicht NLD),
# Schweiz=SUI (nicht CHE). TKAMO verlangt IOC-Codes (Weisung Resultatmeldung 3.1).
LICENSE_PREFIX_NORMALIZE = {
    "A": "AUT",
    "D": "GER",
    "F": "FRA",
    "B": "BEL",
    "I": "ITA",
    "E": "ESP",
    "NL": "NED",
    "CH": "SUI",
}


def _normalize_license(license_no: str) -> str:
    """
    Normalisiert die Lizenznummer:
    - Numerisch: unverändert (CH)
    - Präfix: auf 3 Großbuchstaben normalisieren (z.B. A-1234 → AUT-1234)
    """
    license_no = license_no.strip()
    if license_no.isdigit():
        return license_no
    if "-" in license_no:
        prefix, rest = license_no.split("-", 1)
        prefix_up = prefix.upper()
        normalized = LICENSE_PREFIX_NORMALIZE.get(prefix_up, prefix_up)
        # Auf 3 Zeichen auffüllen wenn nötig (Fallback)
        if len(normalized) < 3:
            normalized = normalized.ljust(3, "X")
        return f"{normalized}-{rest}"
    return license_no


def _detect_license_kind(license_no: str) -> LicenseKind:
    """Numerisch = CH, Präfix = FOREIGN."""
    if license_no.strip().isdigit():
        return LicenseKind.CH
    return LicenseKind.FOREIGN


def _normalize_sex(value: str) -> str | None:
    """Geschlecht aus dem TKAMO-Export auf 'M'/'F' normalisieren (Dog.sex).
    Leer/unbekannt → None."""
    v = (value or "").strip().lower()
    if not v:
        return None
    return SEX_MAP.get(v) or SEX_MAP.get(v[0])


def _unescape(text: str) -> str:
    """
    Entfernt Backslash-Escaping aus dem SportyDog/AOA-Export (DBISAM-Eigenart:
    Apostrophe/Anführungszeichen werden als \\' bzw. \\" exportiert).
    Betrifft Hundenamen, Personennamen und Vereinsnamen (z.B. "Cypat\\'Agil").
    """
    if not text:
        return text
    return text.replace("\\'", "'").replace('\\"', '"')


def _normalize_header(name: str) -> str:
    """Normalisiert einen Spaltennamen für den Vergleich: case-insensitive und
    ohne das AOA-/SportyDog-Suffix ' AOA' (echte Exporte haben z.B. 'H Lizenz AOA',
    während die Alias-Liste nur 'H Lizenz' kennt)."""
    s = (name or "").lower().strip()
    if s.endswith(" aoa"):
        s = s[:-4].strip()
    return s


def _find_column(headers: list[str], *candidates: str) -> str | None:
    """Sucht eine Spalte anhand mehrerer möglicher Namen (case-insensitive,
    ' AOA'-Suffix wird ignoriert)."""
    lookup: dict[str, str] = {}
    for h in headers:
        lookup.setdefault(_normalize_header(h), h)
    for c in candidates:
        match = lookup.get(_normalize_header(c))
        if match:
            return match
    return None


def _detect_columns(headers: list[str]) -> dict[str, str | None]:
    """Zentrale Spaltenerkennung für Preview UND Import (vorher divergent).
    Deckt AOA-/SportyDog-Original ('Lizenz'), TKAMO-Variante mit 'H '-/'HF '-
    Präfixen sowie das reale AOA-Export-Format mit ' AOA'-Suffix ab."""
    return {
        "license": _find_column(headers, "Lizenz", "LicenseNo", "License", "Lizenznummer", "H Lizenz"),
        "dog_name": _find_column(headers, "Hundename", "DogName", "Hund", "Name Hund", "H Name"),
        "category": _find_column(headers, "Kategorie", "Category", "Kat", "H Kategorie"),
        "class": _find_column(headers, "Klasse", "Class", "KL", "Kl", "H Kl Eingabe", "H Klasse"),
        "first_name": _find_column(headers, "Vorname", "FirstName", "Fname", "HF Vorname"),
        "last_name": _find_column(headers, "Nachname", "LastName", "Lname", "Name", "HF Name"),
        "email": _find_column(headers, "Email", "E-Mail", "EMail", "HF Email"),
        "phone": _find_column(headers, "Telefon", "Phone", "Tel", "HF Telefon"),
        # TKAMO-Exporte führen Telefon UND Mobile getrennt; Telefon ist oft leer,
        # Mobile gefüllt. phone2 dient als Fallback beim Zeilen-Lesen.
        "phone2": _find_column(headers, "Mobile", "Mobiltelefon", "Natel", "Handy"),
        "club": _find_column(headers, "Verein", "Club", "ClubName", "HF Verein"),
        "club_no": _find_column(headers, "Vereinsnummer", "ClubNo", "VereinsNr",
                                "Vereins-Nr.", "Vereins-Nr", "HF Vereinnr"),
        "breed": _find_column(headers, "Rasse", "Breed", "H Rasse"),
        # Geschlecht des Hundes (TKAMO: "Weiblich"/"Männlich") → Dog.sex (M/F)
        "sex": _find_column(headers, "Geschlecht", "Sex", "Sexe", "Geschlecht Hund"),
        # Chip-/Transpondernummer des Hundes → Dog.microchip (optional)
        "chip": _find_column(headers, "Chip", "Chipnummer", "Chip-Nr", "Chip-Nr.",
                             "Chipnr", "Microchip", "Mikrochip", "Transponder",
                             "Transpondernummer", "H Chip", "H Chipnummer"),
        # Franz. Hundelizenz (nur bei franz. Teilnehmern im Export vorhanden) → Dog.fapac_no
        "fapac": _find_column(headers, "FAPAC", "FAPAC-Nr", "FAPAC-Nr.", "N° FAPAC",
                              "Numero FAPAC", "Licence FAPAC", "H FAPAC"),
        # Stammbuch-Nummer (Schweiz. Hundestammbuch) → Dog.shsb
        "shsb": _find_column(headers, "SHSB", "SHSB-Nr", "SHSB-Nr.", "H SHSB", "Stammbuch-Nr", "StammbuchNr"),
        # Dt. VDH-Leistungsbuchnummer (nur bei dt. Teilnehmern im Export vorhanden) → Dog.leistungsbuch_no
        "leistungsbuch": _find_column(headers, "Leistungsbuch", "Leistungsbuch-Nr", "Leistungsbuch-Nr.",
                                      "Leistungsbuchnummer", "H Leistungsbuch"),
        # BCCS-SM Anmeldung (Flag ob Team bei SM mitlaufen soll) → Registration.bccs_sm
        # Suche direkt nach "smq" in jedem Spaltennamen (case-insensitive, als Fallback)
        "bccs_sm": next((h for h in headers if "smq" in (h or "").lower()), None),
    }


def _parse_bccs_sm(raw_value: str | None) -> bool:
    """SMQ-Spaltenwert → bool. 1 = ja, 0/leer/unbekannt = nein."""
    value = (raw_value or "").strip()
    return value.isdigit() and bool(int(value))


# Die SportyDog-/AOA-Datei hat nur EINE SM-Quali-Spalte ("SMQ"). Je nach Event-Typ
# steht sie fuer eine andere Qualifikation. Darum wird der eine Wert auf die
# passenden Registration-Flags gemappt:
#   - bccs_sm-Event   -> Registration.bccs_sm
#   - skbs_sm-Event   -> Registration.skbs_sm UND is_fmbb (ein SKBS-SM-Tag enthaelt
#                        laut Reglement die FMBB-Quali auf denselben Laeufen,
#                        vgl. Event.allows_fmbb)
#   - fmbb_quali-Event-> Registration.is_fmbb
_ALL_SM_FLAGS = ("bccs_sm", "skbs_sm", "is_fmbb")
_SM_FLAGS_BY_EVENT_TYPE = {
    "bccs_sm":    ("bccs_sm",),
    "skbs_sm":    ("skbs_sm", "is_fmbb"),
    "fmbb_quali": ("is_fmbb",),
}
_SM_FLAG_LABELS = {"bccs_sm": "BCCS-SM", "skbs_sm": "SKBS-SM", "is_fmbb": "FMBB"}
# FMBB laeuft nur in den Klassen 2 und 3 (FMBB WC Agility); Klasse-1-Hunde werden
# auch bei SMQ=1 NICHT als FMBB markiert.
_FMBB_ELIGIBLE_CLASSES = {2, 3}


def _sm_flags_for_event(event) -> tuple:
    """Registration-SM-Flags, die die SMQ-Spalte fuer diesen Event-Typ setzt
    (leer = kein SM-Event, SMQ wird dann ignoriert)."""
    return _SM_FLAGS_BY_EVENT_TYPE.get(getattr(event, "type", None), ()) if event else ()


def _expected_sm_flag(attr, is_sm, applicable, class_level) -> bool:
    """Sollwert eines SM-Flags: nur zutreffende Flags bekommen den SMQ-Wert,
    is_fmbb zusaetzlich nur in FMBB-Klassen (2/3); alle anderen -> False."""
    if attr not in applicable:
        return False
    if attr == "is_fmbb":
        return bool(is_sm and class_level in _FMBB_ELIGIBLE_CLASSES)
    return bool(is_sm)


def _apply_sm_flags(reg, event, raw_smq, smq_present=True) -> bool:
    """Setzt ALLE SM-Flags der Registration aus dem einzelnen SMQ-Wert + Event-Typ.
    Nicht zutreffende Flags werden auf False gesetzt, damit Altwerte eines frueheren
    Imports (z.B. bccs_sm auf einem SKBS-Event) nicht stehen bleiben. Ohne SMQ-Spalte
    im File (smq_present=False) werden die Flags NICHT angefasst (kein versehentliches
    Loeschen manueller Markierungen)."""
    if not smq_present:
        return False
    is_sm = _parse_bccs_sm(raw_smq)
    applicable = set(_sm_flags_for_event(event))
    cls = reg.verified_class_level or reg.class_level
    for attr in _ALL_SM_FLAGS:
        setattr(reg, attr, _expected_sm_flag(attr, is_sm, applicable, cls))
    return is_sm


def _parse_csv(file_content: str) -> tuple[list[dict], list[str]]:
    """
    Parst das SportyDog/AOA CSV.
    Gibt (rows, headers) zurück.
    Versucht Semikolon und Komma als Trennzeichen.
    """
    # Trennzeichen automatisch erkennen. Der Sniffer scheitert an manchen
    # TKAMO-Exporten ("Could not determine delimiter", viele leere Felder/Quotes);
    # dann das häufigste Trennzeichen der Kopfzeile nehmen (';' ist CH/TKAMO-Standard).
    sample = file_content[:2048]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=";,\t").delimiter
    except csv.Error:
        first_line = file_content.split("\n", 1)[0]
        delimiter = max(";,\t", key=first_line.count)
    reader = csv.DictReader(io.StringIO(file_content), delimiter=delimiter)
    rows = list(reader)
    headers = reader.fieldnames or []
    return rows, list(headers)


def _coerce_cell(value) -> str:
    """xlsx-Zellwerte (Zahl/Datum/None) zu Strings wie in einem CSV. Ganzzahlige
    Floats (openpyxl liest 1 als 1.0) ohne '.0', damit z.B. die Klasse '1' bleibt."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parse_xlsx(raw: bytes) -> tuple[list[dict], list[str]]:
    """Liest die erste Tabelle eines echten .xlsx (OOXML). SportyDog exportiert
    sauberes UTF-8 – anders als beim Umweg über 'Speichern als CSV' (cp1252,
    Umlaute kaputt). Alle Werte werden wie beim CSV als Strings geliefert."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        try:
            header_row = next(it)
        except StopIteration:
            return [], []
        headers = [_coerce_cell(h).strip() for h in header_row]
        rows = []
        for r in it:
            if r is None:
                continue
            row = {headers[i]: _coerce_cell(v) for i, v in enumerate(r) if i < len(headers)}
            if any(val.strip() for val in row.values()):
                rows.append(row)
        return rows, headers
    finally:
        wb.close()


def _decode_text(raw: bytes) -> str:
    """Dekodiert eine hochgeladene Text-/CSV-Datei. Zuerst UTF-8 (mit/ohne BOM);
    schlägt das fehl, ist es fast immer ein Excel-'Speichern als CSV' auf einem
    DE-Windows → cp1252 (sonst würden Umlaute zu � zerstört)."""
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", errors="replace")


def _read_upload(file) -> tuple[list[dict], list[str]]:
    """Liest den Upload als echtes .xlsx (openpyxl) ODER als CSV/Text.
    xlsx-Erkennung über Endung oder ZIP-Magic ('PK')."""
    raw = file.read()
    name = (file.filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")) or raw[:4] == b"PK\x03\x04":
        return _parse_xlsx(raw)
    return _parse_csv(_decode_text(raw))


# ── Routes ────────────────────────────────────────────────────────────────────

@aoa_import_bp.get("/admin/aoa-import")
@_require_admin_key
def aoa_import_home():
    from datetime import datetime as dt
    now = dt.utcnow()
    # Heute ab Mitternacht (UTC) — heute + zukünftige Events, nicht Vergangenheit
    today_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = Event.query.filter(Event.starts_at >= today_midnight).order_by(Event.starts_at.asc()).limit(100).all()
    return render_template(
        "admin/aoa_import/home.html",
        events=events,
        admin_key=_admin_key(),
    )


@aoa_import_bp.post("/admin/aoa-import/preview")
@_require_admin_key
def aoa_import_preview():
    """CSV hochladen und Vorschau der zu importierenden Datensätze zeigen."""
    event_id = request.form.get("event_id", type=int)
    if not event_id:
        flash("Bitte ein Event auswählen.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    event = db.session.get(Event, event_id)
    if not event:
        flash("Event nicht gefunden.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    file = request.files.get("csv_file")
    if not file or not file.filename:
        flash("Bitte eine CSV-Datei hochladen.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    try:
        rows, headers = _read_upload(file)
    except Exception as e:
        flash(f"Datei konnte nicht gelesen werden: {e}", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    # Spaltenmapping ermitteln (gemeinsam mit dem Import, s. _detect_columns)
    cols = _detect_columns(headers)
    col_license = cols["license"]
    col_dog_name = cols["dog_name"]
    col_category = cols["category"]
    col_class = cols["class"]
    col_first_name = cols["first_name"]
    col_last_name = cols["last_name"]
    col_email = cols["email"]
    col_phone = cols["phone"]
    col_club = cols["club"]
    col_club_no = cols["club_no"]
    col_bccs_sm = cols["bccs_sm"]

    missing = [n for n, c in [
        ("Lizenz", col_license), ("Hundename", col_dog_name),
        ("Kategorie", col_category), ("Klasse", col_class),
    ] if not c]

    if missing:
        flash(f"Pflichtspalten nicht gefunden: {', '.join(missing)}. "
              f"Gefundene Spalten: {', '.join(headers)}", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    # Vorschau aufbauen
    previews = []
    for i, row in enumerate(rows):
        license_no = _normalize_license((row.get(col_license) or "").strip())
        if not license_no:
            continue
        dog_name = _unescape((row.get(col_dog_name) or "").strip())
        cat_raw = (row.get(col_category) or "").strip()
        category = CATEGORY_MAP.get(cat_raw.lower(), cat_raw)
        try:
            class_level = int((row.get(col_class) or "").strip())
        except ValueError:
            class_level = 1

        first_name = _unescape((row.get(col_first_name) or "").strip()) if col_first_name else ""
        last_name = _unescape((row.get(col_last_name) or "").strip()) if col_last_name else ""
        email = (row.get(col_email) or "").strip() if col_email else ""
        phone = (row.get(col_phone) or "").strip() if col_phone else ""
        club_name = _unescape((row.get(col_club) or "").strip()) if col_club else ""
        club_no = (row.get(col_club_no) or "").strip() if col_club_no else ""

        # Prüfen ob bereits registriert
        existing_dog = Dog.query.filter_by(license_no=license_no).first()
        existing_reg = None
        if existing_dog:
            existing_reg = Registration.query.filter_by(
                event_id=event_id, dog_id=existing_dog.id
            ).first()

        previews.append({
            "row_no": i + 1,
            "license_no": license_no,
            "license_kind": _detect_license_kind(license_no).value,
            "dog_name": dog_name,
            "category": category,
            "class_level": class_level,
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "phone": phone,
            "club_name": club_name,
            "club_no": club_no,
            "existing_dog": existing_dog is not None,
            "already_registered": existing_reg is not None,
        })

    # Eingelesene Daten (bereits normalisiert) für den Import als Hidden Field.
    # JSON statt Roh-CSV: deterministisch, kein erneutes Delimiter-Sniffing und
    # kein Format-/Encoding-Problem beim xlsx-Upload.
    import base64
    payload = json.dumps({"headers": headers, "rows": rows})
    csv_b64 = base64.b64encode(payload.encode("utf-8")).decode()

    return render_template(
        "admin/aoa_import/preview.html",
        event=event,
        previews=previews,
        csv_b64=csv_b64,
        admin_key=_admin_key(),
        col_license=col_license,
        col_dog_name=col_dog_name,
        col_category=col_category,
        col_class=col_class,
        col_first_name=col_first_name,
        col_last_name=col_last_name,
        col_email=col_email,
        col_phone=col_phone,
        col_club=col_club,
        col_bccs_sm=col_bccs_sm,
    )


## ── Stammdaten-Import (nur Dog-Stammdaten, kein Event, keine Registrierung) ────

@aoa_import_bp.get("/admin/aoa-import/stammdaten")
@_require_admin_key
def aoa_import_stammdaten_home():
    return render_template(
        "admin/aoa_import/stammdaten_home.html",
        admin_key=_admin_key(),
    )


@aoa_import_bp.post("/admin/aoa-import/stammdaten/preview")
@_require_admin_key
def aoa_import_stammdaten_preview():
    """CSV/xlsx hochladen und Vorschau der Dog-Stammdaten-Änderungen zeigen.
    Berührt KEINE Registrierung und braucht KEIN Event — reiner DB-Abgleich
    (Name, Rasse, Kategorie, Klasse) für den Lizenz-Bestand."""
    file = request.files.get("csv_file")
    if not file or not file.filename:
        flash("Bitte eine Datei hochladen.", "danger")
        return redirect(url_for("aoa_import.aoa_import_stammdaten_home", key=_admin_key()))

    try:
        rows, headers = _read_upload(file)
    except Exception as e:
        flash(f"Datei konnte nicht gelesen werden: {e}", "danger")
        return redirect(url_for("aoa_import.aoa_import_stammdaten_home", key=_admin_key()))

    cols = _detect_columns(headers)
    col_license = cols["license"]
    col_dog_name = cols["dog_name"]
    col_category = cols["category"]
    col_class = cols["class"]
    col_breed = cols["breed"]
    col_sex = cols["sex"]
    col_chip = cols["chip"]
    col_fapac = cols["fapac"]
    col_shsb = cols["shsb"]
    col_leistungsbuch = cols["leistungsbuch"]

    missing = [n for n, c in [
        ("Lizenz", col_license), ("Hundename", col_dog_name),
        ("Kategorie", col_category), ("Klasse", col_class),
    ] if not c]
    if missing:
        flash(f"Pflichtspalten nicht gefunden: {', '.join(missing)}. "
              f"Gefundene Spalten: {', '.join(headers)}", "danger")
        return redirect(url_for("aoa_import.aoa_import_stammdaten_home", key=_admin_key()))

    previews = []
    for i, row in enumerate(rows):
        license_no = _normalize_license((row.get(col_license) or "").strip())
        if not license_no:
            continue
        dog_name = _unescape((row.get(col_dog_name) or "").strip())
        cat_raw = (row.get(col_category) or "").strip()
        category = CATEGORY_MAP.get(cat_raw.lower(), cat_raw)
        try:
            class_level = int((row.get(col_class) or "").strip())
        except ValueError:
            class_level = None
        breed = _unescape((row.get(col_breed) or "").strip()) if col_breed else ""
        sex = _normalize_sex(row.get(col_sex)) if col_sex else None
        chip = (row.get(col_chip) or "").strip() if col_chip else ""
        fapac = (row.get(col_fapac) or "").strip() if col_fapac else ""
        shsb = (row.get(col_shsb) or "").strip() if col_shsb else ""
        leistungsbuch = (row.get(col_leistungsbuch) or "").strip() if col_leistungsbuch else ""

        dog = Dog.query.filter_by(license_no=license_no).first()
        changes = []
        if not dog:
            changes.append("Neuer Hund wird angelegt")
        else:
            if dog_name and dog.name != dog_name:
                changes.append(f"Name: „{dog.name}“ → „{dog_name}“")
            if breed and dog.breed != breed:
                changes.append(f"Rasse: „{dog.breed or '—'}“ → „{breed}“")
            if category and dog.category != (category[0].upper() if category else None):
                changes.append(f"Kategorie: „{dog.category or '—'}“ → „{category}“")
            if class_level and dog.class_level != class_level:
                changes.append(f"Klasse: „{dog.class_level or '—'}“ → „{class_level}“")
            if sex and not dog.sex:
                changes.append(f"Geschlecht: „—“ → „{sex}“")
            if chip and not dog.microchip:
                changes.append(f"Chip-Nr.: „—“ → „{chip}“")
            if fapac and not dog.fapac_no:
                changes.append(f"FAPAC: „—“ → „{fapac}“")
            if leistungsbuch and not dog.leistungsbuch_no:
                changes.append(f"Leistungsbuch: „—“ → „{leistungsbuch}“")
            if shsb and not dog.shsb:
                changes.append(f"SHSB: „—“ → „{shsb}“")

        previews.append({
            "row_no": i + 1,
            "license_no": license_no,
            "dog_name": dog_name,
            "category": category,
            "class_level": class_level,
            "breed": breed,
            "existing_dog": dog is not None,
            "changes": changes,
        })

    import base64
    payload = json.dumps({"headers": headers, "rows": rows})
    csv_b64 = base64.b64encode(payload.encode("utf-8")).decode()

    return render_template(
        "admin/aoa_import/stammdaten_preview.html",
        previews=previews,
        csv_b64=csv_b64,
        admin_key=_admin_key(),
    )


@aoa_import_bp.post("/admin/aoa-import/stammdaten/execute")
@_require_admin_key
def aoa_import_stammdaten_execute():
    """Führt den reinen Stammdaten-Abgleich durch: legt fehlende Hunde an bzw.
    aktualisiert Name/Rasse/Kategorie/Klasse. Keine Registration, kein Event."""
    import base64

    csv_b64 = request.form.get("csv_b64", "")
    try:
        payload = json.loads(base64.b64decode(csv_b64.encode()).decode("utf-8"))
        rows = payload["rows"]
        headers = payload["headers"]
    except Exception as e:
        flash(f"Import-Daten fehlerhaft: {e}", "danger")
        return redirect(url_for("aoa_import.aoa_import_stammdaten_home", key=_admin_key()))

    cols = _detect_columns(headers)
    col_license = cols["license"]
    col_dog_name = cols["dog_name"]
    col_category = cols["category"]
    col_class = cols["class"]
    col_breed = cols["breed"]
    col_sex = cols["sex"]
    col_chip = cols["chip"]
    col_fapac = cols["fapac"]
    col_shsb = cols["shsb"]
    col_leistungsbuch = cols["leistungsbuch"]

    created = 0
    updated = 0
    errors = []

    for i, row in enumerate(rows):
        try:
            license_no = _normalize_license((row.get(col_license) or "").strip())
            if not license_no:
                continue
            dog_name = _unescape((row.get(col_dog_name) or "").strip())
            cat_raw = (row.get(col_category) or "").strip()
            category = CATEGORY_MAP.get(cat_raw.lower(), cat_raw)
            try:
                class_level = int((row.get(col_class) or "").strip())
            except ValueError:
                class_level = None
            breed = _unescape((row.get(col_breed) or "").strip()) if col_breed else ""
            sex = _normalize_sex(row.get(col_sex)) if col_sex else None
            chip = (row.get(col_chip) or "").strip() if col_chip else ""
            fapac = (row.get(col_fapac) or "").strip() if col_fapac else ""
            shsb = (row.get(col_shsb) or "").strip() if col_shsb else ""
            leistungsbuch = (row.get(col_leistungsbuch) or "").strip() if col_leistungsbuch else ""

            dog = Dog.query.filter_by(license_no=license_no).first()
            if not dog:
                dog = Dog(
                    name=dog_name,
                    license_no=license_no,
                    license_kind=_detect_license_kind(license_no),
                    category=category[0].upper() if category else None,
                    class_level=class_level,
                    breed=breed or None,
                    sex=sex,
                    microchip=chip or None,
                    fapac_no=fapac or None,
                    shsb=shsb or None,
                    leistungsbuch_no=leistungsbuch or None,
                )
                db.session.add(dog)
                created += 1
            else:
                changed = False
                if dog_name and dog.name != dog_name:
                    dog.name = dog_name
                    changed = True
                if sex and not dog.sex:
                    dog.sex = sex
                    changed = True
                if chip and not dog.microchip:
                    dog.microchip = chip
                    changed = True
                if fapac and not dog.fapac_no:
                    dog.fapac_no = fapac
                    changed = True
                if shsb and not dog.shsb:
                    dog.shsb = shsb
                    changed = True
                if leistungsbuch and not dog.leistungsbuch_no:
                    dog.leistungsbuch_no = leistungsbuch
                    changed = True
                if breed and dog.breed != breed:
                    dog.breed = breed
                    changed = True
                cat_code = category[0].upper() if category else None
                if cat_code and dog.category != cat_code:
                    dog.category = cat_code
                    changed = True
                if class_level and dog.class_level != class_level:
                    dog.class_level = class_level
                    changed = True
                if changed:
                    updated += 1
        except Exception as exc:
            errors.append(f"Zeile {i + 2}: {exc}")
            db.session.rollback()
            continue

    db.session.commit()

    if errors:
        for err in errors[:10]:
            flash(err, "warning")
    flash(
        f"Stammdaten-Abgleich abgeschlossen: {created} Hunde neu angelegt, "
        f"{updated} aktualisiert.",
        "success" if not errors else "warning",
    )
    return redirect(url_for("aoa_import.aoa_import_stammdaten_home", key=_admin_key()))


## ── AOA-Vergleicher (Re-Import-Diff) ──────────────────────────────────────────
#
# Während eines laufenden Turnier-Wochenendes exportiert der Veranstalter aus
# SportyDog laufend eine aktualisierte Startliste. Dieser Abgleich liest eine
# solche Datei erneut ein und zeigt die Differenz zur bereits importierten
# Anmeldeliste in drei Eimern:
#   • NEU         – in der Datei, aber noch nicht angemeldet → Anmeldung anlegen
#                   (+ Startnummer angehängt, bestehende Nummern bleiben unberührt)
#   • WEGGEFALLEN – angemeldet, aber nicht mehr in der Datei → Abmeldung
#                   (status=CANCELLED, keine E-Mail — wie registration_reject)
#   • GEÄNDERT    – in beidem, aber Kategorie/Klasse weicht ab → optional anwenden
# Matching-Schlüssel ist die (normalisierte) Lizenznummer, konsistent mit dem
# Import: ein Hund ist über die Lizenz eindeutig, 1 Hund = 1 Anmeldung je Event.


def _extract_record(row: dict, cols: dict) -> dict | None:
    """Normalisiert eine Datei-Zeile zu einem Vergleichs-Record. Gibt None
    zurück, wenn keine Lizenznummer vorhanden ist (Leerzeile)."""
    license_no = _normalize_license((row.get(cols["license"]) or "").strip())
    if not license_no:
        return None
    cat_raw = (row.get(cols["category"]) or "").strip()
    category = CATEGORY_MAP.get(cat_raw.lower(), cat_raw)
    try:
        class_level = int((row.get(cols["class"]) or "").strip())
    except ValueError:
        class_level = 1

    def _col(key):
        c = cols.get(key)
        return (row.get(c) or "").strip() if c else ""

    club_no = _col("club_no")
    if club_no == "0":
        club_no = ""
    club_name_raw = _unescape(_col("club"))
    return {
        "license_no": license_no,
        "dog_name": _unescape(_col("dog_name")),
        "category": category,
        "class_level": class_level,
        "first_name": _unescape(_col("first_name")),
        "last_name": _unescape(_col("last_name")),
        "email": _col("email"),
        "phone": _col("phone"),
        "club_value": club_no or club_name_raw,
        "breed": _unescape(_col("breed")),
        "sex": _normalize_sex(_col("sex")) if cols.get("sex") else None,
        "microchip": _col("chip"),
        "fapac_no": _col("fapac"),
        "shsb": _col("shsb"),
        "leistungsbuch_no": _col("leistungsbuch"),
        "bccs_sm": _col("bccs_sm"),  # Flag: 1 = SM-Anmeldung
    }


def _existing_regs_by_license(event_id: int) -> dict:
    """Aktive (nicht abgemeldete) Anmeldungen des Events, indiziert nach der
    Lizenznummer des Hundes."""
    regs = (
        Registration.query.filter(
            Registration.event_id == event_id,
            Registration.status != RegistrationStatus.CANCELLED,
        )
        .join(Dog, Registration.dog_id == Dog.id)
        .all()
    )
    by_license: dict = {}
    for reg in regs:
        if reg.dog and reg.dog.license_no:
            by_license[reg.dog.license_no] = reg
    return by_license


def _build_diff(rows: list[dict], cols: dict, event_id: int) -> dict:
    """Baut die Differenz zwischen Datei und DB. Liefert vier Listen:
    new / dropped / changed / unchanged (alle für die Vorschau serialisierbar)."""
    file_records: dict = {}
    for row in rows:
        rec = _extract_record(row, cols)
        if rec:
            file_records[rec["license_no"]] = rec  # letzte Zeile gewinnt bei Dubletten

    existing = _existing_regs_by_license(event_id)
    event = db.session.get(Event, event_id) if event_id else None
    applicable = set(_sm_flags_for_event(event))
    smq_present = cols.get("bccs_sm") is not None

    new, changed, unchanged = [], [], []
    for lic, rec in file_records.items():
        reg = existing.get(lic)
        if reg is None:
            new.append(rec)
            continue
        diffs = []
        if reg.category_code != rec["category"]:
            diffs.append(("Kategorie", reg.category_code or "—", rec["category"] or "—"))
        if reg.class_level != rec["class_level"]:
            diffs.append(("Klasse", reg.class_level or "—", rec["class_level"]))
        if smq_present:
            new_sm = _parse_bccs_sm(rec.get("bccs_sm"))
            cls = reg.verified_class_level or reg.class_level
            for attr in _ALL_SM_FLAGS:
                want = _expected_sm_flag(attr, new_sm, applicable, cls)
                if bool(getattr(reg, attr)) != want:
                    diffs.append((_SM_FLAG_LABELS[attr],
                                  "ja" if getattr(reg, attr) else "nein",
                                  "ja" if want else "nein"))
        entry = {
            "license_no": lic,
            "dog_name": reg.dog.name if reg.dog else rec["dog_name"],
            "reg_id": reg.id,
            "start_number": reg.start_number,
            "category_code": reg.category_code,
            "class_level": reg.class_level,
            "rec": rec,
            "diffs": diffs,
        }
        (changed if diffs else unchanged).append(entry)

    dropped = []
    for lic, reg in existing.items():
        if lic not in file_records:
            dropped.append({
                "license_no": lic,
                "dog_name": reg.dog.name if reg.dog else "?",
                "reg_id": reg.id,
                "start_number": reg.start_number,
                "category_code": reg.category_code,
                "class_level": reg.class_level,
                "handler": (f"{reg.handler.first_name} {reg.handler.last_name}".strip()
                            if reg.handler else ""),
            })

    return {"new": new, "dropped": dropped, "changed": changed, "unchanged": unchanged}


@aoa_import_bp.post("/admin/aoa-import/compare/preview")
@_require_admin_key
def aoa_compare_preview():
    """Re-Import-Datei einlesen und Differenz zur Anmeldeliste zeigen."""
    event_id = request.form.get("event_id", type=int)
    event = db.session.get(Event, event_id) if event_id else None
    if not event:
        flash("Bitte ein gültiges Event auswählen.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    file = request.files.get("csv_file")
    if not file or not file.filename:
        flash("Bitte eine Datei hochladen.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    try:
        rows, headers = _read_upload(file)
    except Exception as e:
        flash(f"Datei konnte nicht gelesen werden: {e}", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    cols = _detect_columns(headers)
    missing = [n for n, c in [
        ("Lizenz", cols["license"]), ("Hundename", cols["dog_name"]),
        ("Kategorie", cols["category"]), ("Klasse", cols["class"]),
    ] if not c]
    if missing:
        flash(f"Pflichtspalten nicht gefunden: {', '.join(missing)}. "
              f"Gefundene Spalten: {', '.join(headers)}", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    diff = _build_diff(rows, cols, event_id)

    import base64
    payload = json.dumps({"headers": headers, "rows": rows})
    csv_b64 = base64.b64encode(payload.encode("utf-8")).decode()

    return render_template(
        "admin/aoa_import/compare_preview.html",
        event=event,
        diff=diff,
        csv_b64=csv_b64,
        admin_key=_admin_key(),
    )


def _next_start_number(event, category_code: str, class_level: int) -> int | None:
    """Startnummer für einen Nachzügler: an das bestehende Band angehängt, damit
    bereits vergebene/gedruckte Nummern unberührt bleiben. Solange für das Event
    noch keine Startnummern vergeben wurden → None (der Veranstalter lässt sie
    regulär als Ganzes erzeugen).

    WICHTIG (Bug-Fix): Bei ``per_category`` (X0XX-Schema, z.B. Tunnellauf) werden
    die Nummern KLASSENÜBERGREIFEND pro Kategorie vergeben. Das Band ist dann die
    ganze Kategorie — nicht (Kat, Klasse). Früher wurde ``max()`` nur über die
    eine Klasse genommen → max+1 kollidierte mit einer anderen Klasse derselben
    Kategorie (2× dieselbe Startnummer). Zusätzlich wird das Ergebnis jetzt gegen
    ALLE im Event belegten Nummern geprüft (immer eindeutig)."""
    import json as _j
    if event.start_numbers_generated_at is None:
        return None

    per_category = (event.start_numbers_rule_set or "").strip().lower() == "per_category"

    rows = db.session.query(
        Registration.start_number,
        Registration.category_code,
        Registration.class_level,
    ).filter(
        Registration.event_id == event.id,
        Registration.start_number.isnot(None),
        Registration.status != RegistrationStatus.CANCELLED,
    ).all()
    all_used = {r.start_number for r in rows}

    if per_category:
        band = [r.start_number for r in rows if r.category_code == category_code]
    else:
        band = [r.start_number for r in rows
                if r.category_code == category_code and r.class_level == class_level]

    # Schema-Basis (wie die Hauptvergabe): per_category = X0XX-Kategorie-Basis.
    try:
        schema = {k: int(v) for k, v in
                  (_j.loads(event.startnumber_schema) if event.startnumber_schema else {}).items()}
    except Exception:
        schema = {}
    if per_category:
        cat_base = schema.get(f"{category_code}-1")
        base_nr = (cat_base // 1000) * 1000 + 1 if cat_base is not None else None
    else:
        base_nr = schema.get(f"{category_code}-{class_level}")

    if band:
        candidate = max(band) + 1
    elif base_nr is not None:
        candidate = base_nr
    else:
        return None

    # Eindeutigkeit über das GANZE Event sicherstellen.
    while candidate in all_used:
        candidate += 1
    return candidate


def _create_registration_from_record(event, rec: dict, smq_present=True):
    """Legt Hund/Person/Verknüpfung/Anmeldung aus einem Record an (gleiche
    Logik wie aoa_import_execute, auf eine neue Anmeldung reduziert)."""
    event_id = event.id
    dog = Dog.query.filter_by(license_no=rec["license_no"]).first()
    if not dog:
        dog = Dog(
            name=rec["dog_name"],
            license_no=rec["license_no"],
            license_kind=_detect_license_kind(rec["license_no"]),
            category=rec["category"][0].upper() if rec["category"] else None,
            class_level=rec["class_level"],
            breed=rec["breed"] or None,
            sex=rec.get("sex"),
            microchip=rec.get("microchip") or None,
            fapac_no=rec.get("fapac_no") or None,
            shsb=rec.get("shsb") or None,
            leistungsbuch_no=rec.get("leistungsbuch_no") or None,
        )
        db.session.add(dog)
        db.session.flush()
    else:
        if rec["dog_name"] and dog.name != rec["dog_name"]:
            dog.name = rec["dog_name"]
        if rec["breed"] and dog.breed != rec["breed"]:
            dog.breed = rec["breed"]
        # Geschlecht/Chip/FAPAC/SHSB/Leistungsbuch nur nachtragen, wenn noch leer
        # (manuelle Pflege gewinnt).
        if rec.get("sex") and not dog.sex:
            dog.sex = rec["sex"]
        if rec.get("microchip") and not dog.microchip:
            dog.microchip = rec["microchip"]
        if rec.get("fapac_no") and not dog.fapac_no:
            dog.fapac_no = rec["fapac_no"]
        if rec.get("shsb") and not dog.shsb:
            dog.shsb = rec["shsb"]
        if rec.get("leistungsbuch_no") and not dog.leistungsbuch_no:
            dog.leistungsbuch_no = rec["leistungsbuch_no"]

    person = None
    first_name, last_name = rec["first_name"], rec["last_name"]
    email, phone = rec["email"] or None, rec["phone"] or None
    if first_name or last_name:
        if first_name and last_name:
            person = Person.query.filter_by(
                first_name=first_name, last_name=last_name).first()
        if not person and email:
            candidate = Person.query.filter_by(email=email).first()
            if candidate and \
               (not first_name or candidate.first_name == first_name) and \
               (not last_name or candidate.last_name == last_name):
                person = candidate
        if person:
            if email and not person.email:
                person.email = email
            if phone and not person.phone:
                person.phone = phone
        if not person:
            person = Person(first_name=first_name, last_name=last_name,
                            email=email, phone=phone)
            db.session.add(person)
            db.session.flush()
        if person:
            exists_owner = DogOwner.query.filter_by(
                dog_id=dog.id, person_id=person.id).first()
            if not exists_owner:
                db.session.add(DogOwner(dog_id=dog.id, person_id=person.id,
                                        role=DogOwnerRole.HANDLER))

    # Falls es (z.B. nach einer früheren Abmeldung) schon eine CANCELLED-Zeile
    # für diesen Hund gibt, diese reaktivieren statt eine zweite anzulegen.
    reg = Registration.query.filter_by(event_id=event_id, dog_id=dog.id).first()
    if reg is None:
        reg = Registration(event_id=event_id, dog_id=dog.id)
        db.session.add(reg)
    reg.handler_id = person.id if person else reg.handler_id
    reg.category_code = rec["category"]
    reg.class_level = rec["class_level"]
    reg.status = RegistrationStatus.CONFIRMED
    reg.tka_event_check_status = TkaEventCheckStatus.PENDING
    if rec["club_value"]:
        reg.club_name = rec["club_value"]
    # SM-Quali-Flag(s) je nach Event-Typ (auch beim Re-Import aktualisieren).
    _apply_sm_flags(reg, event, rec.get("bccs_sm"), smq_present)
    db.session.flush()
    return reg


@aoa_import_bp.post("/admin/aoa-import/compare/execute")
@_require_admin_key
def aoa_compare_execute():
    """Wendet die ausgewählten Diff-Aktionen an: neue Anmeldungen anlegen,
    weggefallene abmelden, Kategorie/Klasse-Änderungen übernehmen."""
    import base64

    event_id = request.form.get("event_id", type=int)
    event = db.session.get(Event, event_id) if event_id else None
    if not event:
        flash("Event nicht gefunden.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    try:
        payload = json.loads(base64.b64decode(request.form.get("csv_b64", "").encode()).decode("utf-8"))
        rows, headers = payload["rows"], payload["headers"]
    except Exception as e:
        flash(f"Abgleich-Daten fehlerhaft: {e}", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    cols = _detect_columns(headers)
    smq_present = cols.get("bccs_sm") is not None
    diff = _build_diff(rows, cols, event_id)

    create_set = set(request.form.getlist("create_license"))
    cancel_set = set(request.form.getlist("cancel_license"))
    change_set = set(request.form.getlist("change_license"))

    created = cancelled = changed = 0
    errors = []

    # Neue Anmeldungen
    new_by_lic = {r["license_no"]: r for r in diff["new"]}
    for lic in create_set:
        rec = new_by_lic.get(lic)
        if not rec:
            continue
        try:
            reg = _create_registration_from_record(event, rec, smq_present)
            reg.start_number = _next_start_number(event, rec["category"], rec["class_level"])
            created += 1
        except Exception as exc:
            errors.append(f"Neu {lic}: {exc}")
            db.session.rollback()

    # Abmeldungen (weggefallen)
    dropped_ids = {d["license_no"]: d["reg_id"] for d in diff["dropped"]}
    for lic in cancel_set:
        reg_id = dropped_ids.get(lic)
        if not reg_id:
            continue
        reg = db.session.get(Registration, reg_id)
        if reg and reg.status != RegistrationStatus.CANCELLED:
            reg.status = RegistrationStatus.CANCELLED
            cancelled += 1

    # Kategorie/Klasse-Änderungen
    changed_by_lic = {c["license_no"]: c for c in diff["changed"]}
    for lic in change_set:
        entry = changed_by_lic.get(lic)
        if not entry:
            continue
        reg = db.session.get(Registration, entry["reg_id"])
        if reg:
            reg.category_code = entry["rec"]["category"]
            reg.class_level = entry["rec"]["class_level"]
            _apply_sm_flags(reg, event, entry["rec"].get("bccs_sm"), smq_present)
            changed += 1

    db.session.commit()

    if errors:
        for err in errors[:10]:
            flash(err, "warning")
    msg = (f"Abgleich angewendet: {created} neu angelegt, "
           f"{cancelled} abgemeldet, {changed} Kat/Klasse geändert.")
    if (created or changed) and event.start_numbers_generated_at is not None:
        msg += " Bei Kat/Klasse-Änderungen ggf. Startnummern/Startlisten prüfen."
    flash(msg, "success" if not errors else "warning")
    return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))


@aoa_import_bp.post("/admin/aoa-import/execute")
@_require_admin_key
def aoa_import_execute():
    """Führt den eigentlichen Import durch."""
    import base64

    event_id = request.form.get("event_id", type=int)
    csv_b64 = request.form.get("csv_b64", "")
    skip_existing = bool(request.form.get("skip_existing"))

    event = db.session.get(Event, event_id)
    if not event:
        flash("Event nicht gefunden.", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    try:
        payload = json.loads(base64.b64decode(csv_b64.encode()).decode("utf-8"))
        rows = payload["rows"]
        headers = payload["headers"]
    except Exception as e:
        flash(f"Import-Daten fehlerhaft: {e}", "danger")
        return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

    cols = _detect_columns(headers)
    col_license = cols["license"]
    col_dog_name = cols["dog_name"]
    col_category = cols["category"]
    col_class = cols["class"]
    col_first_name = cols["first_name"]
    col_last_name = cols["last_name"]
    col_email = cols["email"]
    col_phone = cols["phone"]
    col_phone2 = cols["phone2"]
    col_club = cols["club"]
    col_club_no = cols["club_no"]
    col_breed = cols["breed"]
    col_sex = cols["sex"]
    col_chip = cols["chip"]
    col_fapac = cols["fapac"]
    col_shsb = cols["shsb"]
    col_leistungsbuch = cols["leistungsbuch"]
    col_bccs_sm = cols["bccs_sm"]
    smq_present = col_bccs_sm is not None   # SMQ-Spalte im File vorhanden?

    created = 0
    skipped = 0
    errors = []

    for i, row in enumerate(rows):
        license_no = _normalize_license((row.get(col_license) or "").strip())
        if not license_no:
            continue

        dog_name = _unescape((row.get(col_dog_name) or "").strip())
        cat_raw = (row.get(col_category) or "").strip()
        category = CATEGORY_MAP.get(cat_raw.lower(), cat_raw)
        try:
            class_level = int((row.get(col_class) or "").strip())
        except ValueError:
            class_level = 1

        first_name = _unescape((row.get(col_first_name) or "").strip()) if col_first_name else ""
        last_name = _unescape((row.get(col_last_name) or "").strip()) if col_last_name else ""
        email = (row.get(col_email) or "").strip() if col_email else None
        phone = ((row.get(col_phone) or "").strip() if col_phone else "") \
            or ((row.get(col_phone2) or "").strip() if col_phone2 else "") or None
        sex = _normalize_sex(row.get(col_sex)) if col_sex else None
        chip = (row.get(col_chip) or "").strip() if col_chip else ""
        # Vereinsnummer bevorzugt (für TKAMO-Lizenzcheck-Export benötigt),
        # sonst Klartext-Vereinsname als Fallback. "0" = Ausland/kein CH-Verein,
        # dann lieber den Klartext-Namen (z.B. "--- AUSLAND ---") behalten.
        club_no = (row.get(col_club_no) or "").strip() if col_club_no else ""
        if club_no == "0":
            club_no = ""
        club_name_raw = _unescape((row.get(col_club) or "").strip()) if col_club else ""
        club_value = club_no or club_name_raw
        breed = _unescape((row.get(col_breed) or "").strip()) if col_breed else ""
        fapac = (row.get(col_fapac) or "").strip() if col_fapac else ""
        shsb = (row.get(col_shsb) or "").strip() if col_shsb else ""
        leistungsbuch = (row.get(col_leistungsbuch) or "").strip() if col_leistungsbuch else ""

        try:
            # 1. Hund finden oder anlegen
            dog = Dog.query.filter_by(license_no=license_no).first()
            if not dog:
                dog = Dog(
                    name=dog_name,
                    license_no=license_no,
                    license_kind=_detect_license_kind(license_no),
                    category=category[0].upper() if category else None,  # L/I/M/S
                    class_level=class_level,
                    breed=breed or None,
                    sex=sex,
                    microchip=chip or None,
                    fapac_no=fapac or None,
                    shsb=shsb or None,
                    leistungsbuch_no=leistungsbuch or None,
                )
                db.session.add(dog)
                db.session.flush()
            else:
                # Dedup per Lizenz: Name/Rasse auf die maßgebliche Startliste
                # aktualisieren, sonst bleiben veraltete Seed-/Platzhalterdaten stehen.
                if dog_name and dog.name != dog_name:
                    dog.name = dog_name
                if breed and dog.breed != breed:
                    dog.breed = breed
                # Geschlecht/Chip/FAPAC/SHSB/Leistungsbuch nur nachtragen, wenn noch leer
                # (manuelle Pflege gewinnt).
                if sex and not dog.sex:
                    dog.sex = sex
                if chip and not dog.microchip:
                    dog.microchip = chip
                if fapac and not dog.fapac_no:
                    dog.fapac_no = fapac
                if shsb and not dog.shsb:
                    dog.shsb = shsb
                if leistungsbuch and not dog.leistungsbuch_no:
                    dog.leistungsbuch_no = leistungsbuch

            # 2. Person (Hundeführer) finden oder anlegen
            person = None
            if first_name or last_name:
                # Name hat Vorrang vor E-Mail: Familienmitglieder (Ehepaar,
                # Eltern+Kind) teilen sich oft eine Kontakt-E-Mail in der
                # Startliste. Würde man zuerst per E-Mail matchen, landen
                # verschiedene Personen fälschlich auf demselben Handler
                # (Prod-Befund Event 9/16: Océane + Pascal Mauroux, beide
                # kudelski.irene@bluewin.ch → 7 Meldungen auf 1 Handler statt
                # 2 getrennte Personen — verfälscht auch die Startnummern-
                # Lückenberechnung, siehe event_assign_startnumbers).
                if first_name and last_name:
                    person = Person.query.filter_by(
                        first_name=first_name, last_name=last_name
                    ).first()
                if not person and email:
                    # E-Mail nur als Fallback – und nur übernehmen, wenn der
                    # gespeicherte Name nicht widerspricht (keine blinde
                    # Zusammenführung verschiedener Personen).
                    candidate = Person.query.filter_by(email=email).first()
                    if candidate and \
                       (not first_name or candidate.first_name == first_name) and \
                       (not last_name or candidate.last_name == last_name):
                        person = candidate
                # Kontaktdaten auf einem bereits existierenden (meist per Name
                # gematchten) Handler nachtragen, wenn dort noch leer — sonst
                # fehlt die E-Mail im TKAMO-Lizenzcheck-Export, weil die Person
                # in einem früheren Import/Seed ohne E-Mail angelegt wurde
                # (analog zum Dog-Namens-/Rasse-Refresh oben). Bestehende Werte
                # werden NICHT überschrieben (keine blinde Familien-E-Mail-Übernahme).
                if person:
                    if email and not person.email:
                        person.email = email
                    if phone and not person.phone:
                        person.phone = phone
                if not person:
                    person = Person(
                        first_name=first_name,
                        last_name=last_name,
                        email=email or None,
                        phone=phone or None,
                    )
                    db.session.add(person)
                    db.session.flush()

                # DogOwner-Verknüpfung wenn noch nicht vorhanden
                if person:
                    exists_owner = DogOwner.query.filter_by(
                        dog_id=dog.id, person_id=person.id
                    ).first()
                    if not exists_owner:
                        db.session.add(DogOwner(
                            dog_id=dog.id,
                            person_id=person.id,
                            role=DogOwnerRole.HANDLER,
                        ))

            # 3. Bereits registriert?
            existing_reg = Registration.query.filter_by(
                event_id=event_id, dog_id=dog.id
            ).first()
            if existing_reg:
                if skip_existing:
                    skipped += 1
                    continue
                # Bestehende Registrierung aktualisieren
                existing_reg.status = RegistrationStatus.CONFIRMED
                existing_reg.category_code = category
                existing_reg.class_level = class_level
                existing_reg.handler_id = person.id if person else existing_reg.handler_id
                if club_value:
                    existing_reg.club_name = club_value
                _apply_sm_flags(existing_reg, event, row.get(col_bccs_sm), smq_present)
                created += 1
                continue

            # 4. Neue Registrierung anlegen
            reg = Registration(
                event_id=event_id,
                dog_id=dog.id,
                handler_id=person.id if person else None,
                category_code=category,
                class_level=class_level,
                status=RegistrationStatus.CONFIRMED,
                tka_event_check_status=TkaEventCheckStatus.PENDING,
                club_name=club_value or None,
            )
            _apply_sm_flags(reg, event, row.get(col_bccs_sm), smq_present)
            db.session.add(reg)
            created += 1

        except Exception as exc:
            errors.append(f"Zeile {i + 2}: {exc}")
            db.session.rollback()
            continue

    db.session.commit()

    if errors:
        for err in errors[:10]:
            flash(err, "warning")
    flash(
        f"Import abgeschlossen: {created} Registrierungen erstellt/aktualisiert, "
        f"{skipped} übersprungen.",
        "success" if not errors else "warning",
    )
    return redirect(url_for("aoa_import.aoa_import_home", key=_admin_key()))

import enum
import re
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, event
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import validates
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin

from .extensions import db


class LicenseKind(enum.Enum):
    CH = "CH"
    FOREIGN = "FOREIGN"


class DogOwnerRole(enum.Enum):
    OWNER = "OWNER"
    CO_OWNER = "CO_OWNER"
    HANDLER = "HANDLER"


class AuthorizationStatus(enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RegistrationStatus(enum.Enum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"
    # Warteliste (Überbuchung / Zuteilung nach Anmeldeschluss): angemeldet, aber
    # (noch) kein Startplatz. Zahlungsinfo folgt erst bei Zuteilung durch den
    # Veranstalter. Siehe ConfirmationPolicy.AFTER_DEADLINE.
    WAITLIST = "WAITLIST"


class TkaMasterStatus(enum.Enum):
    PENDING = "PENDING"
    IN_EXPORT = "IN_EXPORT"
    OK = "OK"
    ISSUE = "ISSUE"
    NOT_REQUIRED = "NOT_REQUIRED"


class TkaExportType(enum.Enum):
    MASTER_CHECK = "MASTER_CHECK"
    EVENT_CHECK = "EVENT_CHECK"


class TkaFindingKind(enum.Enum):
    CLASS_OR_CATEGORY_MISMATCH = "CLASS_OR_CATEGORY_MISMATCH"
    LICENSE_UNKNOWN = "LICENSE_UNKNOWN"
    LICENSE_INVALID = "LICENSE_INVALID"
    UNKNOWN_FORMAT = "UNKNOWN_FORMAT"


class TkaEventCheckStatus(enum.Enum):
    PENDING = "PENDING"
    IN_EXPORT = "IN_EXPORT"
    OK = "OK"
    ISSUE = "ISSUE"
    CLASS_CHANGED = "CLASS_CHANGED"
    AUTO_OK = "AUTO_OK"


class TkaIssueType(enum.Enum):
    DATA_MISMATCH = "DATA_MISMATCH"
    LICENSE_UNKNOWN = "LICENSE_UNKNOWN"
    LICENSE_INVALID = "LICENSE_INVALID"
    PARSER_UNKNOWN_FORMAT = "PARSER_UNKNOWN_FORMAT"


class BillingMode(enum.Enum):
    PORTAL = "PORTAL"
    ORGANIZER = "ORGANIZER"


class ConfirmationPolicy(enum.Enum):
    """Regel, wann eine Anmeldung als bestätigter Startplatz zählt.

    AUTO           = Startplatz gilt sofort mit der Anmeldung als bestätigt.
    ON_PAYMENT     = Startplatz gilt erst als bestätigt, wenn der Veranstalter den
                     Zahlungseingang erfasst hat.
    AFTER_DEADLINE = Zuteilung + Zahlungsinfo erst NACH Anmeldeschluss: bis dahin
                     nur Eingangsbestätigung OHNE QR; Überbuchung → Warteliste;
                     der Veranstalter wählt die Starter, dann geht die QR-/Zahlungs-
                     mail an die Bestätigten. (Aktive Zuteilungs-/Warteliste-Mechanik
                     folgt mit dem Self-Service-Gate — s. project_registration_waitlist_overbooking.)

    Massgeblich ist die Veranstalter-Voreinstellung (`Organiser.default_confirmation_policy`);
    ein Event kann sie via `Event.confirmation_policy` übersteuern (NULL = erben).
    """
    AUTO = "AUTO"
    ON_PAYMENT = "ON_PAYMENT"
    AFTER_DEADLINE = "AFTER_DEADLINE"


class WmQualiStatus(enum.Enum):
    QUALIFIED = "QUALIFIED"
    RESERVE = "RESERVE"
    WITHDRAWN = "WITHDRAWN"
    REVOKED = "REVOKED"


class WmQualiValidationStatus(enum.Enum):
    OK = "OK"
    FLAGGED = "FLAGGED"
    APPROVED = "APPROVED"
    MANUALLY_MODIFIED = "MANUALLY_MODIFIED"


# ---------------------------------------------------------------------------
# Verein
# ---------------------------------------------------------------------------

class Club(db.Model):
    """SKG-Verein. vereinsnummer ist die offizielle SKG-Nummer."""
    __tablename__ = "clubs"

    id = db.Column(db.Integer, primary_key=True)
    vereinsnummer = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(255), nullable=True)
    phone = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    users = db.relationship("User", back_populates="club")
    organisers = db.relationship("Organiser", back_populates="club", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Club {self.vereinsnummer} {self.name}>"


# ---------------------------------------------------------------------------
# Veranstalter (Organiser)
# ---------------------------------------------------------------------------

class Organiser(db.Model):
    """
    Veranstalter: ein Team/eine Sektion innerhalb eines Vereins (Club).
    Ein Club kann mehrere unabhängige Veranstalter haben (z.B. Aarentaler: Summits + Swissdog Arena).
    Jeder Veranstalter kann separate Bexio-Kundennummer haben (für Rechnungen).
    """
    __tablename__ = "organisers"
    __table_args__ = (
        db.UniqueConstraint("club_id", "slug", name="uq_organiser_club_slug"),
    )

    id = db.Column(db.Integer, primary_key=True)
    club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=False)
    name = db.Column(db.String(255), nullable=False)  # z.B. "Summits", "Swissdog Arena"
    slug = db.Column(db.String(100), nullable=False)  # URL-safe identifier
    bexio_customer_id = db.Column(db.Integer, nullable=True)  # Bexio-Kundennummer für Rechnungen
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    # Standard-Bestätigungs-Policy dieses Veranstalters (wird bei neuen Events
    # vorausgefüllt; pro Event übersteuerbar). Massgebliche Einstellung (Chris 2026-12-27).
    default_confirmation_policy = db.Column(
        db.Enum(ConfirmationPolicy, name="confirmation_policy"),
        default=ConfirmationPolicy.AUTO,
        nullable=False,
    )
    # Standard-Zahlungsfrist (Tage ab Zuteilung) dieses Veranstalters; wird bei
    # neuen Events geerbt, pro Event übersteuerbar (analog default_confirmation_policy).
    # Nur bei AFTER_DEADLINE relevant. Siehe Event.effective_payment_deadline_days.
    default_payment_deadline_days = db.Column(db.Integer, default=7, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    notes = db.Column(db.Text, nullable=True)

    # Bankangaben für den Swiss-QR-Zahlcode in der Bestätigungsmail (Phase 1, ohne
    # QR-IBAN → Referenztyp NON, unstrukturierter Verwendungszweck). Kombinierte
    # Adresse ("K"): Strasse+Nr. als eine Zeile, PLZ+Ort separat für die Anzeige.
    payment_iban = db.Column(db.String(34), nullable=True)
    payment_creditor_name = db.Column(db.String(70), nullable=True)
    payment_creditor_address = db.Column(db.String(70), nullable=True)  # Strasse + Nr.
    payment_creditor_postal_code = db.Column(db.String(16), nullable=True)
    payment_creditor_city = db.Column(db.String(35), nullable=True)
    payment_creditor_country = db.Column(db.String(2), nullable=True, default="CH")

    club = db.relationship("Club", back_populates="organisers")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    events = db.relationship("Event", back_populates="organiser", foreign_keys="Event.organiser_id")
    event_templates = db.relationship("EventTemplate", back_populates="organiser", foreign_keys="EventTemplate.organiser_id")

    @property
    def has_payment_qr(self):
        """True, wenn genügend Bankangaben für einen Swiss-QR-Code vorhanden sind.
        Minimal nötig (kombinierte Adresse): IBAN, Kontoinhaber, PLZ und Ort."""
        return bool(
            (self.payment_iban or "").strip()
            and (self.payment_creditor_name or "").strip()
            and (self.payment_creditor_postal_code or "").strip()
            and (self.payment_creditor_city or "").strip()
        )

    def __repr__(self):
        return f"<Organiser {self.id} {self.name} (Club {self.club_id})>"


# ---------------------------------------------------------------------------
# Benutzer (Portal-Login)
# ---------------------------------------------------------------------------

class User(UserMixin, db.Model):
    """
    Portal-Benutzer.
    role: 'club_admin' = Vereins-Admin, 'handler' = Hundeführer, None = allgemein
    """
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    role = db.Column(db.String(20), nullable=True)        # club_admin / handler
    first_name = db.Column(db.String(100), nullable=True)
    last_name = db.Column(db.String(100), nullable=True)
    club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    club = db.relationship("Club", back_populates="users")

    person_id = db.Column(db.Integer, db.ForeignKey("people.id"), nullable=True)
    person = db.relationship("Person", foreign_keys=[person_id])
    # Weitere Laeufer, die dieses Konto verwaltet (Person.account_user_id).
    managed_persons = db.relationship(
        "Person",
        foreign_keys="Person.account_user_id",
        backref="account_user",
    )

    @property
    def handlers(self):
        """Alle Laeufer/Hundefuehrer dieses Kontos (eigene Person zuerst, dann
        weitere verwaltete Personen) — ohne Duplikate."""
        result = []
        seen = set()
        candidates = ([self.person] if self.person else []) + list(self.managed_persons or [])
        for p in candidates:
            if p and p.id not in seen:
                seen.add(p.id)
                result.append(p)
        return result

    @property
    def handler_ids(self):
        return [p.id for p in self.handlers]

    @property
    def dogs(self):
        result = []
        seen = set()
        for person in self.handlers:
            for owner in person.owners:
                if owner.dog_id not in seen:
                    seen.add(owner.dog_id)
                    result.append(owner.dog)
        return result

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash or "", password)

    @property
    def full_name(self):
        if self.first_name or self.last_name:
            return f"{self.first_name or ''} {self.last_name or ''}".strip()
        return self.email

    @property
    def is_superadmin(self):
        return self.role == "superadmin"

    @property
    def is_club_admin(self):
        return self.role in ("club_admin", "superadmin")

    @property
    def can_manage_club(self):
        """True wenn der User Turniere verwalten darf (club_admin oder superadmin)."""
        return self.role in ("club_admin", "superadmin")

    @property
    def is_handler_role(self):
        return self.role == "handler"


class Person(db.Model):
    __tablename__ = "people"

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255))
    phone = db.Column(db.String(50))
    external_id = db.Column(db.String(64), unique=True)
    # Konto (User), das diesen Laeufer verwaltet. Ein Account kann mehrere
    # Laeufer/Hundefuehrer fuehren (Familie/Fahrgemeinschaft, gleiche Mail) —
    # die eigene Person des Accounts hat dies ebenfalls gesetzt. NULL = Person
    # ohne Portal-Account (z.B. aus AOA-Import).
    # use_alter: users.person_id ↔ people.account_user_id bilden einen FK-Zyklus;
    # das markiert diese Kante als bekannt, damit create_all/drop_all sortieren kann.
    account_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", use_alter=True, name="fk_people_account_user_id"),
        nullable=True,
    )
    # Verein des Laeufers (pro Laeufer waehlbar, nicht pro Hund). Wird bei der
    # Anmeldung in Registration.club_name (= SKG-Vereinsnummer) uebernommen.
    club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=True)
    club = db.relationship("Club")
    # Franz. Zusatzangaben des Laeufers (nur fuer FR-Teilnehmer, CNEAC-Formular):
    # Laeuferlizenz (N° licence), franz. Verein (Club), franz. Regionalverband (Régionale).
    fr_license_no = db.Column(db.String(50))
    fr_club = db.Column(db.String(120))
    fr_regionale = db.Column(db.String(120))
    # Adresse + Nationalität (SW-Guide M-03 → Tierschutz-Teilnehmerliste M-10).
    # nationality = IOC-Code (siehe app/ioc_codes.py), nicht ISO. Alle optional,
    # damit bestehende Profile ohne Pflicht-Nachtrag gespeichert werden können.
    street = db.Column(db.String(160))
    postal_code = db.Column(db.String(20))
    city = db.Column(db.String(120))
    nationality = db.Column(db.String(3))
    # Newsletter-Double-Opt-in (Brevo-Anbindung, koordiniert mit AdminPortal).
    # Spalten existieren bereits in der geteilten DB (vom AdminPortal per ALTER
    # angelegt) → hier nur gemappt. consent = Opt-in gesetzt; consent_at = Nachweis-
    # Zeitpunkt; doi_confirmed = per Bestätigungslink verifiziert. Der AdminPortal-
    # Sync überträgt nur, wenn consent=1 UND doi_confirmed=1; Abmeldung setzt der
    # Brevo-Webhook (AdminPortal) auf consent=0 zurück.
    newsletter_consent = db.Column(db.Boolean, default=False, nullable=False)
    newsletter_consent_at = db.Column(db.DateTime, nullable=True)
    newsletter_doi_confirmed = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    owners = db.relationship("DogOwner", back_populates="person")
    newsletter_subscriptions = db.relationship(
        "NewsletterSubscription", back_populates="person",
        cascade="all, delete-orphan")


class NewsletterSubscription(db.Model):
    """Ein themenbezogenes Newsletter-Abo einer Person.

    Ersetzt den früheren einzelnen globalen ``newsletter_consent``-Schalter durch
    feingranulare Abos. ``topic_type`` ist bewusst generisch erweiterbar:
      - ``"organiser"`` → ``topic_ref`` = Organiser-ID (als String)
      - ``"location"``  → ``topic_ref`` = Veranstaltungsort (Freitext)
    Weitere Dimensionen später ohne Migration möglich.

    Die E-Mail-Einwilligung selbst (Double-Opt-in) bleibt personenweit in
    ``Person.newsletter_consent`` / ``newsletter_doi_confirmed`` — ein bestätigtes
    Konto muss pro neuem Abo nicht erneut bestätigen. ``newsletter_consent`` wird
    vom Service gepflegt = "hat mindestens ein Abo". Der AdminPortal-Brevo-Sync
    liest die Abos und setzt daraus Kontakt-Attribute (ORGANISERS/LOCATIONS).
    """
    __tablename__ = "newsletter_subscriptions"
    __table_args__ = (
        db.UniqueConstraint("person_id", "topic_type", "topic_ref",
                            name="uq_newsletter_sub_person_topic"),
    )

    id = db.Column(db.Integer, primary_key=True)
    person_id = db.Column(db.Integer, db.ForeignKey("people.id"),
                          nullable=False, index=True)
    topic_type = db.Column(db.String(20), nullable=False)   # organiser | location
    topic_ref = db.Column(db.String(200), nullable=False)   # organiser_id / Ort
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    person = db.relationship("Person", back_populates="newsletter_subscriptions")


class Dog(db.Model):
    __tablename__ = "dogs"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    license_no = db.Column(db.String(50), unique=True, nullable=False)
    license_kind = db.Column(db.Enum(LicenseKind, name="license_kind"), nullable=False)
    foreign_country_code = db.Column(db.String(3))
    external_id = db.Column(db.String(64), unique=True)
    tka_master_status = db.Column(
        db.Enum(TkaMasterStatus, name="tka_master_status"),
        default=TkaMasterStatus.PENDING,
        nullable=False,
    )
    tka_category_confirmed = db.Column(db.String(20))
    tka_master_checked_at = db.Column(db.DateTime)
    tka_issue_message = db.Column(db.Text)
    category = db.Column(db.String(1), nullable=True)   # L / I / M / S
    class_level = db.Column(db.Integer, nullable=True)  # 1 / 2 / 3
    # Oldie = TKAMO-Sonderklasse fuer aeltere Hunde. Ein Oldie-Hund startet in der
    # Oldie-Klasse statt in 1/2/3 und wird NICHT in den TKAMO-Lizenzcheck-Upload
    # aufgenommen (Weisung 2027 §2.2.2: "alle Oldies-Lizenznummern im File
    # loeschen" — Oldies brauchen keinen Lizenzcheck). In der Klassen-Verwaltung
    # (DogClassForm) als zusaetzliche Klassen-Auswahl neben 1/2/3 gefuehrt;
    # `class_level` bleibt daneben als zugrunde liegende Kategorie-Klasse erhalten.
    is_oldie = db.Column(db.Boolean, nullable=False, server_default="0", default=False)
    breed = db.Column(db.String(120), nullable=True)    # Rasse (aus AOA-Import)
    # Franz. Zusatzangaben des Hundes (nur fuer FR-Teilnehmer, CNEAC-Formular):
    # FAPAC = franz. Hundelizenz, sex = Geschlecht (M/F).
    fapac_no = db.Column(db.String(50), nullable=True)
    sex = db.Column(db.String(1), nullable=True)
    # Chip-/Transpondernummer des Hundes. Optional; u.a. fuers deutsche
    # VDH-Formular "Bestaetigung fuer Auslandsergebnisse" (deutsche Starter).
    # Wird ins Event-Paket exportiert (entities.dogs[].chip -> Software dogs.json "Chip").
    microchip = db.Column(db.String(50), nullable=True)
    # SHSB = Stammbuch-Nummer (Schweiz. Hundestammbuch), bei Zuchthunden.
    shsb = db.Column(db.String(50), nullable=True)
    # Dt. VDH-Leistungsbuchnummer (z.B. "K-33333"), NICHT die CH-Lizenz. Nur
    # fuer deutsche Teilnehmer, fuers VDH-Formular "Bestaetigung fuer
    # Auslandsergebnisse" (analog FAPAC fuer franz. Teilnehmer).
    leistungsbuch_no = db.Column(db.String(50), nullable=True)
    # Offizieller Name laut TKAMO-Lizenzcheck (nur dort geschrieben, s.
    # _parse_and_apply_tkamo). AOA-Re-Importe überschreiben dieses Feld NICHT
    # — `name` bleibt der normale AOA-Name und wird auf allen "normalen"
    # Listen gezeigt; `tka_name` nur im TKAMO-CSV-Export (Fallback: `name`,
    # falls noch kein Lizenzcheck gelaufen ist).
    tka_name = db.Column(db.String(120), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    owners = db.relationship("DogOwner", back_populates="dog", cascade="all, delete-orphan")
    authorizations = db.relationship(
        "DogAuthorization", back_populates="dog", cascade="all, delete-orphan"
    )

    @staticmethod
    def _validate_license_format(license_kind, license_no):
        if license_kind == LicenseKind.CH:
            if not re.fullmatch(r"\d+", license_no or ""):
                raise ValueError("CH license number must contain digits only.")
        if license_kind == LicenseKind.FOREIGN:
            if not re.fullmatch(r"[A-Z]{3}-[A-Za-z0-9]+", license_no or ""):
                raise ValueError("FOREIGN license number must match AAA-... format.")

    def apply_license_kind_defaults(self):
        if self.license_kind == LicenseKind.FOREIGN:
            self.tka_master_status = TkaMasterStatus.NOT_REQUIRED
        elif self.license_kind == LicenseKind.CH:
            if self.tka_master_status is None or self.tka_master_status == TkaMasterStatus.NOT_REQUIRED:
                self.tka_master_status = TkaMasterStatus.PENDING

    @validates("license_no")
    def _validate_license_no(self, key, value):
        if self.license_kind is not None:
            self._validate_license_format(self.license_kind, value)
        if self.license_kind == LicenseKind.FOREIGN and value:
            self.foreign_country_code = value.split("-", 1)[0]
        return value

    @validates("license_kind")
    def _validate_license_kind(self, key, value):
        # Kein Format-Check hier gegen das (noch alte) license_no: beim
        # Wechsel CH<->Ausland an einem bestehenden Hund wird license_kind
        # immer VOR license_no neu zugewiesen (siehe club/routes.py), das alte
        # license_no passt dann kurz nicht zum neuen Typ. Der license_no-Setter
        # unten validiert bei seiner eigenen Zuweisung gegen den dann schon
        # aktuellen Typ — das reicht als Schutz.
        if value == LicenseKind.FOREIGN and self.license_no:
            self.foreign_country_code = self.license_no.split("-", 1)[0]
        self.apply_license_kind_defaults()
        return value


class DogOwner(db.Model):
    __tablename__ = "dog_owners"

    id = db.Column(db.Integer, primary_key=True)
    dog_id = db.Column(db.Integer, db.ForeignKey("dogs.id"), nullable=False)
    person_id = db.Column(db.Integer, db.ForeignKey("people.id"), nullable=False)
    role = db.Column(db.Enum(DogOwnerRole, name="dog_owner_role"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    dog = db.relationship("Dog", back_populates="owners")
    person = db.relationship("Person", back_populates="owners")


class DogAuthorization(db.Model):
    __tablename__ = "dog_authorizations"

    id = db.Column(db.Integer, primary_key=True)
    dog_id = db.Column(db.Integer, db.ForeignKey("dogs.id"), nullable=False)
    person_id = db.Column(db.Integer, db.ForeignKey("people.id"), nullable=False)
    status = db.Column(
        db.Enum(AuthorizationStatus, name="authorization_status"),
        default=AuthorizationStatus.PENDING,
        nullable=False,
    )
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    dog = db.relationship("Dog", back_populates="authorizations")
    person = db.relationship("Person")


class Event(db.Model):
    """
    Agility-Turnier/Veranstaltung.

    type:
        regular        — normales Vereinsturnier
        sm             — Schweizermeisterschaft Einzel
        asmv_quali     — ASMV-Qualifikation
        asmv_final     — ASMV-Final
        eo_quali       — EO-Qualifikation
        wm_quali       — WM-Qualifikation
        sao_quali      — SAO-Qualifikation
        jao_quali      — JAO-Qualifikation

    special_ruleset: Spezialturniere mit Zusatzreglement
        halloween_cup, advents_cup, edelweiss_challenge, ...

    status:
        draft    — in Vorbereitung
        open     — Anmeldungen offen
        closed   — Anmeldungen geschlossen
        cancelled — abgesagt

    TKAMO-Fristen (automatisch prüfen):
        -14 Tage: Richterangaben vollständig → sonst gesperrt
        -3 Tage:  Zeitplan für Teilnehmer publiziert
        +0 Tage:  Lizenz-Check + Resultate gleichentags einreichen
    """
    __tablename__ = "events"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    location = db.Column(db.String(200))
    starts_at = db.Column(db.DateTime)
    ends_at = db.Column(db.DateTime)
    external_id = db.Column(db.String(64), unique=True)

    # TKAMO-Felder
    ais_turniernummer       = db.Column(db.Integer, unique=True, nullable=True)
    ais_turniernummer_extra = db.Column(db.String(255), nullable=True)  # kommagetrennt, für Mehrtage-Events
    type = db.Column(db.String(20), default="regular", nullable=False)
    special_ruleset = db.Column(db.String(50), nullable=True)
    status = db.Column(db.String(20), default="draft", nullable=False)
    organiser_club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=True)
    organiser_id = db.Column(db.Integer, db.ForeignKey("organisers.id"), nullable=True)
    pruefungsleiter = db.Column(db.String(255), nullable=True)
    allows_bitches_in_season = db.Column(db.Boolean, default=False, nullable=False)
    bitches_in_season_start_last = db.Column(db.Boolean, default=False, nullable=False)
    ring_count = db.Column(db.Integer, default=1, nullable=False)
    ring_start_times = db.Column(db.Text, nullable=True)   # JSON {"Ring 1": "08:00", ...}
    is_breed_restricted = db.Column(db.Boolean, default=False, nullable=False)
    registration_open_at = db.Column(db.DateTime, nullable=True)
    registration_close_at = db.Column(db.DateTime, nullable=True)
    # Anmeldung läuft über ein externes Portal (Durchführung trotzdem mit eigener Software)
    registration_external = db.Column(db.Boolean, default=False, nullable=False)
    registration_url = db.Column(db.String(500), nullable=True)
    max_participants = db.Column(db.Integer, nullable=True)
    entry_fee = db.Column(db.Numeric(10, 2), nullable=True)
    # Zuschläge pro Sonderwertung (additiv): wer die Wertung läuft, zahlt Startgeld
    # + den jeweiligen Zuschlag. Getrennt, da ein Team z.B. SKBS-SM UND FMBB laufen
    # kann (beide Zuschläge addieren sich). NULL/0 = kein Zuschlag. Siehe
    # Registration.total_fee. (Teilnehmer-Selbstauswahl folgt mit dem 403-Gate.)
    surcharge_skbs_sm = db.Column(db.Numeric(10, 2), nullable=True)
    surcharge_fmbb    = db.Column(db.Numeric(10, 2), nullable=True)
    surcharge_bccs_sm = db.Column(db.Numeric(10, 2), nullable=True)
    notes_public = db.Column(db.Text, nullable=True)
    lizenzcheck_done_at = db.Column(db.DateTime, nullable=True)
    lizenzcheck_report  = db.Column(db.Text, nullable=True)

    # TKAMO-Import
    tkamo_disciplines    = db.Column(db.Text, nullable=True)   # "Agility,Jumping,Open"
    tkamo_categories     = db.Column(db.Text, nullable=True)   # "S1,S2,S3,M1,..."
    tkamo_judges         = db.Column(db.Text, nullable=True)   # "Name1,Name2"
    tkamo_contact_email  = db.Column(db.String(255), nullable=True)
    tkamo_bemerkungen    = db.Column(db.Text, nullable=True)   # Freitext "Bemerkungen" (z.B. Best-of-Day-Hinweis)
    tkamo_imported_at    = db.Column(db.DateTime, nullable=True)

    # Website-Sync
    event_description_de = db.Column(db.Text, nullable=True)   # Freitext für body_md
    website_synced_at    = db.Column(db.DateTime, nullable=True)
    website_event_id     = db.Column(db.Integer, nullable=True) # PublicEvent.id auf z-b.tech

    # Reservationsanfrage
    reservation_id       = db.Column(db.Integer, nullable=True) # Reservation.id im AdminPortal
    reservation_synced_at = db.Column(db.DateTime, nullable=True)
    results_submitted_at = db.Column(db.DateTime, nullable=True)

    # Turnier-vorbereiten-Checkliste: JSON-Liste der vom Veranstalter bewusst
    # ÜBERSPRUNGENEN optionalen Schritt-Keys. PFLICHT-Status wird live aus den
    # Daten abgeleitet (nicht persistiert) — s. services/event_checklist.py.
    checklist_skipped    = db.Column(db.Text, nullable=True)

    # Provenienz: aus welcher Vorlage wurde dieses Turnier erzeugt (für geteilte
    # Reservationen bei Mehrtages-Serien, siehe EventTemplate.reservation_shared)
    source_template_id = db.Column(db.Integer, db.ForeignKey("event_templates.id"), nullable=True)

    # Billing
    billing_mode = db.Column(
        db.Enum(BillingMode, name="billing_mode"),
        default=BillingMode.ORGANIZER,
        nullable=False,
    )
    billing_notes = db.Column(db.Text)

    # Bestätigungs-Policy dieses Events. NULL = Veranstalter-Voreinstellung erben
    # (siehe Organiser.default_confirmation_policy). Pro Event übersteuerbar.
    confirmation_policy = db.Column(
        db.Enum(ConfirmationPolicy, name="confirmation_policy"),
        nullable=True,
    )

    # Warteliste/Überbuchung (ConfirmationPolicy.AFTER_DEADLINE):
    # payment_deadline_days = Frist in Tagen, die ein zugeteilter Starter ab der
    # Zuteilung zum Zahlen hat (Anzeige in der Zuteilungsmail). NULL = Veranstalter-
    # Default erben (Organiser.default_payment_deadline_days) — s.
    # effective_payment_deadline_days. capacity_warning_sent_at = Zeitpunkt der
    # einmaligen 85%-Warnung an den Veranstalter (Idempotenz — pro Event nur einmal).
    payment_deadline_days = db.Column(db.Integer, nullable=True)
    capacity_warning_sent_at = db.Column(db.DateTime, nullable=True)

    # Test-Flag: Testevent wird auf Teilnehmerseite nicht angezeigt
    is_test = db.Column(db.Boolean, default=False, nullable=False)

    # Sichtbarkeits-Flags
    is_completed = db.Column(db.Boolean, default=False, nullable=False)
    is_published = db.Column(db.Boolean, default=False, nullable=False)
    startlist_public = db.Column(db.Boolean, default=False, nullable=False)
    schedule_public = db.Column(db.Boolean, default=False, nullable=False)
    results_public = db.Column(db.Boolean, default=False, nullable=False)

    # Sperr-Flags
    start_numbers_locked = db.Column(db.Boolean, default=False, nullable=False)
    start_numbers_generated_at = db.Column(db.DateTime)
    start_numbers_rule_set = db.Column(db.Text)
    schedule_locked = db.Column(db.Boolean, default=False, nullable=False)

    # Konfigurierbare Einstellungen (JSON)
    # startnumber_schema: {"Large-1": 1101, "Large-2": 1201, ...}
    startnumber_schema = db.Column(db.Text, nullable=True)
    # run_time_config: {"agility": 65, "jumping": 60, "open": 65, "final": 240}
    run_time_config = db.Column(db.Text, nullable=True)
    # grossring_rings: JSON-Liste der Ringnamen, die als "grosser Ring" markiert
    # sind (nur Anzeige im Zeitplan). z.B. ["Ring 3"]
    grossring_rings = db.Column(db.Text, nullable=True)
    # final_participants: Finalteilnehmer pro Kategorie für die Zeitplan-Berechnung
    # des Finalblocks (es gibt dafür keine Online-Anmeldungen). JSON
    # {"Large": 32, "Intermediate": 16, "Medium": 16, "Small": 16}
    final_participants = db.Column(db.Text, nullable=True)

    # Logos (Dateiname relativ zu instance/uploads/logos/<event_id>/)
    event_logo_filename = db.Column(db.String(255), nullable=True)
    club_logo_filename  = db.Column(db.String(255), nullable=True)

    # E-Mail Zahlungsinfos (IBAN, Empfänger, Verwendungszweck etc.)
    payment_info = db.Column(db.Text, nullable=True)

    # Sonderwertungen: kommagetrennte Codes (z.B. "skbs_sm,fmbb_quali,bccs_sm")
    evaluations = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    organiser_club = db.relationship("Club", foreign_keys=[organiser_club_id])
    organiser = db.relationship("Organiser", foreign_keys=[organiser_id], back_populates="events")
    event_judges = db.relationship(
        "EventJudge",
        back_populates="event",
        order_by="EventJudge.id",
        cascade="all, delete-orphan",
    )
    runs = db.relationship(
        "EventRun",
        back_populates="event",
        order_by="EventRun.run_type, EventRun.category, EventRun.class_level",
        cascade="all, delete-orphan",
    )

    TYPE_LABELS = {
        "regular": "Reguläres Turnier",
        "sm": "Schweizermeisterschaft (generisch)",
        "tkamo_sm": "TKAMO-Schweizermeisterschaft",
        "skbs_sm": "SKBS-Schweizermeisterschaft",
        "bccs_sm": "BCCS-Schweizermeisterschaft",
        "asmv_quali": "ASMV-Qualifikation",
        "asmv_final": "ASMV-Final",
        "eo_quali": "EO-Qualifikation",
        "wm_quali": "WM-Qualifikation",
        "sao_quali": "SAO-Qualifikation",
        "jao_quali": "JAO-Qualifikation",
        "fmbb_quali": "FMBB-WM-Qualifikation",
    }

    SPECIAL_RULESET_LABELS = {
        "halloween_cup": "Halloween Cup",
        "advents_cup": "Advents Cup",
        "edelweiss_challenge": "Edelweiss Challenge",
    }

    @property
    def is_qualifier(self):
        return self.type in {"sm", "tkamo_sm", "skbs_sm", "bccs_sm",
                             "asmv_quali", "asmv_final",
                             "eo_quali", "wm_quali", "sao_quali", "jao_quali",
                             "fmbb_quali"}

    def has_evaluation(self, code: str) -> bool:
        """Prüft, ob diese Sonderwertung aktiviert ist.

        code: 'skbs_sm', 'fmbb_quali', 'bccs_sm'

        Mit Fallback auf ``type`` für Abwärtskompatibilität:
        - ist `evaluations` gesetzt, prüfe darin
        - sonst: `type == code` (für alte Events ohne explicit evaluations)
        """
        if self.evaluations:
            codes = {c.strip() for c in self.evaluations.split(',')}
            return code in codes
        return self.type == code

    @property
    def allows_fmbb(self):
        """Event-Typen, bei denen pro Anmeldung ein FMBB-Quali-Marker sinnvoll ist.

        Neu: via `has_evaluation('fmbb_quali')` oder Fallback `type in {fmbb_quali, skbs_sm}`
        für bestehende Events ohne explizite evaluations-Spalte.

        Reine FMBB-Quali-Tage und Events mit FMBB-Quali-Wertung, weil
        FMBB-Qualiläufe laut Reglement Bestandteil der SKBS-Agility-SM sein können."""
        if self.evaluations:
            return self.has_evaluation('fmbb_quali')
        return self.type in {"fmbb_quali", "skbs_sm"}

    @classmethod
    def special_ruleset_allowed_club_ids(cls, ruleset) -> set:
        """Vereine, die laut SpecialRulesetAllowedClub für dieses Ruleset freigegeben sind."""
        if not ruleset:
            return set()
        rows = SpecialRulesetAllowedClub.query.filter_by(ruleset=ruleset).all()
        return {r.club_id for r in rows}

    @classmethod
    def special_ruleset_restricts(cls, ruleset) -> bool:
        """True wenn für dieses Ruleset eine Veranstalter-Einschränkung konfiguriert ist."""
        return len(cls.special_ruleset_allowed_club_ids(ruleset)) > 0

    @classmethod
    def special_ruleset_allows_club(cls, ruleset, club_id) -> bool:
        """True wenn kein Ruleset gesetzt, keine Einschränkung konfiguriert, oder der Verein freigegeben ist."""
        if not ruleset:
            return True
        allowed = cls.special_ruleset_allowed_club_ids(ruleset)
        if not allowed:
            return True
        return club_id in allowed

    # Backward-Compat Properties (Organiser-Migration Phase)
    # Diese Properties ermöglichen es, bestehenden Code während der Migration
    # unverändert weiterlaufen zu lassen. Nach der Migration können sie entfernt werden.

    @property
    def organiser_club_id_compat(self):
        """Backward-Compat: Rückwärts-kompatible Rückgabe des organiser_club_id."""
        return self.organiser.club_id if self.organiser else self.organiser_club_id

    @property
    def organiser_club_compat(self):
        """Backward-Compat: Rückwärts-kompatible Rückgabe des organiser_club."""
        return self.organiser.club if self.organiser else self.organiser_club

    @property
    def effective_confirmation_policy(self):
        """Wirksame Bestätigungs-Policy: Event-Override, sonst Veranstalter-Default,
        sonst AUTO. Neue Events tragen oft nur `organiser_club_id` (Schreibzugriffe
        noch legacy), daher Fallback auf den Default-Organiser des Clubs."""
        if self.confirmation_policy is not None:
            return self.confirmation_policy
        org = self.organiser
        if org is None and self.organiser_club_id:
            org = Organiser.query.filter_by(
                club_id=self.organiser_club_id, slug="default").first()
        if org is not None:
            return org.default_confirmation_policy
        return ConfirmationPolicy.AUTO

    @property
    def requires_payment_confirmation(self):
        """True, wenn Startplätze erst nach erfasstem Zahlungseingang bestätigt werden."""
        return self.effective_confirmation_policy == ConfirmationPolicy.ON_PAYMENT

    @property
    def defers_payment_until_deadline(self):
        """True, wenn Zuteilung + Zahlungsinfo erst nach Anmeldeschluss erfolgen
        (ConfirmationPolicy.AFTER_DEADLINE). Dann enthält die Eingangsbestätigung
        KEINEN QR-/Zahlteil; der geht erst bei der Zuteilung durch den Veranstalter raus."""
        return self.effective_confirmation_policy == ConfirmationPolicy.AFTER_DEADLINE

    @property
    def effective_payment_deadline_days(self):
        """Wirksame Zahlungsfrist (Tage ab Zuteilung): Event-Override, sonst
        Veranstalter-Default, sonst 7. Spiegelt effective_confirmation_policy
        (Event erbt via organiser bzw. Default-Organiser des Clubs)."""
        if self.payment_deadline_days is not None:
            return self.payment_deadline_days
        org = self.organiser
        if org is None and self.organiser_club_id:
            org = Organiser.query.filter_by(
                club_id=self.organiser_club_id, slug="default").first()
        if org is not None and org.default_payment_deadline_days:
            return org.default_payment_deadline_days
        return 7


def split_events_upcoming_past(events_sorted_asc):
    """Teilt eine nach ``starts_at`` aufsteigend sortierte Event-Liste in
    kommende (nächstes Turnier zuerst) und vergangene (jüngstes zuerst).

    Referenzdatum ist ``ends_at`` (Fallback ``starts_at``); Events ohne Datum
    gelten als kommend. Wird sowohl für die öffentliche Event-Liste als auch
    für die Club-/Superadmin-Übersicht verwendet.
    """
    today = datetime.utcnow().date()
    upcoming, past = [], []
    for ev in events_sorted_asc:
        ref = ev.ends_at or ev.starts_at
        if ref and ref.date() < today:
            past.append(ev)
        else:
            upcoming.append(ev)
    past.reverse()
    return upcoming, past


# ---------------------------------------------------------------------------
# Läufe (Runs) eines Turniers
# ---------------------------------------------------------------------------

class EventRun(db.Model):
    """
    Ein einzelner Lauf innerhalb eines Turniers.

    run_type: agility | jumping | open
    category: S | M | I | L  (Small / Medium / Intermediate / Large)
    class_level: 1 | 2 | 3
    is_final: True für klassenübergreifende Sonderläufe (z.B. SKBS-SM-Final
              auf Klasse-3-Niveau für alle Quali-Teilnehmer)
    """
    __tablename__ = "event_runs"
    __table_args__ = (
        db.UniqueConstraint("event_id", "run_type", "category", "class_level",
                            "is_final", name="uq_event_run"),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    run_type = db.Column(db.String(20), nullable=False)   # agility / jumping / open
    # category / class_level sind NULL-bar für gemischte Läufe ("Open Best of
    # Day"): ein einziger Lauf ohne feste Kategorie/Klasse. Der Unique-Constraint
    # uq_event_run erlaubt bei NULL mehrere solche Läufe pro Event (NULLs sind
    # distinkt) — für den Einzel-Mixed-Lauf akzeptabel.
    category = db.Column(db.String(5), nullable=True)     # S / M / I / L  (NULL = gemischt)
    class_level = db.Column(db.Integer, nullable=True)    # 1 / 2 / 3       (NULL = gemischt)
    is_final = db.Column(db.Boolean, nullable=False, default=False)
    # Freier Zusatz-Text, v.a. für Open-/Spiel-Läufe (z.B. "Best of Day").
    # Rein kosmetisch (Label); NICHT Teil des Unique-Keys.
    label_suffix = db.Column(db.String(80), nullable=True)
    judge_id = db.Column(db.Integer, db.ForeignKey("judges.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    event = db.relationship("Event", back_populates="runs")
    judge = db.relationship("Judge")

    RUN_TYPE_LABELS = {
        "agility": "Agility",
        "jumping": "Jumping",
        "open": "Open",
        "tunnel": "Tunnellauf",
    }

    CATEGORY_LABELS = {
        "S": "Small",
        "M": "Medium",
        "I": "Intermediate",
        "L": "Large",
    }

    @property
    def label(self):
        type_label = self.RUN_TYPE_LABELS.get(self.run_type, self.run_type)
        if self.category is None and self.class_level is None:
            base = f"{type_label} – Gemischt"
        else:
            # Kategorie und Klasse sind unabhängig NULL-bar: "Best of Day pro
            # Kategorie" = Kategorie gesetzt, Klasse NULL; "nur Klasse" umgekehrt.
            cat_label = (self.CATEGORY_LABELS.get(self.category, self.category)
                         if self.category else "Alle Kat.")
            cls_label = (f"Klasse {self.class_level}" if self.class_level
                         else "alle Klassen")
            base = f"{type_label} – {cat_label} – {cls_label}"
        if self.label_suffix:
            base += f" ({self.label_suffix})"
        return base

    @property
    def schedule_display_name(self):
        """Anzeigename im Zeitplan + Ablaufplan (und als Lauf-Name in der
        AgilitySoftware). Format laut Vorgabe: '<Zusatz> Open <Kategorie> alle
        Klassen' — Zusatz OHNE Klammern, vorangestellt; bei gemischten Läufen
        ohne Klasse steht 'alle Klassen'."""
        type_label = self.RUN_TYPE_LABELS.get(self.run_type, self.run_type)
        parts = []
        if self.label_suffix:
            parts.append(self.label_suffix)
        parts.append(type_label)
        if self.category:
            parts.append(self.CATEGORY_LABELS.get(self.category, self.category))
        if self.class_level:
            parts.append(f"Klasse {self.class_level}")
        else:
            parts.append("alle Klassen")
        return " ".join(parts)


# ---------------------------------------------------------------------------
# Turnier-Vorlagen (jährlich wiederkehrende Veranstaltungen)
# ---------------------------------------------------------------------------

class EventTemplate(db.Model):
    """
    Wiederverwendbare Vorlage für ein jährlich wiederkehrendes Turnier.

    Speichert nur die STABILEN Felder (Name, Typ/Ruleset, Veranstalter, Läufe,
    Config). Die jährlich wechselnden Felder (AIS-Nummern, Daten, Status) werden
    erst beim Erzeugen eines konkreten Events abgefragt.

    day_count: Anzahl Turniertage → so viele AIS-Nummern werden beim Erzeugen
    abgefragt (ais_turniernummer = Tag 1, ais_turniernummer_extra = Folgetage).
    """
    __tablename__ = "event_templates"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)          # Vorlagen-Name (Bibliothek)
    default_event_name = db.Column(db.String(200), nullable=True)  # Turniername beim Erzeugen
    location = db.Column(db.String(200), nullable=True)
    day_count = db.Column(db.Integer, default=1, nullable=False)

    type = db.Column(db.String(20), default="regular", nullable=False)
    special_ruleset = db.Column(db.String(50), nullable=True)
    organiser_club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=True)
    organiser_id = db.Column(db.Integer, db.ForeignKey("organisers.id"), nullable=True)
    pruefungsleiter = db.Column(db.String(255), nullable=True)
    entry_fee = db.Column(db.Numeric(10, 2), nullable=True)
    max_participants = db.Column(db.Integer, nullable=True)
    allows_bitches_in_season = db.Column(db.Boolean, default=False, nullable=False)
    bitches_in_season_start_last = db.Column(db.Boolean, default=False, nullable=False)
    ring_count = db.Column(db.Integer, default=1, nullable=False)
    notes_public = db.Column(db.Text, nullable=True)

    # Config-JSON (Spiegel von Event)
    startnumber_schema = db.Column(db.Text, nullable=True)
    run_time_config = db.Column(db.Text, nullable=True)
    ring_start_times = db.Column(db.Text, nullable=True)

    # Webseite (wird ins Event kopiert, dann via website_sync publiziert)
    event_description_de = db.Column(db.Text, nullable=True)

    # Reservationsanfrage (stabile Kontaktdaten → beim Erzeugen an reservation_sync)
    contact_name = db.Column(db.String(255), nullable=True)
    contact_email = db.Column(db.String(255), nullable=True)
    contact_phone = db.Column(db.String(50), nullable=True)
    reservation_notes = db.Column(db.Text, nullable=True)
    option_special_eval = db.Column(db.Boolean, default=False, nullable=False)
    option_website = db.Column(db.Boolean, default=False, nullable=False)
    option_event_support = db.Column(db.Boolean, default=False, nullable=False)
    # Mehrtages-Serie: alle aus dieser Vorlage erzeugten Turniere teilen sich EINE
    # Reservation (das 2./3. „Turnier aus Vorlage" hängt sich an die Reservation
    # des zuletzt erzeugten Turniers an, statt eine neue anzulegen).
    reservation_shared = db.Column(db.Boolean, default=False, nullable=False)

    # Anmeldung über externes Portal (Marker + Link, ins Event kopiert)
    registration_external = db.Column(db.Boolean, default=False, nullable=False)
    registration_url = db.Column(db.String(500), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    organiser_club = db.relationship("Club")
    organiser = db.relationship("Organiser", foreign_keys=[organiser_id], back_populates="event_templates")
    runs = db.relationship(
        "EventTemplateRun",
        back_populates="template",
        order_by="EventTemplateRun.sort_index, EventTemplateRun.run_type, EventTemplateRun.category, EventTemplateRun.class_level",
        cascade="all, delete-orphan",
    )

    @property
    def type_label(self):
        return Event.TYPE_LABELS.get(self.type, self.type)

    @property
    def ruleset_label(self):
        if not self.special_ruleset:
            return None
        return Event.SPECIAL_RULESET_LABELS.get(self.special_ruleset, self.special_ruleset)

    # Backward-Compat Properties (Organiser-Migration Phase)

    @property
    def organiser_club_id_compat(self):
        """Backward-Compat: Rückwärts-kompatible Rückgabe des organiser_club_id."""
        return self.organiser.club_id if self.organiser else self.organiser_club_id

    @property
    def organiser_club_compat(self):
        """Backward-Compat: Rückwärts-kompatible Rückgabe des organiser_club."""
        return self.organiser.club if self.organiser else self.organiser_club


class EventTemplateRun(db.Model):
    """Ein Lauf innerhalb einer Turnier-Vorlage (Spiegel von EventRun)."""
    __tablename__ = "event_template_runs"
    __table_args__ = (
        db.UniqueConstraint("template_id", "run_type", "category", "class_level",
                            "is_final", name="uq_event_template_run"),
    )

    id = db.Column(db.Integer, primary_key=True)
    template_id = db.Column(db.Integer, db.ForeignKey("event_templates.id"), nullable=False)
    run_type = db.Column(db.String(20), nullable=False)   # agility / jumping / open
    category = db.Column(db.String(5), nullable=False)    # S / M / I / L
    class_level = db.Column(db.Integer, nullable=False)   # 1 / 2 / 3
    is_final = db.Column(db.Boolean, nullable=False, default=False)
    sort_index = db.Column(db.Integer, default=0, nullable=False)  # Laufreihenfolge

    template = db.relationship("EventTemplate", back_populates="runs")

    @property
    def label(self):
        type_label = EventRun.RUN_TYPE_LABELS.get(self.run_type, self.run_type)
        cat_label = EventRun.CATEGORY_LABELS.get(self.category, self.category)
        return f"{type_label} – {cat_label} – Klasse {self.class_level}"


# ---------------------------------------------------------------------------
# Anwesende Richter eines Turniers
# ---------------------------------------------------------------------------

class EventJudge(db.Model):
    """Welche Richter sind an einem Turnier anwesend."""
    __tablename__ = "event_judges"
    __table_args__ = (
        db.UniqueConstraint("event_id", "judge_id", name="uq_event_judge"),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    judge_id = db.Column(db.Integer, db.ForeignKey("judges.id"), nullable=False)

    event = db.relationship("Event", back_populates="event_judges")
    judge = db.relationship("Judge")


# ---------------------------------------------------------------------------
# Anfragen (neuer Richter / neuer Verein)
# ---------------------------------------------------------------------------

class PendingRequest(db.Model):
    """
    Anfrage eines Benutzers an den Superadmin.
    request_type: 'judge' | 'club'
    status: 'pending' | 'approved' | 'rejected'
    """
    __tablename__ = "pending_requests"

    id = db.Column(db.Integer, primary_key=True)
    request_type = db.Column(db.String(10), nullable=False)   # judge / club
    status = db.Column(db.String(10), default="pending", nullable=False)
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    # Richter-Felder
    judge_ais_id = db.Column(db.Integer, nullable=True)
    judge_first_name = db.Column(db.String(100), nullable=True)
    judge_last_name = db.Column(db.String(100), nullable=True)

    # Verein-Felder
    club_vereinsnummer = db.Column(db.String(20), nullable=True)
    club_name = db.Column(db.String(255), nullable=True)

    # Notizen
    note = db.Column(db.Text, nullable=True)          # Einreicher
    admin_note = db.Column(db.Text, nullable=True)    # Superadmin

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    resolved_at = db.Column(db.DateTime, nullable=True)

    submitted_by = db.relationship("User")

    @property
    def display_title(self):
        if self.request_type == "judge":
            return f"Richter: {self.judge_first_name} {self.judge_last_name}"
        return f"Verein: {self.club_vereinsnummer} {self.club_name}"


class Registration(db.Model):
    __tablename__ = "registrations"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    dog_id = db.Column(db.Integer, db.ForeignKey("dogs.id"), nullable=False)
    handler_id = db.Column(db.Integer, db.ForeignKey("people.id"))
    external_id = db.Column(db.String(64), unique=True)
    club_name = db.Column(db.String(200))
    status = db.Column(
        db.Enum(RegistrationStatus, name="registration_status"),
        default=RegistrationStatus.PENDING,
        nullable=False,
    )
    class_level = db.Column(db.Integer, nullable=False)
    category_code = db.Column(db.String(20), nullable=False)
    tka_event_check_status = db.Column(
        db.Enum(TkaEventCheckStatus, name="tka_event_check_status"),
        default=TkaEventCheckStatus.PENDING,
        nullable=False,
    )
    verified_license_no = db.Column(db.String(50))
    verified_category_code = db.Column(db.String(20))
    verified_class_level = db.Column(db.Integer)
    verified_dog_name = db.Column(db.String(120))
    tka_issue_type = db.Column(db.Enum(TkaIssueType, name="tka_issue_type"))
    tka_issue_message = db.Column(db.Text)
    start_number = db.Column(db.Integer, nullable=True)
    is_in_season = db.Column(db.Boolean, default=False, nullable=False)
    bccs_sm = db.Column(db.Boolean, default=False, nullable=False)
    skbs_sm = db.Column(db.Boolean, default=False, nullable=False)
    is_fmbb = db.Column(db.Boolean, default=False, nullable=False)
    # WKO-Bestätigung (SW-Guide M-01): Teilnehmer akzeptiert beim Anmelden die
    # Wettkampfordnung. accepted_at = Zeitstempel der Bestätigung.
    # by_organizer=True → nicht vom Teilnehmer selbst bestätigt, sondern bei der
    # manuellen Anlage durch den Veranstalter erfasst (stellvertretend).
    wko_accepted = db.Column(db.Boolean, default=False, nullable=False)
    wko_accepted_at = db.Column(db.DateTime, nullable=True)
    wko_by_organizer = db.Column(db.Boolean, default=False, nullable=False)
    # Bestätigungs-/Zahlungs-Workflow (V1): confirmed_at = Zeitpunkt, an dem der
    # Startplatz bestätigt wurde; paid_at = Veranstalter hat Zahlungseingang erfasst
    # (nur relevant bei ConfirmationPolicy.ON_PAYMENT). Beide nur Audit/Anzeige.
    confirmed_at = db.Column(db.DateTime, nullable=True)
    paid_at = db.Column(db.DateTime, nullable=True)
    # TKAMO Verein-Mismatch: Flag zum Nachverfolgen, ob der Hundeführer die
    # Verein-Nichtübereinstimmung bestätigt/behoben hat (Button in Mail).
    club_mismatch_acknowledged = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    event = db.relationship("Event")
    dog = db.relationship("Dog")
    handler = db.relationship("Person")

    @property
    def applied_surcharge(self):
        """Summe der Sonderwertungs-Zuschläge dieser Anmeldung: pro aktivem Flag
        (skbs_sm/is_fmbb/bccs_sm) der am Event hinterlegte Zuschlag, additiv."""
        from decimal import Decimal
        ev = self.event
        total = Decimal("0")
        if ev is None:
            return total
        if self.skbs_sm and ev.surcharge_skbs_sm:
            total += ev.surcharge_skbs_sm
        if self.is_fmbb and ev.surcharge_fmbb:
            total += ev.surcharge_fmbb
        if self.bccs_sm and ev.surcharge_bccs_sm:
            total += ev.surcharge_bccs_sm
        return total

    @property
    def total_fee(self):
        """Gesamtpreis dieser Anmeldung: Startgeld + aktive Zuschläge. None, wenn
        das Event kein Startgeld hat (kostenlos → kein QR/Betrag)."""
        if self.event is None or self.event.entry_fee is None:
            return None
        return self.event.entry_fee + self.applied_surcharge

    @property
    def club_display_name(self):
        """Anzeigename des Vereins für Listen/Druck.

        `club_name` selbst bleibt unverändert die SKG-Vereinsnummer (aus dem
        AOA-Import, wird für die TKAMO-CSV gebraucht) — hier wird sie nur für
        die Anzeige über die Club-Tabelle zum Namen aufgelöst. Kein Treffer
        (z.B. Gastverein ohne Portal-Account) oder Freitext (z.B. der
        Ausland-Marker) → unveränderter Rohwert, wie bisher.
        """
        value = (self.club_name or "").strip()
        if not value:
            return None
        if value.isdigit():
            club = Club.query.filter_by(vereinsnummer=value).first()
            if club:
                return club.name
        return value

    __table_args__ = (
        CheckConstraint("class_level in (1, 2, 3)", name="ck_registrations_class_level"),
        CheckConstraint(
            "category_code in ('Small','Medium','Intermediate','Large')",
            name="ck_registrations_category_code",
        ),
    )

    def apply_license_kind_defaults(self):
        if self.dog and self.dog.license_kind == LicenseKind.FOREIGN:
            self.tka_event_check_status = TkaEventCheckStatus.AUTO_OK


class TkaExportBatch(db.Model):
    __tablename__ = "tka_export_batches"

    id = db.Column(db.Integer, primary_key=True)
    export_type = db.Column(db.Enum(TkaExportType, name="tka_export_type"), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"))
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    exported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    rows = db.relationship("TkaExportRow", back_populates="batch", cascade="all, delete-orphan")


class TkaExportRow(db.Model):
    __tablename__ = "tka_export_rows"

    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("tka_export_batches.id"), nullable=False)
    registration_id = db.Column(db.Integer, db.ForeignKey("registrations.id"))
    dog_id = db.Column(db.Integer, db.ForeignKey("dogs.id"))
    license_no = db.Column(db.String(50), nullable=False)
    category_code = db.Column(db.String(20), nullable=False)
    class_level = db.Column(db.Integer, nullable=False)
    payload = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    batch = db.relationship("TkaExportBatch", back_populates="rows")
    registration = db.relationship("Registration")
    dog = db.relationship("Dog")


class TkaImport(db.Model):
    __tablename__ = "tka_imports"

    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("tka_export_batches.id"), nullable=False)
    imported_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    imported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    raw_text = db.Column(db.Text)
    source = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    findings = db.relationship("TkaFinding", back_populates="tka_import", cascade="all, delete-orphan")


class TkaFinding(db.Model):
    __tablename__ = "tka_findings"

    id = db.Column(db.Integer, primary_key=True)
    tka_import_id = db.Column(db.Integer, db.ForeignKey("tka_imports.id"), nullable=False)
    registration_id = db.Column(db.Integer, db.ForeignKey("registrations.id"))
    dog_id = db.Column(db.Integer, db.ForeignKey("dogs.id"))
    license_no = db.Column(db.String(50))
    finding_kind = db.Column(db.Enum(TkaFindingKind, name="tka_finding_kind"), nullable=False)
    issue_type = db.Column(db.Enum(TkaIssueType, name="tka_issue_type"), nullable=False)
    import_category_code = db.Column(db.String(20))
    import_class_level = db.Column(db.Integer)
    system_category_code = db.Column(db.String(20))
    system_class_level = db.Column(db.Integer)
    raw_message = db.Column(db.Text)
    message = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    tka_import = db.relationship("TkaImport", back_populates="findings")
    registration = db.relationship("Registration")
    dog = db.relationship("Dog")


class ExchangeExportLog(db.Model):
    __tablename__ = "exchange_export_logs"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    export_type = db.Column(db.String(50), nullable=False)
    schema = db.Column(db.String(100), nullable=False)
    file_path = db.Column(db.String(255))
    sha256 = db.Column(db.String(64))
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class LiveUpdate(db.Model):
    __tablename__ = "live_updates"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"))
    event_external_id = db.Column(db.String(64), index=True, nullable=False)
    source_system = db.Column(db.String(100), nullable=False)
    source_version = db.Column(db.String(50))
    source_device = db.Column(db.String(100), index=True, nullable=False)
    sent_at = db.Column(db.DateTime)
    # BigInteger: die AgilitySoftware erzeugt sequence_no aus einem ms-Epoch
    # (~13-stellig), was den 32-Bit-INT-Bereich sprengt -> MySQL kappte still auf
    # 2147483647, wodurch jeder zweite Live-Update den UNIQUE-Constraint verletzte.
    sequence_no = db.Column(db.BigInteger, nullable=False)
    payload_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "event_external_id",
            "source_device",
            "sequence_no",
            name="uq_live_updates_event_device_seq",
        ),
    )


class ResultImport(db.Model):
    __tablename__ = "result_imports"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"))
    schema = db.Column(db.String(100), nullable=False)
    exported_at = db.Column(db.DateTime)
    final = db.Column(db.Boolean, default=False, nullable=False)
    zip_path = db.Column(db.String(255))
    sha256 = db.Column(db.String(64))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Result(db.Model):
    __tablename__ = "results"

    id = db.Column(db.Integer, primary_key=True)
    result_import_id = db.Column(db.Integer, db.ForeignKey("result_imports.id"), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"))
    ring = db.Column(db.String(50))
    discipline = db.Column(db.String(100))
    category_code = db.Column(db.String(20))
    class_level = db.Column(db.Integer)
    run_no = db.Column(db.Integer)
    registration_external_id = db.Column(db.String(64), index=True)
    start_no = db.Column(db.Integer)
    rank = db.Column(db.Integer)
    time_s = db.Column(db.Float)
    faults = db.Column(db.Integer)
    refusals = db.Column(db.Integer)
    total_faults = db.Column(db.Float)  # Gesamtfehlerpunkte (Parcours + Refusals + Zeitfehler), berechnet von AgilitySoftware
    eliminated = db.Column(db.Boolean)
    status = db.Column(db.String(50))
    dog_name = db.Column(db.String(120))
    handler_name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class EventFinalist(db.Model):
    """
    Von AgilitySoftware berechnete Finalisten-Liste für SKBS-SM- und BCCS-SM-Events
    (Schema resultexport.v1.6). Beim Import wird die bestehende Liste pro Event
    ersetzt (idempotent).

    BCCS-SM nutzt zusätzlich category (Intermediate/Large) + division (sm/nachwuchs),
    da dort 4 parallele Finals existieren. SKBS-SM lässt beide NULL (nur Large, eine Division).
    """
    __tablename__ = "event_finalists"
    __table_args__ = (
        db.Index("ix_event_finalists_event", "event_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    license = db.Column(db.String(50))
    dog_name = db.Column(db.String(120))
    handler_name = db.Column(db.String(120))
    source = db.Column(db.String(30))       # "agility" | "jumping" | "title_defender" | "nachruecker"
    from_class = db.Column(db.Integer, nullable=True)   # 1 / 2 / 3 oder NULL für Titelverteidiger
    quali_rank = db.Column(db.Integer, nullable=True)
    category = db.Column(db.String(20), nullable=True)   # BCCS: Intermediate / Large
    division = db.Column(db.String(20), nullable=True)   # BCCS: sm / nachwuchs
    position = db.Column(db.Integer, nullable=False)    # Aufnahme-Reihenfolge aus Software (1-basiert)
    imported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Document(db.Model):
    __tablename__ = "documents"

    id = db.Column(db.Integer, primary_key=True)
    result_import_id = db.Column(db.Integer, db.ForeignKey("result_imports.id"), nullable=False)
    kind = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    path = db.Column(db.String(255), nullable=False)
    sha256 = db.Column(db.String(64))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class StartNumber(db.Model):
    __tablename__ = "start_numbers"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    registration_id = db.Column(db.Integer, db.ForeignKey("registrations.id"), nullable=False)
    start_no = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("event_id", "registration_id", name="uq_start_numbers_event_reg"),
        db.UniqueConstraint("event_id", "start_no", name="uq_start_numbers_event_start_no"),
    )


class ScheduleBlock(db.Model):
    __tablename__ = "schedule_blocks"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False, index=True)
    ring = db.Column(db.String(50), default="Ring 1", nullable=False)
    start_at = db.Column(db.DateTime, index=True)
    # block_type: "run" | "rank_announcement"
    block_type = db.Column(db.String(20), default="run", nullable=False)
    discipline = db.Column(db.String(20), nullable=True)      # nur bei run
    category_code = db.Column(db.String(20), nullable=True)   # nur bei run
    class_level = db.Column(db.Integer, nullable=True)        # nur bei run
    duration_minutes = db.Column(db.Integer, nullable=True)   # nur bei rank_announcement (default 5)
    # Gruppen-Overrides: Umbau/Briefing dieser Gruppe aus der Zeitberechnung nehmen.
    # Wirken auf der ganzen Gruppe (gleiche Disziplin+Klasse), gesteuert über den
    # ersten Block der Gruppe. Default: beide eingerechnet.
    skip_changeover = db.Column(db.Boolean, default=False, nullable=False)
    skip_briefing   = db.Column(db.Boolean, default=False, nullable=False)
    # Erzwingt eine neue Umbau-/Briefing-Gruppe an diesem Block, auch wenn
    # Disziplin+Klasse mit dem Vorgänger übereinstimmen (z.B. Klasse 3 mit
    # getrennten Briefings für Large/Intermediate und Medium/Small).
    force_new_group = db.Column(db.Boolean, default=False, nullable=False)
    # Manuelle Teilnehmerzahl für die Zeitplanung, falls noch keine (oder keine
    # vollständigen) Online-Anmeldungen im Portal vorliegen (z.B. extern organisierte
    # Events). Wenn gesetzt, hat sie Vorrang vor der aus Registration gezählten Zahl.
    participant_count_override = db.Column(db.Integer, nullable=True)
    # Verknüpfung zum fachlichen Lauf. Für "run"-Blöcke wird der Richter
    # kanonisch am EventRun gehalten (event_run.judge); der Block leitet ihn
    # daraus ab. Ersetzt den früheren fragilen Composite-Key-Match (discipline+
    # category+class_level), der u.a. is_final nicht unterscheiden konnte.
    event_run_id = db.Column(db.Integer, db.ForeignKey("event_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    # Direkter Richter für Blöcke OHNE EventRun-Verknüpfung (block_type=="final":
    # American/KO-Finale fasst mehrere Kategorien/Klassen in einem Block zusammen,
    # hat also keinen einzelnen fachlichen Lauf, braucht aber trotzdem einen
    # Richter im Zeitplan). Bei "run"-Blöcken bleibt der EventRun kanonisch;
    # judge_id wird dort nicht verwendet (siehe judge-Property).
    judge_id = db.Column(db.Integer, db.ForeignKey("judges.id"), nullable=True)
    title = db.Column(db.String(200), nullable=True)
    notes = db.Column(db.Text)
    sort_index = db.Column(db.Integer, index=True, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    event_run = db.relationship("EventRun")
    direct_judge = db.relationship("Judge", foreign_keys=[judge_id])

    @property
    def judge(self):
        """Richter dieses Blocks: bei "run"-Blöcken vom verknüpften EventRun
        abgeleitet; sonst (z.B. "final") der direkt am Block gesetzte Richter."""
        if self.event_run:
            return self.event_run.judge
        return self.direct_judge


@event.listens_for(Dog, "before_insert")
@event.listens_for(Dog, "before_update")
def _apply_dog_license_kind_defaults(mapper, connection, target):
    if target.license_kind and target.license_no:
        Dog._validate_license_format(target.license_kind, target.license_no)
    target.apply_license_kind_defaults()


# ---------------------------------------------------------------------------
# Richter
# ---------------------------------------------------------------------------

class Judge(db.Model):
    """TKAMO-Richter. ais_judge_id ist die offizielle AIS-Richternummer."""
    __tablename__ = "judges"

    id = db.Column(db.Integer, primary_key=True)
    ais_judge_id = db.Column(db.Integer, unique=True, nullable=True)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def __repr__(self):
        return f"<Judge {self.ais_judge_id} {self.full_name}>"


# ---------------------------------------------------------------------------
# ASMV-Stafette (vorbereitet — wird aktiviert wenn normale Turniere laufen)
# ---------------------------------------------------------------------------

class AsmvTeam(db.Model):
    """
    ASMV-Mannschaft für die Stafette.
    team_id ist die offizielle TKAMO ASMV-Mannschaftsnummer.
    """
    __tablename__ = "asmv_teams"

    id = db.Column(db.Integer, primary_key=True)
    team_id = db.Column(db.Integer, unique=True, nullable=False)
    name = db.Column(db.String(255), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=True)
    kategorie = db.Column(db.String(20), nullable=False)  # Large/Medium/Small
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    club = db.relationship("Club")
    members = db.relationship("AsmvTeamMember", back_populates="team",
                              cascade="all, delete-orphan")

    def __repr__(self):
        return f"<AsmvTeam {self.team_id} {self.name}>"


class AsmvTeamMember(db.Model):
    """Mitglied einer ASMV-Mannschaft (Person + Hund)."""
    __tablename__ = "asmv_team_members"
    __table_args__ = (
        db.UniqueConstraint("team_id", "person_id", name="uq_asmv_team_person"),
    )

    id = db.Column(db.Integer, primary_key=True)
    team_id = db.Column(db.Integer, db.ForeignKey("asmv_teams.id"), nullable=False)
    person_id = db.Column(db.Integer, db.ForeignKey("people.id"), nullable=False)
    dog_id = db.Column(db.Integer, db.ForeignKey("dogs.id"), nullable=True)
    is_substitute = db.Column(db.Boolean, default=False, nullable=False)

    team = db.relationship("AsmvTeam", back_populates="members")
    person = db.relationship("Person")
    dog = db.relationship("Dog")

    def __repr__(self):
        return f"<AsmvTeamMember team={self.team_id} person={self.person_id}>"


# ---------------------------------------------------------------------------
# Team-Challenge (generisches 2er-Team-Sonderformat, Erst-Ausgabe Edelweiss 2027)
# Konzept: KONZEPT_Team-Challenge.md
# ---------------------------------------------------------------------------

class Team(db.Model):
    """
    Ein 2er-Team im Team-Challenge-Format: zwei Registrations derselben
    Grössenkategorie, eine läuft Agility, die andere Jumping.

    level:          soft (Klasse 1+2) | expert (Klasse 3)
    external_id:    stabiler Round-Trip-Schlüssel (UUID) für das Sync mit der
                    AgilitySoftware (dort als team["external_id"]).
    source:         portal | software — wer das Team angelegt hat.

    Ein Hund/eine Registration darf pro Event nur in EINEM Team stecken; das
    lässt sich nicht als einzelner DB-Constraint ausdrücken (zwei Member-Spalten)
    und wird daher im Service validiert.
    """
    __tablename__ = "teams"
    __table_args__ = (
        CheckConstraint(
            "category_code in ('Small','Medium','Intermediate','Large')",
            name="ck_teams_category_code",
        ),
        CheckConstraint("level in ('soft','expert')", name="ck_teams_level"),
    )

    LEVELS = ["soft", "expert"]
    LEVEL_LABELS = {"soft": "Soft (Kl. 1+2)", "expert": "Expert (Kl. 3)"}
    CLASS_LEVELS_BY_LEVEL = {"soft": [1, 2], "expert": [3]}
    CATEGORIES = ["Small", "Medium", "Intermediate", "Large"]

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    external_id = db.Column(db.String(64), unique=True, nullable=False,
                            default=lambda: str(uuid.uuid4()))
    name = db.Column(db.String(200), nullable=True)
    category_code = db.Column(db.String(20), nullable=False)
    level = db.Column(db.String(10), nullable=False)
    member_agility_registration_id = db.Column(
        db.Integer, db.ForeignKey("registrations.id"), nullable=False)
    member_jumping_registration_id = db.Column(
        db.Integer, db.ForeignKey("registrations.id"), nullable=False)
    source = db.Column(db.String(10), default="portal", nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    event = db.relationship("Event")
    member_agility = db.relationship(
        "Registration", foreign_keys=[member_agility_registration_id])
    member_jumping = db.relationship(
        "Registration", foreign_keys=[member_jumping_registration_id])

    @property
    def level_label(self):
        return self.LEVEL_LABELS.get(self.level, self.level)

    def __repr__(self):
        return f"<Team {self.id} {self.category_code}/{self.level}>"


# ---------------------------------------------------------------------------
# Ranglisten-PDFs (hochgeladen von AgilitySoftware via API)
# ---------------------------------------------------------------------------

class ResultPDF(db.Model):
    """Ein von AgilitySoftware hochgeladenes Ranglisten-PDF für einen Lauf."""
    __tablename__ = "result_pdfs"

    id         = db.Column(db.Integer, primary_key=True)
    event_id   = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False, index=True)
    run_name   = db.Column(db.String(200), nullable=True)
    ring       = db.Column(db.String(50),  nullable=True)
    discipline = db.Column(db.String(30),  nullable=True)
    category_code = db.Column(db.String(20), nullable=True)
    class_level   = db.Column(db.Integer,    nullable=True)
    # PDFs mit eingebetteten Logos sprengen das MySQL-BLOB-Limit (64 KB) und
    # wurden dort stillschweigend abgeschnitten -> auf MEDIUMBLOB (16 MB) erweitern.
    pdf_data   = db.Column(
        db.LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql"),
        nullable=False,
    )
    is_final   = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    event = db.relationship("Event")

    def __repr__(self):
        return f"<ResultPDF event={self.event_id} run={self.run_name!r}>"


# ---------------------------------------------------------------------------
# Cup-System
# ---------------------------------------------------------------------------

class Cup(db.Model):
    """
    Eine Cup-Serie (z.B. Halloween Cup 2026), bestehend aus mehreren Meetings.

    Qualifikation: Pro Lauf (Discipline) wird eine konfigurierbare Anzahl
    Direktqualifikationen vergeben. Doppelqualifikation wird übersprungen.
    Titelverteidiger und Wildcards werden manuell gesetzt.
    Offene Plätze werden über einen Auffüller-Lauf auf die nächste 2er-Potenz gebracht.
    """
    __tablename__ = "cups"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    season = db.Column(db.Integer, nullable=False)        # z.B. 2026
    special_ruleset = db.Column(db.String(50), nullable=True)  # halloween_cup etc.
    description = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    # Qualifikations-Konfiguration
    title_defender_spots = db.Column(db.Integer, default=1, nullable=False)   # Titelverteidiger
    wildcard_spots = db.Column(db.Integer, default=0, nullable=False)         # Prüfungsleiter
    split_by_class = db.Column(db.Boolean, default=False, nullable=False)     # getrennt nach Klasse
    # Saison-Ranglisten-Konfiguration (Punktewertung über mehrere Meetings, z.B. WiMeSma)
    points_table = db.Column(db.Text, nullable=True)            # JSON {"1": 20, "2": 17, ...} Rang→Punkte
    count_best_meetings = db.Column(db.Integer, nullable=True)  # nur beste N Meetings werten (null = alle)
    standings_disciplines = db.Column(db.Text, nullable=True)   # JSON-Liste zählender Disziplinen (null = alle)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    cup_events = db.relationship(
        "CupEvent",
        back_populates="cup",
        order_by="CupEvent.meeting_no",
        cascade="all, delete-orphan",
    )
    qualification_runs = db.relationship(
        "CupQualificationRun",
        back_populates="cup",
        order_by="CupQualificationRun.run_order",
        cascade="all, delete-orphan",
    )
    qualified_teams = db.relationship(
        "CupQualifiedTeam",
        back_populates="cup",
        order_by="CupQualifiedTeam.category_code, CupQualifiedTeam.class_level, CupQualifiedTeam.id",
        cascade="all, delete-orphan",
    )
    allowed_organisers = db.relationship(
        "CupAllowedOrganiser",
        back_populates="cup",
        cascade="all, delete-orphan",
    )

    SPECIAL_RULESET_LABELS = {
        "halloween_cup": "Halloween Cup",
        "advents_cup": "Advents Cup",
        "edelweiss_challenge": "Edelweiss Challenge",
        "wimesma_cup": "WiMeSma-Cup",
    }

    # WiMeSma-Cup Punktetabelle — ECHTE Werte (Reglement wimesma.ch, Website wieder online
    # verifiziert 2026-06-26): Open + Jumping identisch, Rang 1..10 = 10..1. Agility zählt NICHT.
    # Klassen 1/2/3 separate Ranglisten → beim WiMeSma-Cup split_by_class = True setzen.
    WIMESMA_PLACEHOLDER_POINTS = {1: 10, 2: 9, 3: 8, 4: 7, 5: 6,
                                  6: 5, 7: 4, 8: 3, 9: 2, 10: 1}
    WIMESMA_DISCIPLINES = ["open", "jumping"]  # Agility zählt nicht für den WiMeSma-Cup

    def apply_wimesma_placeholder(self) -> None:
        """Belegt Punktetabelle + zählende Disziplinen mit den WiMeSma-Platzhalterwerten,
        sofern noch nichts gesetzt ist. Überschreibt manuelle Eingaben nicht."""
        import json
        if not self.points_table:
            self.points_table = json.dumps(
                {str(k): v for k, v in self.WIMESMA_PLACEHOLDER_POINTS.items()})
        if not self.standings_disciplines:
            self.standings_disciplines = json.dumps(self.WIMESMA_DISCIPLINES)

    @property
    def points_map(self) -> dict:
        """Rang→Punkte aus points_table (JSON). Leeres Dict wenn nicht/ungültig gesetzt."""
        import json
        if not self.points_table:
            return {}
        try:
            raw = json.loads(self.points_table)
        except (ValueError, TypeError):
            return {}
        out = {}
        for k, v in (raw or {}).items():
            try:
                out[int(k)] = int(v)
            except (ValueError, TypeError):
                continue
        return out

    def points_for_rank(self, rank) -> int:
        """Punkte für eine Platzierung. 0 wenn Rang nicht in der Tabelle (z.B. ausserhalb Top-N)."""
        if rank is None:
            return 0
        try:
            return self.points_map.get(int(rank), 0)
        except (ValueError, TypeError):
            return 0

    @property
    def counting_disciplines(self) -> set | None:
        """Disziplinen (lowercased), die in die Saisonwertung zählen.
        None = alle zählen. Beispiel WiMeSma: {'open', 'jumping'} → Agility zählt nicht."""
        import json
        if not self.standings_disciplines:
            return None
        try:
            lst = json.loads(self.standings_disciplines)
        except (ValueError, TypeError):
            return None
        normed = {str(d).strip().lower() for d in (lst or []) if str(d).strip()}
        return normed or None

    def discipline_counts(self, discipline) -> bool:
        """True wenn ein Lauf dieser Disziplin in die Saisonwertung zählt."""
        counting = self.counting_disciplines
        if counting is None:
            return True
        return (discipline or "").strip().lower() in counting

    @property
    def restricts_organisers(self) -> bool:
        """True wenn nur bestimmte Vereine diesen Cup durchführen dürfen."""
        return len(self.allowed_organisers) > 0

    @property
    def allowed_club_ids(self) -> set:
        return {ao.club_id for ao in self.allowed_organisers}

    def allows_club(self, club_id) -> bool:
        """True wenn kein Restriction oder Verein in der Erlaubnisliste."""
        if not self.restricts_organisers:
            return True
        return club_id in self.allowed_club_ids

    def __repr__(self):
        return f"<Cup {self.name!r} {self.season}>"


class CupAllowedOrganiser(db.Model):
    """
    Erlaubter Veranstalter-Verein für einen Cup.
    Falls für einen Cup keine Einträge vorhanden: alle Vereine erlaubt.
    Falls mindestens ein Eintrag vorhanden: nur diese Vereine erlaubt.
    """
    __tablename__ = "cup_allowed_organisers"
    __table_args__ = (
        db.UniqueConstraint("cup_id", "club_id", name="uq_cup_allowed_org"),
    )

    id      = db.Column(db.Integer, primary_key=True)
    cup_id  = db.Column(db.Integer, db.ForeignKey("cups.id"), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=False)

    cup  = db.relationship("Cup", back_populates="allowed_organisers")
    club = db.relationship("Club")

    def __repr__(self):
        return f"<CupAllowedOrganiser cup={self.cup_id} club={self.club_id}>"


class SpecialRulesetAllowedClub(db.Model):
    """
    Erlaubter Verein für ein Spezialturnier-Ruleset (z.B. edelweiss_challenge),
    unabhängig von einer konkreten Cup-Saison.

    Falls für ein Ruleset keine Einträge vorhanden: alle Vereine dürfen Turniere
    mit diesem Ruleset anlegen. Falls mindestens ein Eintrag vorhanden: nur diese
    Vereine dürfen es (Superadmin ist davon immer ausgenommen).
    """
    __tablename__ = "special_ruleset_allowed_clubs"
    __table_args__ = (
        db.UniqueConstraint("ruleset", "club_id", name="uq_special_ruleset_allowed_club"),
    )

    id      = db.Column(db.Integer, primary_key=True)
    ruleset = db.Column(db.String(50), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey("clubs.id"), nullable=False)

    club = db.relationship("Club")

    def __repr__(self):
        return f"<SpecialRulesetAllowedClub ruleset={self.ruleset!r} club={self.club_id}>"


class CupEvent(db.Model):
    """Verknüpft ein Event mit einem Cup (als Meeting Nr. X)."""
    __tablename__ = "cup_events"
    __table_args__ = (
        db.UniqueConstraint("cup_id", "event_id", name="uq_cup_events_cup_event"),
    )

    id = db.Column(db.Integer, primary_key=True)
    cup_id = db.Column(db.Integer, db.ForeignKey("cups.id"), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    meeting_no = db.Column(db.Integer, nullable=False)  # 1, 2, 3 …
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    cup = db.relationship("Cup", back_populates="cup_events")
    event = db.relationship("Event")

    def __repr__(self):
        return f"<CupEvent cup={self.cup_id} event={self.event_id} meeting={self.meeting_no}>"


class CupQualificationRun(db.Model):
    """
    Konfiguriert einen Qualifikationslauf innerhalb eines Cups.

    spots_json: Plätze pro Kategorie als JSON-Objekt.
      z.B. {"Large": 5, "Intermediate": 3, "Medium": 3, "Small": 3}
      Falls null → spots (Integer) gilt für alle Kategorien gleich.

    split_by_class: True = Klassen separat auswerten (Agility/Jumping).
                    False = alle Klassen zusammen (Tunnellauf).

    Doppelqualifikation: bereits qualifizierte Teams werden übersprungen,
    das nächste noch nicht qualifizierte Team rückt nach.
    """
    __tablename__ = "cup_qualification_runs"

    id = db.Column(db.Integer, primary_key=True)
    cup_id = db.Column(db.Integer, db.ForeignKey("cups.id"), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    discipline = db.Column(db.String(30), nullable=False)       # agility / jumping / open / tunnel
    spots = db.Column(db.Integer, nullable=False, default=1)    # Plätze (einheitlich, Fallback)
    spots_json = db.Column(db.Text, nullable=True)              # JSON: {"Large": 5, "Intermediate": 3, ...}
    split_by_class = db.Column(db.Boolean, default=False, nullable=False)  # Klassen separat?
    run_order = db.Column(db.Integer, nullable=False)           # Auswertungsreihenfolge
    is_fillup = db.Column(db.Boolean, default=False, nullable=False)  # Auffüller-Lauf
    label = db.Column(db.String(100), nullable=True)            # z.B. "Tunnellauf Freitag"
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    cup = db.relationship("Cup", back_populates="qualification_runs")
    event = db.relationship("Event")

    DISCIPLINE_LABELS = {
        "agility": "Agility", "jumping": "Jumping",
        "open": "Open", "tunnel": "Tunnellauf",
    }

    @property
    def spots_per_category(self) -> dict[str, int]:
        """Gibt die Plätze pro Kategorie zurück."""
        import json
        if self.spots_json:
            try:
                return json.loads(self.spots_json)
            except (ValueError, TypeError):
                pass
        return {}  # leer = einheitlich via self.spots

    def spots_for_category(self, category_code: str) -> int:
        """Plätze für eine bestimmte Kategorie."""
        per_cat = self.spots_per_category
        return per_cat.get(category_code, self.spots)

    @property
    def display_label(self) -> str:
        if self.label:
            return self.label
        disc = self.DISCIPLINE_LABELS.get(self.discipline, self.discipline.capitalize())
        event_name = self.event.name if self.event else f"Event {self.event_id}"
        return f"{disc} – {event_name}"

    def __repr__(self):
        return f"<CupQualificationRun cup={self.cup_id} discipline={self.discipline!r} order={self.run_order}>"


class CupQualifiedTeam(db.Model):
    """
    Ein qualifiziertes Team für das Cup-Finale.

    qualification_source:
      'run'            – qualifiziert durch einen Qualifikationslauf
      'title_defender' – Titelverteidiger (gesetzt)
      'wildcard'       – Prüfungsleiter-Wildcard
      'fillup'         – Auffüller bis zur 2er-Potenz
    """
    __tablename__ = "cup_qualified_teams"

    SOURCE_RUN = 'run'
    SOURCE_TITLE_DEFENDER = 'title_defender'
    SOURCE_WILDCARD = 'wildcard'
    SOURCE_FILLUP = 'fillup'

    SOURCE_LABELS = {
        'run': 'Qualifikationslauf',
        'title_defender': 'Titelverteidiger',
        'wildcard': 'Wildcard (Prüfungsleiter)',
        'fillup': 'Auffüller',
    }

    id = db.Column(db.Integer, primary_key=True)
    cup_id = db.Column(db.Integer, db.ForeignKey("cups.id"), nullable=False)
    category_code = db.Column(db.String(20), nullable=False)   # Small / Medium / ...
    class_level = db.Column(db.Integer, nullable=True)         # 1/2/3 oder null
    dog_name = db.Column(db.String(120), nullable=False)
    handler_name = db.Column(db.String(120), nullable=False)
    license_no = db.Column(db.String(50), nullable=True)       # Lizenz für Titelverteidiger-Erkennung
    qualification_source = db.Column(db.String(20), nullable=False)
    qual_run_id = db.Column(db.Integer, db.ForeignKey("cup_qualification_runs.id"), nullable=True)
    qualified_rank = db.Column(db.Integer, nullable=True)      # Platz im Qualilauf
    seeding_note = db.Column(db.String(200), nullable=True)    # Notiz (Wildcard/Titelv.)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    cup = db.relationship("Cup", back_populates="qualified_teams")
    qual_run = db.relationship("CupQualificationRun")

    @property
    def source_label(self) -> str:
        base = self.SOURCE_LABELS.get(self.qualification_source, self.qualification_source)
        if self.qual_run and self.qual_run.display_label:
            return f"{base}: {self.qual_run.display_label}"
        return base

    def __repr__(self):
        return f"<CupQualifiedTeam {self.dog_name!r} src={self.qualification_source!r}>"


class CupFinal(db.Model):
    """
    Finale eines Cups für eine bestimmte Gruppe (Kategorie + Klasse).

    KO-System: Teilnehmer erhalten Losnummern. Höchste vs. Tiefste Nummer.
    Jedes Duell: 2 Läufe, Zeit + Straffsekunden (Fehler/Verweigerung: +2s, DQ: +5s).
    Geringere Gesamtzeit gewinnt.

    Halbfinale-Sonderregel: Beide Sieger ins Finale um Platz 1,
    beide Verlierer ins Finale um Platz 3.
    """
    __tablename__ = "cup_finals"

    id = db.Column(db.Integer, primary_key=True)
    cup_id = db.Column(db.Integer, db.ForeignKey("cups.id"), nullable=False)
    group_label = db.Column(db.String(100), nullable=False)  # z.B. "Small – Klasse 1"
    category_code = db.Column(db.String(20), nullable=False)
    class_level = db.Column(db.Integer, nullable=True)
    is_published = db.Column(db.Boolean, default=False, nullable=False)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    cup = db.relationship("Cup")
    participants = db.relationship(
        "CupFinalParticipant",
        back_populates="final",
        order_by="CupFinalParticipant.draw_number",
        cascade="all, delete-orphan",
    )
    matchups = db.relationship(
        "CupFinalMatchup",
        back_populates="final",
        order_by="CupFinalMatchup.round_no, CupFinalMatchup.matchup_no",
        cascade="all, delete-orphan",
    )

    def __repr__(self):
        return f"<CupFinal cup={self.cup_id} group={self.group_label!r}>"


class CupFinalParticipant(db.Model):
    """Teilnehmer im Finale mit Losnummer."""
    __tablename__ = "cup_final_participants"

    id = db.Column(db.Integer, primary_key=True)
    final_id = db.Column(db.Integer, db.ForeignKey("cup_finals.id"), nullable=False)
    dog_name = db.Column(db.String(120), nullable=False)
    handler_name = db.Column(db.String(120), nullable=False)
    license_no = db.Column(db.String(50), nullable=True)       # Lizenz für Titelverteidiger-Erkennung
    qualifying_points = db.Column(db.Integer, default=0, nullable=False)
    draw_number = db.Column(db.Integer, nullable=True)  # Losnummer (wird gezogen)
    seeding_rank = db.Column(db.Integer, nullable=True)  # Ranglisten-Platz aus Qualifikation
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    final = db.relationship("CupFinal", back_populates="participants")

    def __repr__(self):
        return f"<CupFinalParticipant {self.dog_name!r} draw={self.draw_number}>"


class CupFinalMatchup(db.Model):
    """
    Ein Duell im KO-System.

    round_no: 1 = Achtelfinale, 2 = Viertelfinale, 3 = Halbfinale, 4 = Finale (Platz 1+3)
    matchup_no: Duell-Nummer innerhalb einer Runde
    matchup_type: 'winner' (normal), 'third_place' (Platz 3 Finale)

    Zeit-Berechnung:
      time_total = time_run1 + time_run2
      + faults * 2 + refusals * 2 + (5 wenn disqualified)
    """
    __tablename__ = "cup_final_matchups"

    id = db.Column(db.Integer, primary_key=True)
    final_id = db.Column(db.Integer, db.ForeignKey("cup_finals.id"), nullable=False)
    round_no = db.Column(db.Integer, nullable=False)
    matchup_no = db.Column(db.Integer, nullable=False)
    matchup_type = db.Column(db.String(20), default='winner', nullable=False)  # winner / third_place

    # Teilnehmer A (höhere Losnummer)
    participant_a_id = db.Column(db.Integer, db.ForeignKey("cup_final_participants.id"), nullable=True)
    a_time1 = db.Column(db.Float, nullable=True)
    a_time2 = db.Column(db.Float, nullable=True)
    a_faults = db.Column(db.Integer, default=0, nullable=True)
    a_refusals = db.Column(db.Integer, default=0, nullable=True)
    a_disqualified = db.Column(db.Boolean, default=False, nullable=True)

    # Teilnehmer B (tiefere Losnummer)
    participant_b_id = db.Column(db.Integer, db.ForeignKey("cup_final_participants.id"), nullable=True)
    b_time1 = db.Column(db.Float, nullable=True)
    b_time2 = db.Column(db.Float, nullable=True)
    b_faults = db.Column(db.Integer, default=0, nullable=True)
    b_refusals = db.Column(db.Integer, default=0, nullable=True)
    b_disqualified = db.Column(db.Boolean, default=False, nullable=True)

    # Rückzug (Forfeit): welcher Teilnehmer hat sich zurückgezogen?
    forfeit_participant_id = db.Column(db.Integer, db.ForeignKey("cup_final_participants.id"), nullable=True)

    # Ergebnis
    winner_id = db.Column(db.Integer, db.ForeignKey("cup_final_participants.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    final = db.relationship("CupFinal", back_populates="matchups")
    participant_a = db.relationship("CupFinalParticipant", foreign_keys=[participant_a_id])
    participant_b = db.relationship("CupFinalParticipant", foreign_keys=[participant_b_id])
    forfeit_participant = db.relationship("CupFinalParticipant", foreign_keys=[forfeit_participant_id])
    winner = db.relationship("CupFinalParticipant", foreign_keys=[winner_id])

    PENALTY_FAULT = 2.0       # Sekunden pro Fehler
    PENALTY_REFUSAL = 2.0     # Sekunden pro Verweigerung
    PENALTY_DQ = 5.0          # Straffsekunden bei Disqualifikation

    def _total_time(self, t1, t2, faults, refusals, dq) -> float | None:
        """Berechnet die Gesamtzeit mit Straffsekunden."""
        if t1 is None or t2 is None:
            return None
        total = t1 + t2
        total += (faults or 0) * self.PENALTY_FAULT
        total += (refusals or 0) * self.PENALTY_REFUSAL
        if dq:
            total += self.PENALTY_DQ
        return round(total, 3)

    @property
    def a_total_time(self) -> float | None:
        return self._total_time(self.a_time1, self.a_time2,
                                self.a_faults, self.a_refusals, self.a_disqualified)

    @property
    def b_total_time(self) -> float | None:
        return self._total_time(self.b_time1, self.b_time2,
                                self.b_faults, self.b_refusals, self.b_disqualified)

    @property
    def is_forfeit(self) -> bool:
        return self.forfeit_participant_id is not None

    @property
    def computed_winner_id(self) -> int | None:
        """Ermittelt den Gewinner anhand der Gesamtzeiten oder Rückzug."""
        # Rückzug: Gegner gewinnt automatisch
        if self.forfeit_participant_id == self.participant_a_id:
            return self.participant_b_id
        if self.forfeit_participant_id == self.participant_b_id:
            return self.participant_a_id
        # Normale Zeitauswertung
        a = self.a_total_time
        b = self.b_total_time
        if a is None or b is None:
            return None
        if a < b:
            return self.participant_a_id
        if b < a:
            return self.participant_b_id
        return None  # Gleichstand

    def __repr__(self):
        return (f"<CupFinalMatchup final={self.final_id} "
                f"round={self.round_no} matchup={self.matchup_no}>")


class CupFinalResult(db.Model):
    """Schlussrangliste eines Finales."""
    __tablename__ = "cup_final_results"

    id = db.Column(db.Integer, primary_key=True)
    final_id = db.Column(db.Integer, db.ForeignKey("cup_finals.id"), nullable=False)
    participant_id = db.Column(db.Integer, db.ForeignKey("cup_final_participants.id"), nullable=False)
    final_rank = db.Column(db.Integer, nullable=False)  # 1, 2, 3, 4 …
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    final = db.relationship("CupFinal")
    participant = db.relationship("CupFinalParticipant")


# ---------------------------------------------------------------------------
# WM-Qualifikation (WMQ) — Kontrolle/Verifikation der TKAMO-Ergebnisse
# ---------------------------------------------------------------------------

class WmQualiRanking(db.Model):
    """
    WM-Qualifikation Ranking: Importierte TKAMO-Ergebnisse zur Kontrolle.

    Portal importiert TKAMO-Ergebnisse (PDF/CSV), validiert sie und speichert
    zur Verifikation. TKAMO macht die echte Auswertung; Portal ist nur Kontroll-
    system (wegen historischer TKAMO-Fehler).

    Felder:
    - team_license: SKG-Lizenz des Hundes
    - qualification_status: QUALIFIED | RESERVE | WITHDRAWN | REVOKED
    - validation_status: OK | FLAGGED | APPROVED | MANUALLY_MODIFIED
    - Validierungs-Flags setzen während Import/Review
    """
    __tablename__ = "wm_quali_rankings"
    __table_args__ = (
        db.UniqueConstraint("season", "team_license", "category",
                           name="uq_wm_quali_team_per_season"),
    )

    id = db.Column(db.Integer, primary_key=True)
    season = db.Column(db.Integer, nullable=False)  # z.B. 2027
    team_license = db.Column(db.String(50), nullable=False)  # SKG-Lizenz
    dog_name = db.Column(db.String(120), nullable=True)
    handler_name = db.Column(db.String(120), nullable=True)
    category = db.Column(db.String(1), nullable=False)  # S | M | I | L

    # TKAMO-Ergebnisse
    total_points = db.Column(db.Float, nullable=True)  # Gesamtpunkte
    aggregate_rank = db.Column(db.Integer, nullable=True)  # Rang in Kategorie
    is_reserve = db.Column(db.Boolean, default=False, nullable=False)

    # Status
    qualification_status = db.Column(
        db.Enum(WmQualiStatus, name="wm_quali_status"),
        default=WmQualiStatus.QUALIFIED,
        nullable=False
    )
    validation_status = db.Column(
        db.Enum(WmQualiValidationStatus, name="wm_quali_validation_status"),
        default=WmQualiValidationStatus.OK,
        nullable=False
    )

    # Validierungs-Flags (JSON: array von Issue-Codes)
    validation_issues = db.Column(db.Text, nullable=True)  # JSON: ["FAULT_CUTOFF", ...]
    validation_notes = db.Column(db.Text, nullable=True)  # Freitext Admin-Notizen

    # Audit
    imported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    imported_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                          onupdate=datetime.utcnow, nullable=False)

    imported_by = db.relationship("User", foreign_keys=[imported_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])

    def __repr__(self):
        return f"<WmQualiRanking {self.season}/{self.category} {self.team_license} rank={self.aggregate_rank}>"


class SaoRanking(db.Model):
    """
    SAO (Swiss Agility Open) Ranking — importierte TKAMO-Ergebnisse zur Kontrolle.

    Analog zu WmQualiRanking, aber mit Alters-Kategorie (Ü55/Ü65) ZUSÄTZLICH zur
    Grösse (S/M/I/L). Das ist der FCI-Senioren-Wettbewerb (ex SOAWC).

    Portal rechnet KEINE Punkte — die offizielle Auswertung macht die TKAMO. Portal
    ist reine Kontroll-/Validierungs-Ebene: TKAMO-Ergebnisse importieren, auf Daten-
    Integrität prüfen, zur Verifikation anzeigen (wegen historischer TKAMO-Fehler).

    Felder:
    - team_license: SKG-Lizenz des Hundes
    - age_bracket: 'UE55' (Ü55) | 'UE65' (Ü65)  — SAO-spezifisch
    - category:    S | M | I | L
    - qualification_status / validation_status: siehe Enums (mit WMQ geteilt)
    """
    __tablename__ = "sao_rankings"
    __table_args__ = (
        db.UniqueConstraint("season", "team_license", "category", "age_bracket",
                           name="uq_sao_team_per_season"),
    )

    # Alters-Kategorien: Code (ASCII, für URL/Filter) -> Anzeige-Label
    AGE_BRACKETS = {"UE55": "Ü55", "UE65": "Ü65"}

    id = db.Column(db.Integer, primary_key=True)
    season = db.Column(db.Integer, nullable=False)  # z.B. 2027
    team_license = db.Column(db.String(50), nullable=False)  # SKG-Lizenz
    dog_name = db.Column(db.String(120), nullable=True)
    handler_name = db.Column(db.String(120), nullable=True)
    category = db.Column(db.String(1), nullable=False)  # S | M | I | L
    age_bracket = db.Column(db.String(8), nullable=False)  # UE55 | UE65

    # TKAMO-Ergebnisse
    total_points = db.Column(db.Float, nullable=True)  # Gesamt-Fehlerpunkte bzw. Punkte
    aggregate_rank = db.Column(db.Integer, nullable=True)  # Rang in Kat+Altersklasse
    is_reserve = db.Column(db.Boolean, default=False, nullable=False)

    # Status (Enums mit WMQ geteilt — identische Semantik)
    qualification_status = db.Column(
        db.Enum(WmQualiStatus, name="sao_status"),
        default=WmQualiStatus.QUALIFIED,
        nullable=False
    )
    validation_status = db.Column(
        db.Enum(WmQualiValidationStatus, name="sao_validation_status"),
        default=WmQualiValidationStatus.OK,
        nullable=False
    )

    # Validierungs-Flags (JSON: array von Issue-Dicts)
    validation_issues = db.Column(db.Text, nullable=True)
    validation_notes = db.Column(db.Text, nullable=True)  # Freitext Admin-Notizen

    # Audit
    imported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    imported_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                          onupdate=datetime.utcnow, nullable=False)

    imported_by = db.relationship("User", foreign_keys=[imported_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])

    @property
    def age_bracket_label(self):
        return self.AGE_BRACKETS.get(self.age_bracket, self.age_bracket)

    def __repr__(self):
        return (f"<SaoRanking {self.season}/{self.age_bracket}/{self.category} "
                f"{self.team_license} rank={self.aggregate_rank}>")

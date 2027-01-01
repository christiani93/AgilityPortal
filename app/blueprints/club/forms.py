from flask_babel import lazy_gettext as _
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, SelectField, SelectMultipleField, DateField, IntegerField, TextAreaField, BooleanField, DecimalField
from wtforms.widgets import ListWidget, CheckboxInput
from wtforms.validators import DataRequired, Email, Length, EqualTo, Optional, NumberRange
from app.ioc_codes import IOC_COUNTRIES

# Choices fürs Nationalitäts-Dropdown (IOC-Codes, leere Option zuerst = optional).
_NATIONALITY_CHOICES = [("", "—")] + IOC_COUNTRIES


class AddUserForm(FlaskForm):
    first_name = StringField(_("Vorname"), validators=[DataRequired(), Length(max=100)])
    last_name = StringField(_("Nachname"), validators=[DataRequired(), Length(max=100)])
    email = StringField(_("E-Mail"), validators=[DataRequired(), Email(), Length(max=255)])
    role = SelectField(
        _("Rolle"),
        choices=[("handler", _("Mitglied / Hundeführer"))],
        default="handler",
    )
    password = PasswordField(
        _("Passwort"),
        validators=[DataRequired(), Length(min=8, message=_("Mindestens 8 Zeichen."))],
    )
    password2 = PasswordField(
        _("Passwort bestätigen"),
        validators=[DataRequired(), EqualTo("password", message=_("Passwörter stimmen nicht überein."))],
    )
    submit = SubmitField(_("Benutzer erstellen"))


class ChangePasswordForm(FlaskForm):
    password = PasswordField(
        _("Neues Passwort"),
        validators=[DataRequired(), Length(min=8, message=_("Mindestens 8 Zeichen."))],
    )
    password2 = PasswordField(
        _("Passwort bestätigen"),
        validators=[DataRequired(), EqualTo("password", message=_("Passwörter stimmen nicht überein."))],
    )
    submit = SubmitField(_("Passwort ändern"))


# ---------------------------------------------------------------------------
# Turnier
# ---------------------------------------------------------------------------

class EventForm(FlaskForm):
    ais_turniernummer       = IntegerField(_("Turnier-ID (AIS)"), validators=[Optional()])
    ais_turniernummer_extra = StringField(_("Weitere AIS-Nummern (Mehrtage-Event)"), validators=[Optional(), Length(max=255)])
    name = StringField(_("Turniername"), validators=[DataRequired(), Length(max=200)])
    location = StringField(_("Ort / Adresse"), validators=[Optional(), Length(max=200)])
    starts_at = DateField(_("Von (Datum)"), validators=[DataRequired()])
    ends_at = DateField(_("Bis (Datum)"), validators=[Optional()])
    registration_open_at = DateField(_("Meldebeginn"), validators=[Optional()])
    registration_close_at = DateField(_("Nennschluss"), validators=[Optional()])
    registration_external = BooleanField(_("Anmeldung läuft über externes Portal"))
    registration_url = StringField(_("Link zum externen Anmeldeportal"), validators=[Optional(), Length(max=500)])
    pruefungsleiter = StringField(_("Prüfungsleiter"), validators=[Optional(), Length(max=255)])
    max_participants = IntegerField(_("Max. Starter"), validators=[Optional(), NumberRange(min=1)])
    entry_fee = DecimalField(_("Startgeld (CHF)"), validators=[Optional(), NumberRange(min=0)], places=2)
    # Zuschläge pro Sonderwertung (additiv). Nur relevant, wenn das Event die
    # jeweilige Wertung anbietet (has_evaluation / allows_fmbb).
    surcharge_skbs_sm = DecimalField(_("Zuschlag SKBS-SM (CHF)"), validators=[Optional(), NumberRange(min=0)], places=2)
    surcharge_fmbb    = DecimalField(_("Zuschlag FMBB (CHF)"), validators=[Optional(), NumberRange(min=0)], places=2)
    surcharge_bccs_sm = DecimalField(_("Zuschlag BCCS-SM (CHF)"), validators=[Optional(), NumberRange(min=0)], places=2)
    allows_bitches_in_season = BooleanField(_("Läufige Hündinnen erlaubt"))
    bitches_in_season_start_last = BooleanField(_("Läufige Hündinnen starten am Schluss der Kategorie"))
    notes_public = TextAreaField(_("Bemerkungen (öffentlich)"), validators=[Optional()])
    is_test = BooleanField(_("Testveranstaltung (nicht öffentlich sichtbar)"))
    special_ruleset = SelectField(
        _("Spezialturnier / Zusatzreglement"),
        choices=[
            ("", _("— Kein Spezialturnier —")),
            ("halloween_cup", "Halloween Cup"),
            ("advents_cup", "Advents Cup"),
            ("edelweiss_challenge", "Edelweiss Challenge"),
        ],
        validators=[Optional()],
    )
    # Bestätigungs-Policy dieses Events (leer = Veranstalter-Standard übernehmen)
    confirmation_policy = SelectField(
        _("Startplatz-Bestätigung"),
        choices=[
            ("", _("Standard des Veranstalters")),
            ("AUTO", _("Sofort bestätigt (mit der Anmeldung)")),
            ("ON_PAYMENT", _("Erst nach Zahlungseingang")),
            ("AFTER_DEADLINE", _("Zuteilung & Zahlung nach Anmeldeschluss (Warteliste)")),
        ],
        validators=[Optional()],
    )
    # Nur bei AFTER_DEADLINE relevant: Frist (Tage) ab Zuteilung zum Zahlen.
    payment_deadline_days = IntegerField(
        _("Zahlungsfrist nach Zuteilung (Tage)"),
        validators=[Optional(), NumberRange(min=1, max=90)],
        default=7,
    )

    # Nur für Superadmin befüllt — choices werden in der Route gesetzt
    club_id = SelectField(_("Verein"), coerce=int, validators=[Optional()])

    # Sonderwertungen: Superadmin-only, via JavaScript versteckt wenn nicht Superadmin
    # Werden als Checkboxen angezeigt, gespeichert als kommagetrennte Codes
    evaluations = BooleanField(_("SKBS-Schweizermeisterschaft"), default=False)
    evaluations_fmbb = BooleanField(_("FMBB-WM-Qualifikation"), default=False)
    evaluations_bccs = BooleanField(_("BCCS-Schweizermeisterschaft"), default=False)

    submit = SubmitField(_("Speichern"))


class EventRunForm(FlaskForm):
    run_type = SelectField(
        _("Typ"),
        choices=[
            ("agility", _("Agility")),
            ("jumping", _("Jumping")),
            ("open", _("Open")),
            ("tunnel", _("Tunnellauf")),
        ],
    )
    category = SelectField(
        _("Kategorie"),
        choices=[
            ("L", _("Large (L)")),
            ("I", _("Intermediate (I)")),
            ("M", _("Medium (M)")),
            ("S", _("Small (S)")),
            # Leerer Wert → Kategorie gemischt (category=NULL). Die Klasse wird
            # unabhängig davon über die Checkboxen / "Klassen gemischt" bestimmt.
            ("", _("— Alle Kategorien (gemischt) —")),
        ],
    )
    # class_level ist Optional: bei "Klassen gemischt" wird class_level=NULL
    # gesetzt. Sonst erzwingt die Route (event_run_add) mindestens eine Klasse.
    class_level = SelectMultipleField(
        _("Klasse(n)"),
        choices=[("1", _("Klasse 1")), ("2", _("Klasse 2")), ("3", _("Klasse 3"))],
        coerce=int,
        default=["1"],
        validators=[Optional()],
        widget=ListWidget(prefix_label=False),
        option_widget=CheckboxInput(),
    )
    # Alle Klassen in EINEM Lauf zusammenfassen (class_level=NULL). Zusammen mit
    # einer echten Kategorie ergibt das den "Open Best of Day pro Kategorie".
    class_mixed = BooleanField(
        _("Klassen gemischt (ein Lauf)"),
        default=False,
    )
    is_final = BooleanField(
        _("Final-Lauf (Spezialturnier)"),
        default=False,
    )
    # Freier Zusatztext fürs Lauf-Label, v.a. für Open-/Spiel-Läufe.
    label_suffix = StringField(
        _("Zusatz (optional)"),
        validators=[Optional(), Length(max=80)],
    )
    submit = SubmitField(_("Lauf hinzufügen"))


# ---------------------------------------------------------------------------
# Anfragen an Superadmin
# ---------------------------------------------------------------------------

class JudgeRequestForm(FlaskForm):
    judge_ais_id = IntegerField(_("AIS-Nr. (falls bekannt)"), validators=[Optional()])
    judge_first_name = StringField(_("Vorname"), validators=[DataRequired(), Length(max=100)])
    judge_last_name = StringField(_("Nachname"), validators=[DataRequired(), Length(max=100)])
    note = TextAreaField(_("Bemerkung"), validators=[Optional()])
    submit = SubmitField(_("Anfrage senden"))


class ClubRequestForm(FlaskForm):
    club_vereinsnummer = StringField(_("SKG-Vereinsnummer"), validators=[DataRequired(), Length(max=20)])
    club_name = StringField(_("Vereinsname"), validators=[DataRequired(), Length(max=255)])
    note = TextAreaField(_("Bemerkung"), validators=[Optional()])
    submit = SubmitField(_("Anfrage senden"))


# ---------------------------------------------------------------------------
# Teilnehmer: eigene Angaben
# ---------------------------------------------------------------------------

class ProfileForm(FlaskForm):
    first_name = StringField(_("Vorname"), validators=[DataRequired(), Length(max=100)])
    last_name = StringField(_("Nachname"), validators=[DataRequired(), Length(max=100)])
    phone = StringField(_("Telefon"), validators=[Optional(), Length(max=50)])
    # Adresse + Nationalität (SW-Guide M-03 / Tierschutzliste M-10). Optional, damit
    # bestehende Profile ohne Zwangsnachtrag gespeichert werden können.
    street = StringField(_("Strasse / Nr."), validators=[Optional(), Length(max=160)])
    postal_code = StringField(_("PLZ"), validators=[Optional(), Length(max=20)])
    city = StringField(_("Ort"), validators=[Optional(), Length(max=120)])
    nationality = SelectField(_("Nationalität"), choices=_NATIONALITY_CHOICES, validators=[Optional()])
    # Verein des Läufers (pro Läufer). choices werden in der Route gesetzt;
    # 0 = kein Verein.
    club_id = SelectField(_("Verein"), coerce=int, validators=[Optional()])
    # Franz. Zusatzangaben (nur relevant fuer Teilnehmer mit auslaendischer Lizenz,
    # fuers offizielle CNEAC-Ergebnisformular). Alle optional.
    fr_license_no = StringField(_("N° licence (franz. Läuferlizenz)"), validators=[Optional(), Length(max=50)])
    fr_club = StringField(_("Club (franz. Verein)"), validators=[Optional(), Length(max=120)])
    fr_regionale = StringField(_("Régionale"), validators=[Optional(), Length(max=120)])
    # Newsletter-Abos werden nicht mehr über ein einzelnes Formularfeld gesteuert,
    # sondern pro Thema (Veranstalter/Ort) via NewsletterSubscription — im Profil
    # verwaltet über dynamische nl_sub_<id>-Checkboxen (siehe Route profile_edit).
    submit = SubmitField(_("Speichern"))


class HandlerForm(FlaskForm):
    """Weiterer Läufer/Hundeführer, den ein Konto verwaltet (z.B. Familie mit
    gemeinsamer Mailadresse)."""
    first_name = StringField(_("Vorname"), validators=[DataRequired(), Length(max=100)])
    last_name = StringField(_("Nachname"), validators=[DataRequired(), Length(max=100)])
    phone = StringField(_("Telefon"), validators=[Optional(), Length(max=50)])
    club_id = SelectField(_("Verein"), coerce=int, validators=[Optional()])
    fr_license_no = StringField(_("N° licence (franz. Läuferlizenz)"), validators=[Optional(), Length(max=50)])
    fr_club = StringField(_("Club (franz. Verein)"), validators=[Optional(), Length(max=120)])
    fr_regionale = StringField(_("Régionale"), validators=[Optional(), Length(max=120)])
    submit = SubmitField(_("Läufer speichern"))


# ---------------------------------------------------------------------------
# Teilnehmer: Hunde & Anmeldung
# ---------------------------------------------------------------------------

class DogForm(FlaskForm):
    name = StringField(_("Hundename"), validators=[DataRequired(), Length(max=120)])
    breed = StringField(_("Rasse"), validators=[Optional(), Length(max=120)])
    # Geschlecht ist eine allgemeine Hunde-Eigenschaft (fuer alle Laender), nicht
    # mehr nur FR. Wird ins Event-Paket exportiert (sexe).
    sex = SelectField(_("Geschlecht"), choices=[("", "—"), ("M", _("Rüde (M)")), ("F", _("Hündin (F)"))], validators=[Optional()])
    # Lizenz-Typ bestimmt gleichzeitig das Land: CH, oder auslaendisch mit
    # laenderspezifischen Zusatzfeldern (FRA=CNEAC, DEU=VDH) bzw. ein anderes
    # Ausland. Der eigentliche DB-Enum kennt nur CH/FOREIGN — das Mapping passiert
    # in der Route; das Landeskuerzel landet im Lizenz-Praefix (FRA-/DEU-).
    license_kind = SelectField(
        _("Lizenz-Typ"),
        choices=[
            ("CH", _("Schweiz (CH)")),
            ("FRA", _("Frankreich (FRA) – CNEAC")),
            ("DEU", _("Deutschland (GER) – VDH")),
            ("FOREIGN", _("Ausland (anderes Land)")),
        ],
    )
    license_no = StringField(_("Lizenznummer"), validators=[DataRequired(), Length(max=50)])
    # SHSB = Stammbuch-Nummer (Schweiz. Hundestammbuch). Schweizer Angabe, nur
    # beim CH-Typ sichtbar. Optional, meist nur bei Zuchthunden.
    shsb = StringField(_("SHSB-Nr."), validators=[Optional(), Length(max=50)])
    # FAPAC = franz. Hundelizenz. Nur beim FRA-Typ relevant (CNEAC-Formular).
    fapac_no = StringField(_("FAPAC (franz. Hundelizenz)"), validators=[Optional(), Length(max=50)])
    # Dt. VDH-Leistungsbuchnummer. Nur beim DEU-Typ relevant (VDH-Auslandsergebnis).
    leistungsbuch_no = StringField(_("Leistungsbuch-Nr. (VDH)"), validators=[Optional(), Length(max=50)])
    # Chip-/Transpondernummer. PFLICHT (SW-Guide M-03): u.a. fürs VDH-Formular und
    # die Tierschutz-Teilnehmerliste; der Chip identifiziert den Hund eindeutig.
    microchip = StringField(_("Chip-Nr."), validators=[DataRequired(), Length(max=50)])
    submit = SubmitField(_("Hund speichern"))


class DogDetailsForm(FlaskForm):
    """Alle Stammdaten eines Hundes nachtraeglich korrigieren (gleiche Felder
    wie beim Anlegen) – nur fuer den Besitzer (OWNER), nicht fuer blosse
    Hundefuehrer."""
    name = StringField(_("Hundename"), validators=[DataRequired(), Length(max=120)])
    breed = StringField(_("Rasse"), validators=[Optional(), Length(max=120)])
    sex = SelectField(_("Geschlecht"), choices=[("", "—"), ("M", _("Rüde (M)")), ("F", _("Hündin (F)"))], validators=[Optional()])
    license_kind = SelectField(
        _("Lizenz-Typ"),
        choices=[
            ("CH", _("Schweiz (CH)")),
            ("FRA", _("Frankreich (FRA) – CNEAC")),
            ("DEU", _("Deutschland (GER) – VDH")),
            ("FOREIGN", _("Ausland (anderes Land)")),
        ],
    )
    license_no = StringField(_("Lizenznummer"), validators=[DataRequired(), Length(max=50)])
    shsb = StringField(_("SHSB-Nr."), validators=[Optional(), Length(max=50)])
    fapac_no = StringField(_("FAPAC (franz. Hundelizenz)"), validators=[Optional(), Length(max=50)])
    leistungsbuch_no = StringField(_("Leistungsbuch-Nr. (VDH)"), validators=[Optional(), Length(max=50)])
    # Chip-Pflicht (SW-Guide M-03), auch beim nachträglichen Bearbeiten.
    microchip = StringField(_("Chip-Nr."), validators=[DataRequired(), Length(max=50)])
    submit = SubmitField(_("Speichern"))


class DogClassForm(FlaskForm):
    category = SelectField(
        _("Kategorie"),
        choices=[("L", _("Large (L)")), ("I", _("Intermediate (I)")), ("M", _("Medium (M)")), ("S", _("Small (S)"))],
    )
    # "Oldie" ist eine zusaetzliche Klasse (TKAMO-Sonderklasse fuer aeltere
    # Hunde). Kein coerce=int mehr, weil "oldie" kein Integer ist — die Route
    # (dog_update_class) parst den Wert: "1"/"2"/"3" -> class_level, "oldie" ->
    # dog.is_oldie. Oldie-Hunde fallen aus dem TKAMO-Lizenzcheck-Upload.
    class_level = SelectField(
        _("Klasse"),
        choices=[("1", _("Klasse 1")), ("2", _("Klasse 2")), ("3", _("Klasse 3")),
                 ("oldie", _("Oldie"))],
    )
    submit = SubmitField(_("Speichern"))


class EventRegistrationForm(FlaskForm):
    """Anmeldung für ein Turnier. Unterstützt Mehrfach-Anmeldung: pro Hund kommt
    eine Zeile (Checkbox ``reg_dog_<id>`` + ``class_<id>`` + ``handler_<id>`` +
    ``inseason_<id>``) direkt aus ``request.form`` — die Route verarbeitet alle
    angehakten Hunde in einem Vorgang. Der Legacy-Einzel-POST (``dog_id`` +
    ``class_level`` + ``handler_id`` + ``is_in_season``) bleibt zusätzlich gültig.
    Dieses Form-Objekt trägt nur die GLOBALEN Felder (CSRF + WKO + Newsletter)."""
    # WKO-Bestätigung (SW-Guide M-01): Pflicht-Checkbox; DataRequired lehnt eine
    # nicht angehakte Box ab → ohne Bestätigung keine Anmeldung. Der Link auf die
    # TKAMO-Reglemente wird im Template gesetzt. Gilt für den ganzen Vorgang (alle
    # gewählten Hunde).
    wko_accepted = BooleanField(
        _("Ich akzeptiere die Wettkampfordnung (WKO)"),
        validators=[DataRequired(message=_("Bitte bestätige die Wettkampfordnung (WKO), um dich anzumelden."))],
    )
    # Newsletter-Abos (pro Veranstalter/Ort) kommen als dynamische Checkboxen
    # nl_organiser/nl_location aus request.form — kein festes Formularfeld mehr.
    submit = SubmitField(_("Anmelden"))

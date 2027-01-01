import os

from dotenv import load_dotenv
from flask import (Flask, redirect, url_for, render_template, session,
                   request as flask_request, send_from_directory,
                   has_request_context)
from flask_login import current_user

from .blueprints import register_blueprints
from .extensions import db, migrate, login_manager, mail, babel

# .env laden (absoluter Pfad für Gunicorn-Kompatibilität)
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"), override=False)
if "DATABASE_URL" not in os.environ:
    load_dotenv(override=False)


def create_app():
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    # Hinter dem HostPoint-Reverse-Proxy terminiert TLS beim Proxy; die App sieht
    # intern http. ProxyFix wertet X-Forwarded-Proto/Host aus, damit url_for(
    # _external=True) wieder https-Links erzeugt (QR-Bilder/Links in Mails,
    # Newsletter-Bestätigung). Ohne die Header (lokal/Tests) wirkungslos.
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    # crashguard: Crash-/Fehler-Erfassung (URL+Token via CRASHGUARD_URL/_TOKEN env;
    # ohne gesetzte Env nur lokales Schreiben, kein Versand).
    try:
        import sys as _cg_sys
        _cg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _cg_root not in _cg_sys.path:
            _cg_sys.path.insert(0, _cg_root)
        import crashguard
        crashguard.install(project="AgilityPortal", repo_dir=_cg_root)
        crashguard.init_flask(app)
        crashguard.install_feedback(app, project="AgilityPortal")
    except Exception:
        pass

    # --- Datenbank ---
    database_uri = os.environ.get("DATABASE_URL")
    if not database_uri:
        database_uri = f"sqlite:///{os.path.join(app.instance_path, 'app.db')}"

    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-secret-change-in-prod")
    app.config["SQLALCHEMY_DATABASE_URI"] = database_uri
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # HostPoints geteilter MySQL schließt idle-Connections serverseitig; ohne
    # Liveness-Prüfung reicht der Pool eine tote Verbindung heraus → 500 mit
    # "(2013) Lost connection to MySQL server ([Errno 54] Connection reset by peer)".
    # pool_pre_ping prüft jede Verbindung vor Gebrauch (leichtes SELECT 1),
    # pool_recycle erneuert Verbindungen bevor der Server sie abräumt.
    # Nur für MySQL setzen – SQLite (Dev/Test) braucht/verträgt das nicht.
    if database_uri.startswith(("mysql", "mariadb")):
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
            "pool_pre_ping": True,
            "pool_recycle": 280,
        }

    # --- API-Keys (für Admin, Live, Results) ---
    app.config["ADMIN_KEY"] = os.environ.get("ADMIN_KEY", "dev-admin-key")
    app.config["LIVE_API_KEY"] = os.environ.get("LIVE_API_KEY", "dev-live-key")
    app.config["RESULTS_API_KEY"] = os.environ.get("RESULTS_API_KEY", "dev-results-key")

    # --- Reglement-Corpus (Tier-1-Volltextsuche; Baseline gepflegt vom Reglement-Monitor) ---
    # Default: lokale ClaudeSync-Baseline für die Entwicklung. In Prod per
    # REGLEMENT_CORPUS_DIR auf den Server-Ablageort (manifest.json + text/) setzen.
    app.config["REGLEMENT_CORPUS_DIR"] = os.environ.get(
        "REGLEMENT_CORPUS_DIR",
        r"C:\Users\chris\OneDrive\ClaudeSync\reglement_corpus")

    # --- Test-/Debug-Werkzeuge (Generatoren, Testturnier-Knopf etc.) ---
    # Default AN (Testphase); in Prod ENABLE_DEBUG_TOOLS=0 → Routes 404, Buttons versteckt.
    app.config["DEBUG_TOOLS_ENABLED"] = os.environ.get(
        "ENABLE_DEBUG_TOOLS", "1").strip().lower() not in ("0", "false", "no", "off", "")

    # --- Website-Sync (AdminPortal / z-b.tech) ---
    app.config["WEBSITE_API_URL"] = os.environ.get("WEBSITE_API_URL", "")
    app.config["WEBSITE_API_TOKEN"] = os.environ.get("WEBSITE_API_TOKEN", "")
    app.config["PORTAL_PUBLIC_URL"] = os.environ.get("PORTAL_PUBLIC_URL", "")

    # --- Mailversand (app/services/mailer.py) ---
    # MAIL_PROVIDER: "smtp" (Default, HostPoint asmtp) | "proxy" (AdminPortal-Brevo-Proxy
    # über WEBSITE_API_URL/TOKEN). MAIL_SENDER_NAME = Anzeigename beim Proxy-Versand.
    app.config["MAIL_PROVIDER"] = os.environ.get("MAIL_PROVIDER", "smtp").strip().lower()
    app.config["MAIL_SENDER_NAME"] = os.environ.get("MAIL_SENDER_NAME", "AgilityPortal")

    # --- Veranstalter-Funktionen, die fuer den ersten (schnelleren) Rollout der
    # Veranstalter-Umgebung noch ausgeblendet bleiben (fertig implementiert,
    # aber noch nicht fuer den initialen Go-Live vorgesehen). Default AUS;
    # einzeln per ENV wieder einschaltbar, sobald bereit. Karten + Routen
    # pruefen dasselbe Flag (siehe event_detail.html / routes_website_sync.py /
    # routes.py: event_payment_info_save, event_bulk_email_*).
    def _flag_on(env_name, default="0"):
        return os.environ.get(env_name, default).strip().lower() not in ("0", "false", "no", "off", "")
    app.config["ORGANIZER_WEBSITE_SYNC_ENABLED"] = _flag_on("ENABLE_ORGANIZER_WEBSITE_SYNC")
    app.config["ORGANIZER_PAYMENT_INFO_ENABLED"] = _flag_on("ENABLE_ORGANIZER_PAYMENT_INFO")
    app.config["ORGANIZER_BULK_EMAIL_ENABLED"] = _flag_on("ENABLE_ORGANIZER_BULK_EMAIL")
    app.config["ORGANIZER_RESERVATION_ACTIONS_ENABLED"] = _flag_on("ENABLE_ORGANIZER_RESERVATION_ACTIONS")
    # Mitgliederverwaltung: nur fuer Club-Admins ausgeblendet, Superadmin (eigene
    # Benutzerverwaltung ueber alle Vereine) ist davon IMMER ausgenommen — siehe
    # Gate in routes.py (users/add_user/(de)activate_user/reset_password).
    app.config["ORGANIZER_MEMBER_MANAGEMENT_ENABLED"] = _flag_on("ENABLE_ORGANIZER_MEMBER_MANAGEMENT")

    # --- Superadmin (Portal-Verwaltung: Vereine & Club-Admins) ---
    app.config["SUPERADMIN_USERNAME"] = os.environ.get("SUPERADMIN_USERNAME", "")
    app.config["SUPERADMIN_PASSWORD"] = os.environ.get("SUPERADMIN_PASSWORD", "")

    # --- Mail ---
    app.config["MAIL_SERVER"] = os.environ.get("MAIL_SERVER", "")
    app.config["MAIL_PORT"] = int(os.environ.get("MAIL_PORT", 587))
    app.config["MAIL_USE_TLS"] = os.environ.get("MAIL_USE_TLS", "false").lower() == "true"
    app.config["MAIL_USE_SSL"] = os.environ.get("MAIL_USE_SSL", "false").lower() == "true"
    app.config["MAIL_USERNAME"] = os.environ.get("MAIL_USERNAME", "")
    app.config["MAIL_PASSWORD"] = os.environ.get("MAIL_PASSWORD", "")
    app.config["MAIL_DEFAULT_SENDER"] = os.environ.get("MAIL_DEFAULT_SENDER", "noreply@z-b.tech")
    app.config["MAIL_TIMEOUT"] = 5
    app.config["NOTIFY_EMAIL"] = os.environ.get("ADMIN_EMAIL", os.environ.get("NOTIFY_EMAIL", "info@z-b.tech"))

    # --- Babel / i18n ---
    app.config["BABEL_DEFAULT_LOCALE"] = "de"
    app.config["BABEL_SUPPORTED_LOCALES"] = ["de", "fr", "en"]

    def get_locale():
        # Ausserhalb eines Request-Kontexts (Skripte, Hintergrund-/CLI-Jobs, die
        # `_()`-Strings berühren) gibt es keine session/request → Default-Locale,
        # sonst RuntimeError "Working outside of request context".
        if not has_request_context():
            return app.config["BABEL_DEFAULT_LOCALE"]
        lang = session.get("lang")
        if lang in ["de", "fr", "en"]:
            return lang
        return flask_request.accept_languages.best_match(["de", "fr", "en"], default="de")

    # --- Extensions ---
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    mail.init_app(app)
    babel.init_app(app, locale_selector=get_locale)

    @app.context_processor
    def inject_globals():
        from flask_wtf.csrf import generate_csrf
        return {"get_locale": get_locale, "csrf_token": generate_csrf,
                "debug_tools": app.config["DEBUG_TOOLS_ENABLED"],
                "organizer_website_sync_enabled": app.config["ORGANIZER_WEBSITE_SYNC_ENABLED"],
                "organizer_payment_info_enabled": app.config["ORGANIZER_PAYMENT_INFO_ENABLED"],
                "organizer_bulk_email_enabled": app.config["ORGANIZER_BULK_EMAIL_ENABLED"],
                "organizer_reservation_actions_enabled": app.config["ORGANIZER_RESERVATION_ACTIONS_ENABLED"],
                "organizer_member_management_enabled": app.config["ORGANIZER_MEMBER_MANAGEMENT_ENABLED"]}

    @app.template_filter("fromjson")
    def fromjson_filter(s):
        """Parst einen JSON-String zu einem Python-Objekt."""
        import json
        if not s:
            return []
        try:
            return json.loads(s)
        except (ValueError, TypeError):
            return []

    @app.template_filter("discipline_label")
    def discipline_label_filter(code):
        """Anzeige-Label für eine Disziplin/Laufart (z.B. 'tunnel' → 'Tunnellauf')."""
        from .models import EventRun
        c = (code or "").lower()
        return EventRun.RUN_TYPE_LABELS.get(c, (code or "").capitalize())

    @app.template_filter("sched_color_class")
    def sched_color_class_filter(block):
        """CSS-Klasse zur optischen Unterscheidung der Zeitplan-Blöcke nach KLASSE.
        Pro Klasse (1/2/3) eine eigene Farbe; Finals und gemischte/klassenlose Läufe
        je eine eigene Farbe. Für Nicht-Lauf-Blöcke (z.B. Rangverkündigung) leer
        (dort gilt die bestehende Zeilenfarbe). Akzeptiert ORM-Block oder dict."""
        def _g(obj, name):
            if isinstance(obj, dict):
                return obj.get(name)
            return getattr(obj, name, None)
        if _g(block, "block_type") == "final":
            return "sched-final"
        if _g(block, "block_type") not in (None, "run"):
            return ""  # rank_announcement etc. → bestehende Darstellung
        try:
            cls = int(_g(block, "class_level"))
        except (TypeError, ValueError):
            cls = None
        if cls in (1, 2, 3):
            return f"sched-c{cls}"
        return "sched-mixed"   # Lauf ohne einzelne Klasse (gemischt)

    @app.template_filter("localtime")
    def localtime_filter(dt, fmt="%d.%m. %H:%M"):
        """Konvertiert ein UTC-datetime in Schweizer Lokalzeit (Europe/Zurich)."""
        if dt is None:
            return "—"
        try:
            from zoneinfo import ZoneInfo
            from datetime import timezone
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            zurich = ZoneInfo("Europe/Zurich")
            return dt.astimezone(zurich).strftime(fmt)
        except Exception:
            return dt.strftime(fmt)

    # User-Loader für Flask-Login
    from .models import User

    @login_manager.user_loader
    def load_user(user_id: str):
        return db.session.get(User, int(user_id))

    # --- Blueprints ---
    register_blueprints(app)

    # --- CLI-Befehle ---
    from .commands import (seed_test_regs, clear_test_regs, create_test_event,
                           seed_season_events, configure_bccs_startnumbers)
    app.cli.add_command(seed_test_regs)
    app.cli.add_command(clear_test_regs)
    app.cli.add_command(create_test_event)
    app.cli.add_command(seed_season_events)
    app.cli.add_command(configure_bccs_startnumbers)

    @app.get("/")
    def home():
        if current_user.is_authenticated:
            return redirect(url_for("club.dashboard"))
        return render_template("home.html")

    @app.get("/sw.js")
    def service_worker():
        # Service-Worker ab Root ausliefern, damit sein Scope "/" ist
        # (PWA-Installation „zum Startbildschirm hinzufügen" auf Android).
        response = send_from_directory(app.static_folder, "sw.js")
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/lang/<lang_code>")
    def set_language(lang_code):
        if lang_code in ["de", "fr", "en"]:
            session["lang"] = lang_code
        return redirect(flask_request.referrer or url_for("club.dashboard"))

    return app

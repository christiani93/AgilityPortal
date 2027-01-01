from .admin.routes_events import event_admin_bp
from .admin.routes_results_export import results_export_admin_bp
from .admin.routes_exchange import exchange_admin_bp
from .admin.routes_schedule import schedule_admin_bp
from .admin.routes_tka import tka_admin_bp
from .admin.routes_cups import cups_admin_bp
from .admin.routes_templates import templates_admin_bp
from .admin.routes_special_rulesets import special_rulesets_admin_bp
from .admin.routes_aoa_import import aoa_import_bp
from .admin.routes_reglement import reglement_admin_bp
from .admin.routes_wm_quali import wm_quali_admin_bp, public_wm_quali_bp
from .admin.routes_sao import sao_admin_bp, public_sao_bp
from .admin.routes_club_mismatch import club_mismatch_bp
from .api.routes_live import live_api_bp
from .api.routes_results import results_api_bp
from .public.routes_events import public_events_bp
from .public.routes_cups import public_cups_bp
from .public.routes_seo import public_seo_bp
from .auth import auth_bp
from .club import club_bp
from .newsletter import newsletter_bp
from .reglemente import reglemente_bp


def register_blueprints(app):
    app.register_blueprint(auth_bp)
    app.register_blueprint(club_bp)
    app.register_blueprint(tka_admin_bp)
    app.register_blueprint(exchange_admin_bp)
    app.register_blueprint(event_admin_bp)
    app.register_blueprint(results_export_admin_bp)
    app.register_blueprint(schedule_admin_bp)
    app.register_blueprint(cups_admin_bp)
    app.register_blueprint(templates_admin_bp)
    app.register_blueprint(special_rulesets_admin_bp)
    app.register_blueprint(aoa_import_bp)
    app.register_blueprint(reglement_admin_bp)
    app.register_blueprint(wm_quali_admin_bp)
    app.register_blueprint(sao_admin_bp)
    app.register_blueprint(club_mismatch_bp)
    app.register_blueprint(live_api_bp)
    app.register_blueprint(results_api_bp)
    app.register_blueprint(public_wm_quali_bp)
    app.register_blueprint(public_sao_bp)
    app.register_blueprint(public_events_bp)
    app.register_blueprint(public_cups_bp)
    app.register_blueprint(public_seo_bp)
    app.register_blueprint(newsletter_bp)
    app.register_blueprint(reglemente_bp)

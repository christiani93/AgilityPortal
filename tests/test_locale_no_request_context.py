"""Regression #875: `_()`/gettext darf ausserhalb eines Request-Kontexts nicht
mit 'Working outside of request context' crashen (Skripte/Hintergrund-Jobs)."""
from flask_babel import gettext


def test_gettext_outside_request_context(app):
    # Die `app`-Fixture ist in app_context, aber OHNE Request-Kontext.
    # Vor dem Fix warf der Locale-Selector (session.get / request.accept_languages)
    # hier RuntimeError. Jetzt: Default-Locale, kein Crash.
    assert gettext("Umbau") == "Umbau"

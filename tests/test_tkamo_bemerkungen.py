"""TKAMO-Import: Freitext-Feld "Bemerkungen" wird geladen und aufs Event
geschrieben (z.B. Best-of-Day-Hinweis). Es wird NICHT in Läufe übersetzt."""
import types

from bs4 import BeautifulSoup

from app.services.tkamo_importer import _parse_soup, _parse_text, apply_to_event


_HTML = (
    "<table>"
    "<tr><td>Wettbewerbe</td><td>Jumping, Agility, Sonstiges Spiel / Autre jeux</td></tr>"
    "<tr><td>Kategorien und Klassen</td><td>S1, S2, S3</td></tr>"
    "<tr><td>Bemerkungen</td><td>SKBS Quali 2026 3 Läufe für alle Best of Day im Open</td></tr>"
    "</table>"
)


def test_parse_soup_extracts_bemerkungen():
    data = _parse_soup(BeautifulSoup(_HTML, "html.parser"), "http://x")
    assert data["bemerkungen"] == "SKBS Quali 2026 3 Läufe für alle Best of Day im Open"
    # Andere Felder weiterhin da
    assert data["kategorien"] == "S1, S2, S3"


def test_parse_text_fallback_extracts_bemerkungen():
    html = ("Wettbewerbe Jumping, Agility "
            "Richter Max Muster "
            "Bemerkungen 3 Läufe für alle Best of Day im Open")
    data = _parse_text(html, "http://x")
    assert "Best of Day" in data.get("bemerkungen", "")


def test_apply_to_event_writes_bemerkungen():
    event = types.SimpleNamespace(
        ends_at=None, pruefungsleiter=None, tkamo_bemerkungen=None,
        tkamo_imported_at=None,
    )
    changes = apply_to_event(event, {"bemerkungen": "Best of Day im Open"})
    assert event.tkamo_bemerkungen == "Best of Day im Open"
    assert any("Bemerkungen" in c for c in changes)

"""Turnier-vorbereiten-Checkliste — Single Source für Schritt-Status, das harte
Export-Gate (event_export_zip) und die Checklisten-UI auf der Event-Detailseite.

PFLICHT-Schritte werden LIVE aus den Daten abgeleitet (nie persistiert, sonst
stale). Nur die „übersprungen"-Absicht OPTIONALER Schritte liegt in
Event.checklist_skipped (JSON-Liste von Step-Keys).
"""
import json

from app.extensions import db
from app.models import ScheduleBlock, Judge

# Reihenfolge = Anzeigereihenfolge in der Checkliste.
REQUIRED_STEPS = ["grunddaten", "laeufe", "richter", "zeitplan"]
OPTIONAL_STEPS = ["richter_zuteilung", "tkamo", "sonderwertung"]


def _skipped_set(event) -> set:
    try:
        val = json.loads(event.checklist_skipped or "[]")
        return {str(k) for k in val} if isinstance(val, list) else set()
    except (ValueError, TypeError):
        return set()


def _schedule_block_count(event) -> int:
    return db.session.execute(
        db.select(db.func.count()).select_from(ScheduleBlock)
        .filter_by(event_id=event.id)
    ).scalar() or 0


def step_is_done(event, key: str) -> bool:
    if key == "grunddaten":
        return bool(event.name and event.starts_at and event.ais_turniernummer)
    if key == "laeufe":
        return len(event.runs) > 0
    if key == "richter":
        return len(event.event_judges) > 0
    if key == "zeitplan":
        return _schedule_block_count(event) > 0
    if key == "richter_zuteilung":
        # Optional-"erledigt" nur, wenn es Läufe gibt UND alle einen Richter haben.
        return len(event.runs) > 0 and all(r.judge_id for r in event.runs)
    if key == "tkamo":
        return event.tkamo_imported_at is not None
    if key == "sonderwertung":
        return bool(event.special_ruleset)
    return False


def event_checklist(event) -> list[dict]:
    """Status je Schritt für die UI:
    PFLICHT → 'done' | 'open'; OPTIONAL → 'done' | 'skipped' | 'optional-open'."""
    skipped = _skipped_set(event)
    steps = []
    for key in REQUIRED_STEPS:
        steps.append({"key": key, "required": True,
                      "status": "done" if step_is_done(event, key) else "open"})
    for key in OPTIONAL_STEPS:
        if step_is_done(event, key):
            status = "done"
        elif key in skipped:
            status = "skipped"
        else:
            status = "optional-open"
        steps.append({"key": key, "required": False, "status": status})
    return steps


def event_export_blockers(event) -> list[str]:
    """Keys der nicht erfüllten PFLICHT-Schritte (leer = export-bereit)."""
    return [key for key in REQUIRED_STEPS if not step_is_done(event, key)]


def judges_available() -> bool:
    """Ob die (vom AdminPortal per CSV gepflegte) geteilte judges-Tabelle
    überhaupt Richter enthält — sonst Hinweis „im AdminPortal importieren"."""
    return (db.session.execute(
        db.select(db.func.count()).select_from(Judge)
    ).scalar() or 0) > 0


def set_step_skipped(event, key: str, skipped: bool) -> bool:
    """Markiert einen OPTIONALEN Schritt als übersprungen / doch zu erfassen.
    Gibt True zurück, wenn der Key gültig (optional) war."""
    if key not in OPTIONAL_STEPS:
        return False
    current = _skipped_set(event)
    if skipped:
        current.add(key)
    else:
        current.discard(key)
    event.checklist_skipped = json.dumps(sorted(current))
    return True

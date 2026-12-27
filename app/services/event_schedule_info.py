"""
Hilfsfunktionen für Event-Benachrichtigungen (Startnummern-/Zeitplan-Mails).

- confirmed_recipients(event): nur BESTÄTIGTE Anmeldungen DIESES Events, dedupliziert
  nach E-Mail (Chris: niemals an alle bekannten Adressen — das wäre Newsletter).
- first_briefing_times_by_class(event): erste Briefing-Uhrzeit je Klasse (für die
  personalisierte Zeitplan-Mail). Briefing ist laut Zeitplan-Modell pro (Disziplin,
  Klasse) gemeinsam für alle Kategorien → Abbildung per class_level.
- public_startlist_url / public_schedule_url: externe Auto-Links für die Mails.
"""

import logging
from datetime import datetime

from flask import url_for

from app.extensions import db
from app.models import Registration, RegistrationStatus

log = logging.getLogger(__name__)


def confirmed_recipients(event):
    """Bestätigte Anmeldungen dieses Events → Empfängerliste (dedupliziert nach E-Mail).

    Liefert Dicts: {email, name, class_level, category}. Die erste Anmeldung je
    E-Mail bestimmt class_level/category für die Briefing-Zeit (ein HF mit mehreren
    Hunden bekommt eine Mail; die früheste Briefing-Zeit wählt die Mail selbst).
    """
    regs = db.session.execute(
        db.select(Registration)
        .filter_by(event_id=event.id, status=RegistrationStatus.CONFIRMED)
    ).scalars().all()

    recipients = []
    by_email = {}
    for reg in regs:
        handler = reg.handler
        if not handler or not handler.email:
            continue
        email = handler.email.strip().lower()
        if not email:
            continue
        if email not in by_email:
            rec = {
                "email": handler.email,
                "name": f"{handler.first_name} {handler.last_name}".strip(),
                "class_levels": set(),
                "category": reg.category_code,
            }
            by_email[email] = rec
            recipients.append(rec)
        by_email[email]["class_levels"].add(reg.class_level)
    return recipients


def first_briefing_times_by_class(event):
    """{class_level: 'HH:MM'} — früheste Briefing-Zeit je Klasse über alle Ringe.

    Leer, solange keine Startnummern vergeben sind (dann hat der Zeitplan keine
    Zeiten). Nutzt dieselbe Assemblierung wie die öffentliche Zeitplan-Seite.
    """
    if event.start_numbers_generated_at is None:
        return {}

    # Lokale Imports (wie public_schedule) — vermeidet Zirkular-Import mit club.routes.
    from app.models import ScheduleBlock
    from app.blueprints.club.routes import (_effective_participant_count,
                                            _get_run_time_config,
                                            _participant_counts_for_event)
    from app.blueprints.club.schedule_utils import (auto_title,
                                                    compute_detailed_segments,
                                                    parse_ring_start_times,
                                                    ring_names,
                                                    final_participant_total)

    blocks = (ScheduleBlock.query.filter_by(event_id=event.id)
              .order_by(ScheduleBlock.ring, ScheduleBlock.sort_index).all())
    if not blocks:
        return {}

    counts = _participant_counts_for_event(event.id)
    final_total = final_participant_total(event.final_participants)
    for b in blocks:
        if b.block_type == "final":
            b._participant_count = (b.participant_count_override
                                    if b.participant_count_override is not None
                                    else final_total)
            b._display_title = b.title or "Finale"
        else:
            b._participant_count = _effective_participant_count(b, counts)
            b._display_title = b.title or auto_title(b.discipline, b.category_code, b.class_level)

    rings = ring_names(event.ring_count or 1)
    start_times = parse_ring_start_times(event.ring_start_times)
    for r in rings:
        start_times.setdefault(r, "08:00")
    sched_by_ring = {r: [] for r in rings}
    for b in blocks:
        if b.ring in sched_by_ring:
            sched_by_ring[b.ring].append(b)

    date_str = (event.starts_at.strftime("%Y-%m-%d") if event.starts_at
                else datetime.utcnow().strftime("%Y-%m-%d"))
    timeline = compute_detailed_segments(
        sched_by_ring, start_times, date_str, round_minutes=5,
        run_time_config=_get_run_time_config(event))

    briefings = {}  # class_level -> earliest "HH:MM"
    for ring, items in timeline.items():
        for it in items:
            if it.get("segment") != "briefing":
                continue
            blk = it.get("block")
            cls = getattr(blk, "class_level", None) if blk is not None else None
            t = it.get("start_time")
            if cls is None or not t:
                continue
            if cls not in briefings or t < briefings[cls]:
                briefings[cls] = t
    return briefings


def public_startlist_url(event):
    return url_for("public_events.public_startlist", event_id=event.id, _external=True)


def public_schedule_url(event):
    return url_for("public_events.public_schedule", event_id=event.id, _external=True)

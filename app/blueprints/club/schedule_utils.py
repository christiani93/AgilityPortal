"""
Zeitplan-Hilfsfunktionen für das AgilityPortal.
Adaptiert von AgilitySoftware/planner/schedule_planner.py
"""
from datetime import datetime, timedelta
import json

from flask_babel import gettext as _

# ---------------------------------------------------------------------------
# Timing-Konstanten
# ---------------------------------------------------------------------------
SECONDS_PER_STARTER = {
    "agility": 65,
    "jumping": 60,
    "open":    65,
    "tunnel":  60,   # inkl. Ringwechsel (Tunnellauf auf eigenem/wechselndem Ring)
    "final":   240,  # American/KO: jedes Team läuft mehrfach → grosszügiger Default
}
CHANGEOVER_SECONDS      = 1200   # 20 Min Umbau pro Disziplin-/Klassenwechsel
BRIEFING_MINUTES_PER_50 = 8      # 8 Min Briefing pro 50 Starter
BRIEFING_BLOCK_SIZE     = 50
PREP_PAUSE_SECONDS      = 300    # 5 Min Preppause wenn nur 1 Briefing-Block (≤ 50 Starter)

CATEGORY_ORDER = ["Large", "Intermediate", "Medium", "Small"]
CATEGORY_SORT  = {cat: i for i, cat in enumerate(CATEGORY_ORDER)}

DISCIPLINE_LABELS = {
    "agility": "Agility",
    "jumping": "Jumping",
    "open":    "Open",
    "tunnel":  "Tunnellauf",
    "final":   "Finale",
}


def _round_to_minutes(dt: datetime, minutes: int) -> datetime:
    discard = timedelta(
        minutes=dt.minute % minutes,
        seconds=dt.second,
        microseconds=dt.microsecond,
    )
    dt -= discard
    if discard >= timedelta(minutes=minutes / 2):
        dt += timedelta(minutes=minutes)
    return dt


def _advance(current: datetime, seconds: int, round_minutes: int) -> tuple:
    """Gibt (start_str, end_str, new_current) zurück."""
    start = _round_to_minutes(current, round_minutes) if round_minutes else current
    end   = start + timedelta(seconds=seconds)
    if round_minutes:
        end = _round_to_minutes(end, round_minutes)
    return start.strftime("%H:%M"), end.strftime("%H:%M"), end


def _briefing_seconds(participant_count: int) -> int:
    """8 Min pro 50 Starter."""
    blocks = (participant_count // BRIEFING_BLOCK_SIZE) + 1
    return blocks * BRIEFING_MINUTES_PER_50 * 60


def _prep_pause_seconds(participant_count: int) -> int:
    """5 Min Preppause wenn nur ein Briefing-Block (≤ 50 Starter).
    Bei grösseren Gruppen entfällt die Preppause — das Briefing selbst
    ist lang genug als Kursspazier-Fenster."""
    blocks = (participant_count // BRIEFING_BLOCK_SIZE) + 1
    return PREP_PAUSE_SECONDS if blocks == 1 else 0


def _secs_per_starter(discipline: str, run_time_config: dict | None) -> int:
    """Sekunden pro Starter für eine Disziplin (Event-Konfiguration oder Default)."""
    cfg = run_time_config or SECONDS_PER_STARTER
    return cfg.get((discipline or "agility").lower(),
                   SECONDS_PER_STARTER.get((discipline or "agility").lower(), 65))


def estimate_block(discipline: str, participant_count: int,
                   run_time_config: dict | None = None) -> dict:
    """Geschätzte Dauer eines Lauf-Blocks (inkl. Umbau-Anteil)."""
    secs        = _secs_per_starter(discipline, run_time_config)
    run_seconds = participant_count * secs
    brief_secs  = _briefing_seconds(participant_count)
    prep_secs   = _prep_pause_seconds(participant_count)
    total       = CHANGEOVER_SECONDS + brief_secs + prep_secs + run_seconds
    return {
        "participants":    participant_count,
        "changeover_sec":  CHANGEOVER_SECONDS,
        "briefing_sec":    brief_secs,
        "prep_pause_sec":  prep_secs,
        "run_sec":         run_seconds,
        "changeover_min":  CHANGEOVER_SECONDS // 60,
        "briefing_min":    brief_secs // 60,
        "prep_pause_min":  prep_secs // 60,
        "run_min":         run_seconds // 60,
        "total_min":       total // 60,
        "total_seconds":   total,
    }


def _group_key(block) -> tuple:
    """Gruppierschlüssel: gleiche Disziplin + gleiche Klasse = eine Gruppe."""
    return ((block.discipline or "").lower(), block.class_level or 0)


def _split_into_groups(sorted_blocks: list) -> list:
    """
    Teilt die Block-Liste in Gruppen auf.

    Aufeinanderfolgende Lauf-Blöcke mit gleicher Disziplin UND gleicher Klasse
    bilden eine Gruppe (ein Umbau, ein gemeinsames Briefing, Läufe in Folge).
    Bei Disziplin- oder Klassenwechsel beginnt eine neue Gruppe (→ neuer Umbau).
    Ein Block mit force_new_group=True erzwingt ebenfalls eine neue Gruppe, auch
    wenn Disziplin+Klasse mit dem Vorgänger übereinstimmen (z.B. Klasse 3 mit
    getrennten Briefings für Large/Intermediate und Medium/Small).
    Rangverkündigungen unterbrechen immer und stehen als Einzel-Element dazwischen.

    Rückgabe: Liste von (typ, inhalt)
      ('run_group', [block, ...])
      ('rank',      block)
    """
    groups      = []
    current_grp = []
    current_key = None

    for block in sorted_blocks:
        bt = getattr(block, "block_type", "run") or "run"
        if bt != "run":
            # Standalone-Element (unterbricht Lauf-Gruppen): Rangverkündigung
            # (ohne Zeit) oder Finalblock (eigene, fix berechnete Dauer).
            if current_grp:
                groups.append(("run_group", current_grp))
                current_grp = []
                current_key = None
            groups.append(("rank" if bt == "rank_announcement" else bt, block))
        else:
            key = _group_key(block)
            force_split = getattr(block, "force_new_group", False) and current_grp
            if current_key is not None and (key != current_key or force_split):
                # Disziplin/Klasse gewechselt oder Split erzwungen → neue Gruppe
                groups.append(("run_group", current_grp))
                current_grp = []
            current_grp.append(block)
            current_key = key

    if current_grp:
        groups.append(("run_group", current_grp))

    return groups


def _briefing_label(run_group: list) -> str:
    """
    Beschriftung für das gemeinsame Briefing einer Gruppe.
    Beispiel: 'Briefing Agility Kl.1'
    """
    b    = run_group[0]
    disc = _(DISCIPLINE_LABELS.get((b.discipline or "").lower(), b.discipline or ""))
    kl   = b.class_level or ""
    return f"{_('Briefing')} {disc} {_('Kl.')}{kl}"


def compute_timeline(blocks_by_ring: dict, ring_start_times: dict,
                     event_date_str: str, round_minutes: int = 0,
                     run_time_config: dict | None = None) -> dict:
    """
    Timeline für den Zeitplan-Editor (ein Item pro Block).
    Gruppenmodell: Umbau + Briefing [+ Preppause] + Läufe in Folge.
    Preppause: nur wenn Gruppe ≤ 50 Starter (ein Briefing-Block).
    Rangverkündigungen sind informative Marker ohne Zeitverbrauch.
    """
    timeline = {}
    for ring, blocks in blocks_by_ring.items():
        start_str = ring_start_times.get(ring, "08:00")
        try:
            current = datetime.strptime(f"{event_date_str} {start_str}", "%Y-%m-%d %H:%M")
        except Exception:
            current = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0)

        items  = []
        groups = _split_into_groups(sorted(blocks, key=lambda b: b.sort_index))

        for gtype, content in groups:
            if gtype == "rank":
                t  = _round_to_minutes(current, round_minutes) if round_minutes else current
                ts = t.strftime("%H:%M")
                items.append({
                    "block":           content,
                    "start_time":      ts,
                    "end_time":        ts,
                    "participants":    0,
                    "total_min":       0,
                    "changeover_min":  0,
                    "briefing_min":    0,
                    "prep_pause_min":  0,
                    "run_min":         0,
                })
            elif gtype == "final":
                block = content
                count = getattr(block, "_participant_count", 0)
                # Finale wie eine Lauf-Gruppe mit Umbau + Briefing [+ Preppause]
                # rechnen: der Finalparcours wird aufgebaut (Umbau) und von den
                # Finalisten begangen (Briefing). Über skip_changeover/skip_briefing
                # am Block abschaltbar (z.B. KO/American-Final ohne separates Briefing).
                changeover_s = 0 if getattr(block, "skip_changeover", False) else CHANGEOVER_SECONDS
                if getattr(block, "skip_briefing", False):
                    brief_s = 0
                    prep_s  = 0
                else:
                    brief_s = _briefing_seconds(count)
                    prep_s  = _prep_pause_seconds(count)

                # Umbau (Finalparcours aufbauen)
                co_start = _round_to_minutes(current, round_minutes) if round_minutes else current
                current  = co_start + timedelta(seconds=changeover_s)
                if round_minutes:
                    current = _round_to_minutes(current, round_minutes)
                # Briefing (Finalisten begehen) + optionale Preppause
                _bs, _be, current = _advance(current, brief_s, round_minutes)
                if prep_s:
                    _ps, _pe, current = _advance(current, prep_s, round_minutes)

                # Final-Block mit gesetzter Disziplin (z.B. BCCS Jumping/Agility-Finale)
                # rechnet mit der normalen Disziplin-Zeit aus dem Schema; ohne Disziplin
                # (KO/American-Final, jedes Team mehrfach) gilt der 'final'-Satz.
                secs  = _secs_per_starter(block.discipline or "final", run_time_config)
                run_s = max(count * secs, 60)
                _rs, e, current = _advance(current, run_s, round_minutes)
                items.append({
                    "block":           block,
                    "start_time":      co_start.strftime("%H:%M"),
                    "end_time":        e,
                    "participants":    count,
                    "total_min":       (changeover_s + brief_s + prep_s + run_s) // 60,
                    "changeover_min":  changeover_s // 60,
                    "briefing_min":    brief_s // 60,
                    "prep_pause_min":  prep_s // 60,
                    "run_min":         run_s // 60,
                })
            else:
                run_group    = content
                leader       = run_group[0]
                total_count  = sum(getattr(b, "_participant_count", 0) for b in run_group)
                # Gruppen-Overrides (gesteuert über den ersten Block der Gruppe)
                changeover_s = 0 if getattr(leader, "skip_changeover", False) else CHANGEOVER_SECONDS
                if getattr(leader, "skip_briefing", False):
                    brief_s = 0
                    prep_s  = 0
                else:
                    brief_s = _briefing_seconds(total_count)
                    prep_s  = _prep_pause_seconds(total_count)

                # Umbau (einmalig für die Gruppe)
                co_start = _round_to_minutes(current, round_minutes) if round_minutes else current
                current  = co_start + timedelta(seconds=changeover_s)
                if round_minutes:
                    current = _round_to_minutes(current, round_minutes)

                # Gemeinsames Briefing
                _bs, _be, current = _advance(current, brief_s, round_minutes)

                # Preppause (nur wenn 1 Briefing-Block)
                if prep_s:
                    _ps, _pe, current = _advance(current, prep_s, round_minutes)

                # Läufe in Folge
                run_times = {}
                for b in run_group:
                    count = getattr(b, "_participant_count", 0)
                    secs  = _secs_per_starter(b.discipline, run_time_config)
                    run_s = max(count * secs, 60)
                    s, e, current = _advance(current, run_s, round_minutes)
                    run_times[b.id] = (s, e)

                # Ein Item pro Block
                first = True
                for b in run_group:
                    count  = getattr(b, "_participant_count", 0)
                    secs   = _secs_per_starter(b.discipline, run_time_config)
                    run_s  = count * secs
                    r_start, r_end = run_times[b.id]

                    # Erster Block: Start = Gruppenbeginn (Umbau/Briefing gehören
                    # in seine Zeile). Folgeblöcke: ihre eigene Lauf-Startzeit
                    # (nicht das Briefing-Ende — das war der Render-Fehler, bei
                    # dem alle Folgezeilen dieselbe Startzeit zeigten).
                    items.append({
                        "block":           b,
                        "start_time":      co_start.strftime("%H:%M") if first else r_start,
                        "end_time":        r_end,
                        "participants":    count,
                        "changeover_min":  changeover_s // 60 if first else 0,
                        "briefing_min":    brief_s // 60 if first else 0,
                        "prep_pause_min":  prep_s  // 60 if first else 0,
                        "run_min":         run_s // 60,
                        "total_min":       (
                            (changeover_s + brief_s + prep_s if first else 0) + run_s
                        ) // 60,
                    })
                    first = False

        timeline[ring] = items
    return timeline


def compute_detailed_segments(blocks_by_ring: dict, ring_start_times: dict,
                               event_date_str: str, round_minutes: int = 5,
                               run_time_config: dict | None = None) -> dict:
    """
    Detaillierte Segment-Timeline für die Teilnehmer-Ansicht.

    Gruppenmodell (Disziplin + Klasse):
      Umbau
      Briefing [Disziplin] Kl.[X]   (ein gemeinsames Briefing für alle Kategorien)
      Preppause                      (nur wenn Gruppe ≤ 50 Starter)
      Lauf Large Kl.[X]
      Lauf Intermediate Kl.[X]
      Lauf Medium Kl.[X]
      Lauf Small Kl.[X]

    Bei Disziplin- oder Klassenwechsel: neuer Umbau + neues Briefing.
    Rangverkündigung: informativer Marker, kein Umbau, kein Zeitverbrauch.

    Briefing end_time = Start des ersten Laufs dieser Gruppe (Kursspazier-Fenster).
    """
    segments_by_ring = {}

    for ring, blocks in blocks_by_ring.items():
        start_str = ring_start_times.get(ring, "08:00")
        try:
            current = datetime.strptime(f"{event_date_str} {start_str}", "%Y-%m-%d %H:%M")
        except Exception:
            current = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0)

        items  = []
        groups = _split_into_groups(sorted(blocks, key=lambda b: b.sort_index))

        briefing_item_indices = []   # Indizes aller Briefing-Items (für Fenster-Korrektur)

        for gtype, content in groups:
            if gtype == "rank":
                t  = _round_to_minutes(current, round_minutes) if round_minutes else current
                ts = t.strftime("%H:%M")
                label = (getattr(content, "_display_title", None)
                         or content.title or _("Rangverkündigung"))
                items.append({
                    "segment":      "rank_announcement",
                    "label":        label,
                    "block":        content,
                    "start_time":   ts,
                    "end_time":     ts,
                    "participants": 0,
                })

            elif gtype == "final":
                block = content
                count = getattr(block, "_participant_count", 0)
                final_label = (getattr(block, "_display_title", None)
                               or block.title or _("Finale"))
                # Finale wie eine Lauf-Gruppe: Umbau (Finalparcours aufbauen) +
                # Briefing (Finalisten begehen) [+ Preppause] vor dem Lauf. Über
                # skip_changeover/skip_briefing am Block abschaltbar.
                changeover_s = 0 if getattr(block, "skip_changeover", False) else CHANGEOVER_SECONDS
                if getattr(block, "skip_briefing", False):
                    brief_s = 0
                    prep_s  = 0
                else:
                    brief_s = _briefing_seconds(count)
                    prep_s  = _prep_pause_seconds(count)

                # ── Umbau (Finalparcours aufbauen) ────────────────────────
                if changeover_s:
                    s, e, current = _advance(current, changeover_s, round_minutes)
                    items.append({
                        "segment":      "changeover",
                        "label":        _("Umbau"),
                        "block":        block,
                        "start_time":   s,
                        "end_time":     e,
                        "participants": 0,
                    })
                # ── Briefing (Finalisten begehen) ─────────────────────────
                if brief_s:
                    s, e, current = _advance(current, brief_s, round_minutes)
                    briefing_item_indices.append(len(items))
                    items.append({
                        "segment":      "briefing",
                        "label":        f"{_('Briefing')} {final_label}",
                        "block":        block,
                        "start_time":   s,
                        "end_time":     e,   # wird unten auf Final-Start ausgedehnt
                        "participants": count,
                    })
                # ── Preppause (nur bei kleinen Gruppen) ───────────────────
                if prep_s:
                    s, e, current = _advance(current, prep_s, round_minutes)
                    items.append({
                        "segment":      "prep_pause",
                        "label":        _("Vorbereitungspause"),
                        "block":        block,
                        "start_time":   s,
                        "end_time":     e,
                        "participants": 0,
                    })

                # Final-Block mit gesetzter Disziplin (z.B. BCCS Jumping/Agility-Finale)
                # rechnet mit der normalen Disziplin-Zeit aus dem Schema; ohne Disziplin
                # (KO/American-Final, jedes Team mehrfach) gilt der 'final'-Satz.
                secs  = _secs_per_starter(block.discipline or "final", run_time_config)
                run_s = max(count * secs, 60)
                s, e, current = _advance(current, run_s, round_minutes)
                items.append({
                    "segment":      "final",
                    "label":        final_label,
                    "block":        block,
                    "start_time":   s,
                    "end_time":     e,
                    "participants": count,
                })

            else:
                run_group   = content
                leader      = run_group[0]
                total_count = sum(getattr(b, "_participant_count", 0) for b in run_group)
                # Gruppen-Overrides (gesteuert über den ersten Block der Gruppe)
                changeover_s = 0 if getattr(leader, "skip_changeover", False) else CHANGEOVER_SECONDS
                if getattr(leader, "skip_briefing", False):
                    brief_s = 0
                    prep_s  = 0
                else:
                    brief_s = _briefing_seconds(total_count)
                    prep_s  = _prep_pause_seconds(total_count)

                # ── Umbau ─────────────────────────────────────────────────
                if changeover_s:
                    s, e, current = _advance(current, changeover_s, round_minutes)
                    items.append({
                        "segment":      "changeover",
                        "label":        _("Umbau"),
                        "block":        run_group[0],
                        "start_time":   s,
                        "end_time":     e,
                        "participants": 0,
                    })

                # ── Gemeinsames Briefing für die Gruppe ───────────────────
                if brief_s:
                    s, e, current = _advance(current, brief_s, round_minutes)
                    briefing_item_indices.append(len(items))
                    items.append({
                        "segment":      "briefing",
                        "label":        _briefing_label(run_group),
                        "block":        run_group[0],
                        "start_time":   s,
                        "end_time":     e,   # wird unten auf Lauf-Start ausgedehnt
                        "participants": total_count,
                    })

                # ── Preppause (nur bei kleinen Gruppen) ───────────────────
                if prep_s:
                    s, e, current = _advance(current, prep_s, round_minutes)
                    items.append({
                        "segment":      "prep_pause",
                        "label":        _("Vorbereitungspause"),
                        "block":        run_group[0],
                        "start_time":   s,
                        "end_time":     e,
                        "participants": 0,
                    })

                # ── Läufe in Folge (alle Kategorien der Gruppe) ───────────
                for b in run_group:
                    title  = getattr(b, "_display_title", None) or b.title or ""
                    count  = getattr(b, "_participant_count", 0)
                    secs_s = _secs_per_starter(b.discipline, run_time_config)
                    run_s  = max(count * secs_s, 60)
                    s, e, current = _advance(current, run_s, round_minutes)
                    items.append({
                        "segment":      "run",
                        "label":        title,
                        "block":        b,
                        "start_time":   s,
                        "end_time":     e,
                        "participants": count,
                    })

        # ── Briefing-Fenster: end_time = Start des ersten Laufs der Gruppe ──
        # (gilt auch wenn eine Preppause dazwischen liegt). Zwischen einem
        # Briefing-Item und dem ersten 'run' seiner eigenen Gruppe steht
        # höchstens eine Preppause — nie ein fremdes Briefing/Umbau/Rang —
        # daher gehört der erste nachfolgende 'run' immer zur selben Gruppe.
        for idx in briefing_item_indices:
            first_run = next(
                (it for it in items[idx + 1:] if it["segment"] in ("run", "final")), None
            )
            if first_run:
                items[idx]["end_time"] = first_run["start_time"]

        segments_by_ring[ring] = items
    return segments_by_ring


def parse_ring_start_times(json_str: str) -> dict:
    if not json_str:
        return {}
    try:
        return json.loads(json_str)
    except Exception:
        return {}


def parse_grossring_rings(json_str: str) -> set:
    """Menge der Ringnamen, die als 'grosser Ring' markiert sind."""
    if not json_str:
        return set()
    try:
        value = json.loads(json_str)
        return set(value) if isinstance(value, list) else set()
    except Exception:
        return set()


def parse_final_participants(json_str: str) -> dict:
    """{Kategorie: Anzahl} Finalteilnehmer für die Zeitplan-Berechnung."""
    if not json_str:
        return {}
    try:
        value = json.loads(json_str)
    except Exception:
        return {}
    if not isinstance(value, dict):
        return {}
    out = {}
    for cat, n in value.items():
        try:
            out[cat] = int(n)
        except (TypeError, ValueError):
            continue
    return out


def final_participant_total(json_str: str) -> int:
    return sum(parse_final_participants(json_str).values())


def ring_names(ring_count: int) -> list:
    return [f"Ring {i}" for i in range(1, max(1, ring_count or 1) + 1)]


def auto_title(discipline: str, category_code: str, class_level: int) -> str:
    disc = _(DISCIPLINE_LABELS.get((discipline or "").lower(), discipline or ""))
    # Gemischte Läufe: Kategorie und/oder Klasse können NULL sein → kein "None".
    cat = category_code or _("Alle Kat.")
    cls = f"{_('Kl.')} {class_level}" if class_level else _("alle Kl.")
    return f"{disc} {cat} {cls}".replace("  ", " ").strip()


def sort_key_category(category_code: str) -> int:
    return CATEGORY_SORT.get(category_code, 9)

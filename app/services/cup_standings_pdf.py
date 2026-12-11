"""Druckfertige Cup-Gesamtwertung als PDF (eine Seite/Tabelle pro Gruppe).

Datenlieferant ist ``compute_standings(cup)`` aus ``cup_standings.py`` – hier
wird nur gerendert. Bewusst Querformat (A4 L), damit neben Hund/Hundeführer auch
eine Spalte pro Meeting plus Total/gewertete Meetings nebeneinander Platz haben.

Gleiche Technik wie ``startlist_pdf.py`` (fpdf2, Core-Fonts/Latin-1); die dort
bewährten Helfer ``_s`` (Transliteration) und ``_truncate`` (Zellenkürzung)
werden wiederverwendet statt dupliziert.
"""
import io

from flask_babel import gettext as _
from fpdf import FPDF
from fpdf.fonts import FontFace

from app.services.startlist_pdf import _s, _slug, _truncate

_LINE_HEIGHT = 7.0


def _meeting_columns(cup):
    """Sortierte Meeting-Spalten des Cups: [(meeting_no, 'M1', 'EventName', 'datum'), ...]."""
    seen = {}
    for ce in cup.cup_events:
        if ce.meeting_no in seen:
            continue
        ev = ce.event
        date = ev.starts_at.strftime("%d.%m.%Y") if ev and ev.starts_at else ""
        name = ev.name if ev else "?"
        seen[ce.meeting_no] = (name, date)
    return [(no, f"M{no}", seen[no][0], seen[no][1]) for no in sorted(seen)]


def _plan_widths(epw, n_meetings):
    """Spaltenbreiten (mm) die in Summe epw ergeben – damit _truncate korrekt
    greift. Reihenfolge: Rang, Hund, Hundeführer, je Meeting, Total, Gew."""
    rank_w, total_w, counted_w, meeting_w = 9.0, 18.0, 15.0, 15.0
    rest = epw - rank_w - total_w - counted_w - n_meetings * meeting_w
    # Bei sehr vielen Meetings die Meeting-Spalten schrumpfen, damit Hund/
    # Hundeführer je mindestens ~28mm behalten.
    if rest < 56 and n_meetings:
        meeting_w = max(8.0, (epw - rank_w - total_w - counted_w - 56) / n_meetings)
        rest = epw - rank_w - total_w - counted_w - n_meetings * meeting_w
    name_w = rest / 2
    widths = [rank_w, name_w, name_w] + [meeting_w] * n_meetings + [total_w, counted_w]
    return widths, meeting_w


def _render_group(pdf, cup, group_label, dogs, meetings, widths):
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 8, _s(cup.name), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "BI", 12)
    pdf.cell(0, 7, _s(f"{_('Gesamtwertung')} {cup.season} - {group_label}"),
             align="C", new_x="LMARGIN", new_y="NEXT")

    # Meeting-Legende (M1 = Event (Datum)) und Wertungs-Hinweis.
    pdf.set_font("Helvetica", "", 8)
    legend = "  ".join(
        _s(f"{short} = {name}" + (f" ({date})" if date else ""))
        for _no, short, name, date in meetings
    )
    if legend:
        pdf.multi_cell(0, 4.5, legend, align="C", new_x="LMARGIN", new_y="NEXT")
    note = _("Gew. = gewertete Meetings")
    if cup.count_best_meetings:
        note += _(" (nur die besten %(n)s zählen)") % {"n": cup.count_best_meetings}
    pdf.set_font("Helvetica", "I", 8)
    pdf.cell(0, 4.5, _s(note), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    headers = [_("#"), _("Hund"), _("Hundeführer")] + \
        [short for _no, short, _n, _d in meetings] + [_("Total"), _("Gew.")]
    aligns = ["R", "L", "L"] + ["R"] * len(meetings) + ["R", "R"]

    pdf.set_font("Helvetica", "", 9)
    with pdf.table(col_widths=widths, line_height=_LINE_HEIGHT,
                   first_row_as_headings=True,
                   headings_style=FontFace(emphasis="BOLD")) as table:
        head = table.row()
        for h, al in zip(headers, aligns):
            head.cell(_s(h), align=al)
        for idx, d in enumerate(dogs, start=1):
            tr = table.row()
            cells = [str(idx), d.dog_name, d.handler_name]
            for no, _short, _n, _dt in meetings:
                ms = d.meeting_scores.get(no)
                cells.append(str(ms.points) if ms else "")
            cells.append(str(d.total_points))
            cells.append(str(d.counted_meetings))
            for val, w, al in zip(cells, widths, aligns):
                pdf.set_font("Helvetica", "", 9)
                tr.cell(_truncate(pdf, _s(val), w - 2), align=al)


def build_cup_standings_pdf(cup, standings):
    """Gibt (pdf_bytes, filename) zurück – eine Tabelle pro Gruppe, je eigene Seite."""
    meetings = _meeting_columns(cup)
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.set_margins(10, 10, 10)
    widths, _mw = _plan_widths(pdf.epw, len(meetings))

    if standings:
        for group_label, dogs in standings.items():
            _render_group(pdf, cup, group_label, dogs, meetings, widths)
    else:
        # fpdf2 kann kein seitenloses Dokument ausgeben -> Platzhalterseite.
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 15)
        pdf.cell(0, 8, _s(cup.name), align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 11)
        pdf.cell(0, 8, _s(_("Noch keine Resultate für eine Gesamtwertung.")),
                 align="C", new_x="LMARGIN", new_y="NEXT")

    filename = f"{_slug(_('Gesamtwertung'))}_{_slug(cup.name)}_{cup.season}.pdf"
    return bytes(pdf.output()), filename

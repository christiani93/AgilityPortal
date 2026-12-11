"""Öffentliche Cup-Ranglisten und Finale (ohne Login)."""
from flask import Blueprint, Response, abort, render_template

from app.models import Cup, CupFinal
from app.services.cup_standings import compute_standings


public_cups_bp = Blueprint("public_cups", __name__)


@public_cups_bp.get("/cups")
def cup_index():
    """Liste aller aktiven Cups."""
    cups = Cup.query.filter_by(is_active=True).order_by(Cup.season.desc(), Cup.name).all()
    return render_template("public/cups/index.html", cups=cups)


@public_cups_bp.get("/cups/<int:cup_id>")
def cup_standings(cup_id):
    """Öffentliche Rangliste eines Cups: Saison-Punktewertung (z.B. WiMeSma) und/oder
    Qualifikationsliste (KO-Cup wie Halloween)."""
    cup = Cup.query.filter_by(id=cup_id, is_active=True).first_or_404()
    from app.services.cup_qualification import get_qualification
    qualification = get_qualification(cup)
    # Saison-Punktewertung nur wenn eine Punktetabelle hinterlegt ist (Saison-Cup)
    season_standings = compute_standings(cup) if cup.points_map else None
    finals = CupFinal.query.filter_by(cup_id=cup_id, is_published=True).all()
    return render_template("public/cups/standings.html", cup=cup, qualification=qualification,
                           season_standings=season_standings, finals=finals)


@public_cups_bp.get("/cups/<int:cup_id>/standings.pdf")
def cup_standings_pdf(cup_id):
    """Öffentliche Cup-Gesamtwertung als druckbares PDF (nur wenn Punktewertung)."""
    cup = Cup.query.filter_by(id=cup_id, is_active=True).first_or_404()
    if not cup.points_map:
        abort(404)
    standings = compute_standings(cup)
    if not standings:
        abort(404)
    from app.services.cup_standings_pdf import build_cup_standings_pdf
    pdf_bytes, filename = build_cup_standings_pdf(cup, standings)
    return Response(
        pdf_bytes, mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@public_cups_bp.get("/cups/<int:cup_id>/finals/<int:final_id>")
def cup_final_bracket(cup_id, final_id):
    """Öffentliches KO-Bracket eines Finales."""
    cup = Cup.query.filter_by(id=cup_id, is_active=True).first_or_404()
    final = CupFinal.query.filter_by(id=final_id, cup_id=cup_id, is_published=True).first_or_404()
    # Matchups nach Runde gruppieren
    from collections import defaultdict
    rounds = defaultdict(list)
    for m in sorted(final.matchups, key=lambda x: (x.round_no, x.matchup_no)):
        rounds[m.round_no].append(m)
    return render_template(
        "public/cups/final_bracket.html",
        cup=cup,
        final=final,
        rounds=dict(sorted(rounds.items())),
    )

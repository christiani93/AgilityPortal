"""
SAO (Swiss Agility Open) Admin Routes.

FCI-Senioren-Wettbewerb (Ü55/Ü65, ex SOAWC). Import TKAMO-Ergebnisse
(PDF→manuell/CSV/JSON), validieren, reviewen, approve, publizieren.

Spiegelt das WM-Quali-Modul; SAO-Besonderheit: Alters-Kategorie Ü55/Ü65.
Portal rechnet NICHT — TKAMO macht die Auswertung, Portal ist Kontroll-Ebene.
"""

import json
from flask import (Blueprint, render_template, request, jsonify, flash,
                   redirect, url_for, abort, make_response)
from flask_login import login_required, current_user
from sqlalchemy import desc
from app.extensions import db
from app.models import SaoRanking, WmQualiStatus, WmQualiValidationStatus
from app.services.sao_validation import SaoValidator

sao_admin_bp = Blueprint('sao_admin', __name__)

AGE_BRACKETS = [('UE55', 'Ü55'), ('UE65', 'Ü65')]
CATEGORIES = ['S', 'M', 'I', 'L']


def _require_superadmin():
    """Check superadmin access."""
    if not current_user.is_superadmin:
        flash("Nur Superadmin", "error")
        return False
    return True


@sao_admin_bp.get("/admin/sao")
@login_required
def sao_overview():
    """SAO Overview: alle Seasons, Import-Status."""
    if not _require_superadmin():
        return redirect(url_for('public_events.index'))

    current_season = 2027
    seasons = [current_season, current_season - 1, current_season - 2]

    summary = {}
    for season in seasons:
        rankings = SaoRanking.query.filter_by(season=season).all()
        summary[season] = {
            'total': len(rankings),
            'qualified': sum(1 for r in rankings if r.qualification_status == WmQualiStatus.QUALIFIED),
            'reserves': sum(1 for r in rankings if r.qualification_status == WmQualiStatus.RESERVE),
            'approved': sum(1 for r in rankings if r.validation_status == WmQualiValidationStatus.APPROVED),
            'flagged': sum(1 for r in rankings if r.validation_status == WmQualiValidationStatus.FLAGGED),
        }

    return render_template('admin/sao_overview.html', seasons=seasons, summary=summary)


@sao_admin_bp.get("/admin/sao/<int:season>/import")
@login_required
def sao_import_form(season):
    """Import-Formular für SAO-Rankings."""
    if not _require_superadmin():
        return redirect(url_for('public_events.index'))

    return render_template('admin/sao_import.html', season=season)


@sao_admin_bp.post("/admin/sao/<int:season>/import")
@login_required
def sao_import_submit(season):
    """
    Import TKAMO-Ergebnisse (CSV/manual JSON).

    Accepts:
    - CSV file upload (columns:
      license,dog_name,handler_name,category,age_bracket,total_points,rank,is_reserve)
    - Manual JSON POST (array of team dicts) via form field 'manual_json'
    """
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    teams = []

    # Option 1: CSV File Upload
    if 'csv_file' in request.files and request.files['csv_file'].filename:
        file = request.files['csv_file']
        try:
            content = file.read().decode('utf-8-sig')  # BOM-tolerant
            lines = content.strip().split('\n')
            if len(lines) < 2:
                return jsonify({"error": "CSV zu kurz"}), 400

            for line in lines[1:]:  # Kopfzeile überspringen
                if not line.strip():
                    continue
                parts = line.split(',')
                if len(parts) < 8:
                    continue
                teams.append({
                    'team_license': parts[0].strip(),
                    'dog_name': parts[1].strip() or None,
                    'handler_name': parts[2].strip() or None,
                    'category': parts[3].strip().upper(),
                    'age_bracket': parts[4].strip().upper(),
                    'total_points': float(parts[5].strip()) if parts[5].strip() else None,
                    'aggregate_rank': int(parts[6].strip()) if parts[6].strip() else None,
                    'is_reserve': parts[7].strip().lower() in ('true', '1', 'ja', 'yes'),
                })
        except Exception as e:
            return jsonify({"error": f"CSV Parse-Fehler: {str(e)}"}), 400

    # Option 2: Manual JSON POST
    elif request.form.get('manual_json'):
        try:
            teams = json.loads(request.form.get('manual_json'))
        except json.JSONDecodeError as e:
            return jsonify({"error": f"JSON Parse-Fehler: {str(e)}"}), 400
    else:
        return jsonify({"error": "Keine Eingabe (CSV oder JSON)"}), 400

    if not teams:
        return jsonify({"error": "Keine Teams geparst"}), 400

    # Validierung
    validator = SaoValidator(season=season)
    issues = validator.validate_teams(teams)
    summary = validator.get_validation_summary()
    has_errors = any(i.severity == 'ERROR' for i in issues)

    # Bestehende Rankings dieser Season ersetzen
    SaoRanking.query.filter_by(season=season).delete()

    for team in teams:
        lic = team.get('team_license')
        team_issues = [i.to_dict() for i in issues if i.team_license == lic]
        ranking = SaoRanking(
            season=season,
            team_license=lic,
            dog_name=team.get('dog_name'),
            handler_name=team.get('handler_name'),
            category=(team.get('category') or '').strip().upper(),
            age_bracket=(team.get('age_bracket') or '').strip().upper(),
            total_points=team.get('total_points'),
            aggregate_rank=team.get('aggregate_rank'),
            is_reserve=bool(team.get('is_reserve', False)),
            qualification_status=(
                WmQualiStatus.RESERVE if team.get('is_reserve')
                else WmQualiStatus.QUALIFIED
            ),
            validation_status=(
                WmQualiValidationStatus.FLAGGED if has_errors
                else WmQualiValidationStatus.OK
            ),
            validation_issues=json.dumps(team_issues) if team_issues else None,
            imported_by_id=current_user.id,
        )
        db.session.add(ranking)

    db.session.commit()

    if summary['errors'] > 0:
        return jsonify({
            'status': 'imported_with_errors',
            'teams_imported': len(teams),
            'summary': summary,
        }), 400

    flash(f"SAO {season}: {len(teams)} Teams importiert", "success")
    return jsonify({
        'status': 'ok',
        'teams_imported': len(teams),
        'summary': summary,
        'redirect': url_for('sao_admin.sao_team_list', season=season),
    })


@sao_admin_bp.get("/admin/sao/<int:season>/teams")
@login_required
def sao_team_list(season):
    """Review-Tabelle: alle Teams mit Validierungs-Flags."""
    if not _require_superadmin():
        return redirect(url_for('public_events.index'))

    page = request.args.get('page', 1, type=int)
    category_filter = request.args.get('category', None)
    bracket_filter = request.args.get('age_bracket', None)
    status_filter = request.args.get('status', None)

    query = SaoRanking.query.filter_by(season=season)
    if category_filter:
        query = query.filter_by(category=category_filter)
    if bracket_filter:
        query = query.filter_by(age_bracket=bracket_filter)
    if status_filter:
        query = query.filter_by(qualification_status=WmQualiStatus[status_filter])

    rankings = query.order_by(
        SaoRanking.age_bracket,
        SaoRanking.category,
        desc(SaoRanking.is_reserve),
        SaoRanking.aggregate_rank,
    ).paginate(page=page, per_page=50)

    # Zähl-Statistiken über die GANZE Season (nicht nur die Seite)
    all_rankings = SaoRanking.query.filter_by(season=season).all()
    stats = {
        'total': len(all_rankings),
        'qualified': sum(1 for r in all_rankings if r.qualification_status == WmQualiStatus.QUALIFIED),
        'reserves': sum(1 for r in all_rankings if r.qualification_status == WmQualiStatus.RESERVE),
        'flagged': sum(1 for r in all_rankings if r.validation_status == WmQualiValidationStatus.FLAGGED),
    }

    return render_template(
        'admin/sao_teams.html',
        season=season,
        rankings=rankings,
        stats=stats,
        categories=CATEGORIES,
        age_brackets=AGE_BRACKETS,
        status_options=[
            ('QUALIFIED', 'Qualifiziert'),
            ('RESERVE', 'Reserve'),
            ('WITHDRAWN', 'Zurückgezogen'),
            ('REVOKED', 'Disqualifiziert'),
        ],
        category_filter=category_filter,
        bracket_filter=bracket_filter,
        status_filter=status_filter,
    )


@sao_admin_bp.post("/admin/sao/<int:season>/approve")
@login_required
def sao_approve(season):
    """Admin gibt SAO-Ranking frei (nach Review)."""
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    SaoRanking.query.filter_by(season=season).update({
        'validation_status': WmQualiValidationStatus.APPROVED,
        'approved_at': db.func.now(),
        'approved_by_id': current_user.id,
    })
    db.session.commit()

    flash(f"SAO {season} freigegeben", "success")
    return redirect(url_for('sao_admin.sao_team_list', season=season))


@sao_admin_bp.post("/admin/sao/<int:season>/teams/<license>/revoke")
@login_required
def sao_revoke_team(season, license):
    """Admin widerruft ein Team (Rückzug/Disqualifikation)."""
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    ranking = SaoRanking.query.filter_by(
        season=season, team_license=license).first_or_404()
    ranking.qualification_status = WmQualiStatus.REVOKED
    ranking.validation_status = WmQualiValidationStatus.MANUALLY_MODIFIED
    ranking.validation_notes = f"Revoked by {current_user.email}"
    db.session.commit()

    flash(f"Team {license} widerrufen", "info")
    return redirect(url_for('sao_admin.sao_team_list', season=season,
                           status=request.args.get('status')))


@sao_admin_bp.get("/admin/sao/<int:season>/export")
@login_required
def sao_export_csv(season):
    """Export SAO-Ranking als CSV."""
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    rankings = SaoRanking.query.filter_by(season=season).order_by(
        SaoRanking.age_bracket, SaoRanking.category, SaoRanking.aggregate_rank
    ).all()

    csv_lines = ["license,dog_name,handler_name,category,age_bracket,"
                 "total_points,rank,is_reserve,status"]
    for r in rankings:
        csv_lines.append(
            f"{r.team_license},{r.dog_name or ''},{r.handler_name or ''},"
            f"{r.category},{r.age_bracket},{r.total_points},{r.aggregate_rank},"
            f"{r.is_reserve},{r.qualification_status.value}"
        )

    response = make_response('\n'.join(csv_lines))
    response.headers['Content-Disposition'] = f'attachment; filename=sao_{season}.csv'
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    return response


# ============================================================================
# Public Routes
# ============================================================================

public_sao_bp = Blueprint('public_sao', __name__)


@public_sao_bp.get("/sao/<int:season>")
def sao_public_ranking(season):
    """Öffentliche SAO-Rangliste (nach Freigabe)."""
    approved = SaoRanking.query.filter_by(
        season=season,
        validation_status=WmQualiValidationStatus.APPROVED,
    ).order_by(SaoRanking.aggregate_rank).all()

    if not approved:
        abort(404)

    rankings = [r for r in approved if r.qualification_status == WmQualiStatus.QUALIFIED]
    reserves = [r for r in approved if r.qualification_status == WmQualiStatus.RESERVE]

    return render_template(
        'public/sao_ranking.html',
        season=season,
        rankings=rankings,
        reserves=reserves,
        age_brackets=AGE_BRACKETS,
        categories=CATEGORIES,
    )

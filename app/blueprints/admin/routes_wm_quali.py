"""
WM-Qualifikation Admin Routes.

Import TKAMO-Ergebnisse (PDF/CSV/manual), validieren, reviewen, approve.
"""

import json
from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for
from flask_login import login_required, current_user
from sqlalchemy import desc
from app.extensions import db
from app.models import WmQualiRanking, WmQualiStatus, WmQualiValidationStatus
from app.services.wm_quali_validation import WmQualiValidator, ValidationIssue

wm_quali_admin_bp = Blueprint('wm_quali_admin', __name__)


def _require_superadmin():
    """Check superadmin access."""
    if not current_user.is_superadmin:
        flash("Nur Superadmin", "error")
        return False
    return True


@wm_quali_admin_bp.get("/admin/wm-quali")
@login_required
def wm_quali_overview():
    """WMQ Overview: alle Seasons, Import-Status."""
    if not _require_superadmin():
        return redirect(url_for('public_events.index'))

    # Aktuelle Season + letzte 2 Jahre
    current_season = 2027
    seasons = [current_season, current_season - 1, current_season - 2]

    summary = {}
    for season in seasons:
        rankings = WmQualiRanking.query.filter_by(season=season).all()
        summary[season] = {
            'total': len(rankings),
            'qualified': sum(1 for r in rankings if r.qualification_status == WmQualiStatus.QUALIFIED),
            'reserves': sum(1 for r in rankings if r.qualification_status == WmQualiStatus.RESERVE),
            'approved': sum(1 for r in rankings if r.validation_status == WmQualiValidationStatus.APPROVED),
            'flagged': sum(1 for r in rankings if r.validation_status == WmQualiValidationStatus.FLAGGED),
        }

    return render_template('admin/wm_quali_overview.html', seasons=seasons, summary=summary)


@wm_quali_admin_bp.get("/admin/wm-quali/<int:season>/import")
@login_required
def wm_quali_import_form(season):
    """Import-Formular für WMQ-Rankings."""
    if not _require_superadmin():
        return redirect(url_for('public_events.index'))

    return render_template('admin/wm_quali_import.html', season=season)


@wm_quali_admin_bp.post("/admin/wm-quali/<int:season>/import")
@login_required
def wm_quali_import_submit(season):
    """
    Import TKAMO-Ergebnisse (CSV/manual JSON).

    Accepts:
    - CSV file upload (columns: license, dog_name, handler_name, category, total_points, rank, is_reserve)
    - Manual JSON POST with teams array
    """
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    teams = []

    # Option 1: CSV File Upload
    if 'csv_file' in request.files:
        file = request.files['csv_file']
        if not file or file.filename == '':
            return jsonify({"error": "Keine Datei ausgewählt"}), 400

        try:
            content = file.read().decode('utf-8')
            lines = content.strip().split('\n')

            # Expect header: license,dog_name,handler_name,category,total_points,rank,is_reserve
            if len(lines) < 2:
                return jsonify({"error": "CSV zu kurz"}), 400

            # Skip header (or validate it)
            for line in lines[1:]:
                if not line.strip():
                    continue
                parts = line.split(',')
                if len(parts) < 7:
                    continue

                teams.append({
                    'team_license': parts[0].strip(),
                    'dog_name': parts[1].strip() or None,
                    'handler_name': parts[2].strip() or None,
                    'category': parts[3].strip().upper(),
                    'total_points': float(parts[4].strip()) if parts[4].strip() else None,
                    'aggregate_rank': int(parts[5].strip()) if parts[5].strip() else None,
                    'is_reserve': parts[6].strip().lower() in ('true', '1', 'ja', 'yes'),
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
    validator = WmQualiValidator(season=season)
    issues = validator.validate_teams(teams)
    summary = validator.get_validation_summary()

    # Clear existing rankings for this season (soft delete / replace)
    # Option: archive alte Daten oder einfach überschreiben
    WmQualiRanking.query.filter_by(season=season).delete()

    # Speicher Teams
    for team in teams:
        ranking = WmQualiRanking(
            season=season,
            team_license=team.get('team_license'),
            dog_name=team.get('dog_name'),
            handler_name=team.get('handler_name'),
            category=team.get('category'),
            total_points=team.get('total_points'),
            aggregate_rank=team.get('aggregate_rank'),
            is_reserve=team.get('is_reserve', False),
            qualification_status=(
                WmQualiStatus.RESERVE if team.get('is_reserve')
                else WmQualiStatus.QUALIFIED
            ),
            validation_status=(
                WmQualiValidationStatus.FLAGGED if any(i.severity == 'ERROR' for i in issues)
                else WmQualiValidationStatus.OK
            ),
            validation_issues=json.dumps([i.to_dict() for i in issues if i.team_license == team.get('team_license')]) if any(i.team_license == team.get('team_license') for i in issues) else None,
            imported_by_id=current_user.id,
        )
        db.session.add(ranking)

    db.session.commit()

    # Response
    if summary['errors'] > 0:
        return jsonify({
            'status': 'imported_with_errors',
            'teams_imported': len(teams),
            'summary': summary,
        }), 400

    flash(f"WMQ {season}: {len(teams)} Teams importiert", "success")
    return jsonify({
        'status': 'ok',
        'teams_imported': len(teams),
        'summary': summary,
        'redirect': url_for('wm_quali_admin.wm_quali_team_list', season=season),
    })


@wm_quali_admin_bp.get("/admin/wm-quali/<int:season>/teams")
@login_required
def wm_quali_team_list(season):
    """Review-Tabelle: alle Teams mit Validierungs-Flags."""
    if not _require_superadmin():
        return redirect(url_for('public_events.index'))

    page = request.args.get('page', 1, type=int)
    category_filter = request.args.get('category', None)
    status_filter = request.args.get('status', None)

    query = WmQualiRanking.query.filter_by(season=season)

    if category_filter:
        query = query.filter_by(category=category_filter)
    if status_filter:
        query = query.filter_by(qualification_status=status_filter)

    rankings = query.order_by(
        desc(WmQualiRanking.is_reserve),  # Non-reserves first
        WmQualiRanking.aggregate_rank
    ).paginate(page=page, per_page=50)

    return render_template(
        'admin/wm_quali_teams.html',
        season=season,
        rankings=rankings,
        categories=['S', 'M', 'I', 'L'],
        status_options=[
            ('QUALIFIED', 'Qualifiziert'),
            ('RESERVE', 'Reserve'),
            ('WITHDRAWN', 'Zurückgezogen'),
            ('REVOKED', 'Disqualifiziert'),
        ],
        category_filter=category_filter,
        status_filter=status_filter,
    )


@wm_quali_admin_bp.post("/admin/wm-quali/<int:season>/approve")
@login_required
def wm_quali_approve(season):
    """Admin approves WMQ ranking (after reviewing)."""
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    # Mark all as APPROVED
    WmQualiRanking.query.filter_by(season=season).update({
        'validation_status': WmQualiValidationStatus.APPROVED,
        'approved_at': db.func.now(),
        'approved_by_id': current_user.id,
    })
    db.session.commit()

    flash(f"WMQ {season} freigegeben", "success")
    return redirect(url_for('wm_quali_admin.wm_quali_team_list', season=season))


@wm_quali_admin_bp.post("/admin/wm-quali/<int:season>/teams/<license>/revoke")
@login_required
def wm_quali_revoke_team(season, license):
    """Admin revokes a qualified team (withdrawal, disqualification)."""
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    ranking = WmQualiRanking.query.filter_by(season=season, team_license=license).first_or_404()
    ranking.qualification_status = WmQualiStatus.REVOKED
    ranking.validation_status = WmQualiValidationStatus.MANUALLY_MODIFIED
    ranking.validation_notes = f"Revoked by {current_user.email}"
    db.session.commit()

    flash(f"Team {license} widerrufen", "info")
    return redirect(url_for('wm_quali_admin.wm_quali_team_list', season=season,
                           status=request.args.get('status')))


@wm_quali_admin_bp.get("/admin/wm-quali/<int:season>/export")
@login_required
def wm_quali_export_csv(season):
    """Export WMQ ranking as CSV for external use."""
    if not _require_superadmin():
        return jsonify({"error": "Unauthorized"}), 403

    rankings = WmQualiRanking.query.filter_by(season=season).order_by(
        WmQualiRanking.aggregate_rank
    ).all()

    csv_lines = ["license,dog_name,handler_name,category,total_points,rank,is_reserve,status"]
    for r in rankings:
        csv_lines.append(f"{r.team_license},{r.dog_name or ''},{r.handler_name or ''},{r.category},"
                        f"{r.total_points},{r.aggregate_rank},{r.is_reserve},{r.qualification_status.value}")

    csv_content = '\n'.join(csv_lines)

    from flask import make_response
    response = make_response(csv_content)
    response.headers['Content-Disposition'] = f'attachment; filename=wm_quali_{season}.csv'
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    return response


# ============================================================================
# Public Routes
# ============================================================================

public_wm_quali_bp = Blueprint('public_wm_quali', __name__)


@public_wm_quali_bp.get("/wm-quali/<int:season>")
def wm_quali_public_ranking(season):
    """Public WMQ ranking display (once approved)."""
    rankings = WmQualiRanking.query.filter_by(
        season=season,
        validation_status=WmQualiValidationStatus.APPROVED,
        qualification_status=WmQualiStatus.QUALIFIED
    ).order_by(WmQualiRanking.aggregate_rank).all()
    
    reserves = WmQualiRanking.query.filter_by(
        season=season,
        validation_status=WmQualiValidationStatus.APPROVED,
        qualification_status=WmQualiStatus.RESERVE
    ).order_by(WmQualiRanking.aggregate_rank).all()
    
    if not rankings and not reserves:
        abort(404)
    
    return render_template(
        'public/wm_quali_ranking.html',
        season=season,
        final_event=None,
        rankings=rankings,
        reserves=reserves,
    )

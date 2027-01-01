"""Tests für das SAO-Modul (Swiss Agility Open): Validierung, Model, Public-Route."""

from app.services.sao_validation import SaoValidator


def _team(license="L100", cat="L", bracket="UE55", pts=3.0, rank=1, reserve=False):
    return {
        'team_license': license,
        'dog_name': 'Fido',
        'handler_name': 'Senior Sam',
        'category': cat,
        'age_bracket': bracket,
        'total_points': pts,
        'aggregate_rank': rank,
        'is_reserve': reserve,
    }


def test_clean_import_has_no_issues():
    v = SaoValidator(season=2027)
    issues = v.validate_teams([
        _team("L100", "L", "UE55", 0.0, 1),
        _team("M200", "M", "UE65", 5.99, 1),
    ])
    assert issues == []
    assert v.get_validation_summary()['is_valid'] is True


def test_fault_cutoff_exceeded_is_error():
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "L", "UE55", pts=6.0)])
    summary = v.get_validation_summary()
    assert summary['errors'] == 1
    assert any(i['code'] == 'FAULT_CUTOFF_EXCEEDED' for i in summary['issues'])
    assert summary['is_valid'] is False


def test_ue65_allows_up_to_10_faults():
    # SAO-Weisung 2027 Ziff. 10: Ü65 zählt Resultate bis 10 FP (Ü55 nur bis 5).
    # 8 FP in Ü65 ist gültig — vor dem differenzierten Cutoff wurde das fälschlich
    # als FAULT_CUTOFF_EXCEEDED geflaggt.
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "L", "UE65", pts=8.0)])
    assert v.get_validation_summary()['is_valid'] is True


def test_ue65_over_10_faults_is_error():
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "L", "UE65", pts=11.0)])
    assert any(i['code'] == 'FAULT_CUTOFF_EXCEEDED'
               for i in v.get_validation_summary()['issues'])


def test_ue55_over_5_faults_is_error():
    # Gegenprobe: dieselben 8 FP sind in Ü55 NICHT gewertet (Grenze 5).
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "L", "UE55", pts=8.0)])
    assert any(i['code'] == 'FAULT_CUTOFF_EXCEEDED'
               for i in v.get_validation_summary()['issues'])


def test_invalid_age_bracket_is_error():
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "L", "UE70")])  # Ü70 gibt es nicht
    summary = v.get_validation_summary()
    assert any(i['code'] == 'INVALID_AGE_BRACKET' for i in summary['issues'])
    assert summary['is_valid'] is False


def test_missing_age_bracket_is_error():
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "L", "")])
    assert any(i['code'] == 'INVALID_AGE_BRACKET'
               for i in v.get_validation_summary()['issues'])


def test_invalid_category_is_warning_not_error():
    v = SaoValidator(season=2027)
    v.validate_teams([_team("L100", "X", "UE55")])
    summary = v.get_validation_summary()
    assert summary['errors'] == 0
    assert summary['warnings'] >= 1
    assert any(i['code'] == 'INVALID_CATEGORY' for i in summary['issues'])


def test_duplicate_same_bracket_and_category():
    v = SaoValidator(season=2027)
    v.validate_teams([
        _team("L100", "L", "UE55", 1.0, 1),
        _team("L100", "L", "UE55", 2.0, 2),
    ])
    assert any(i['code'] == 'DUPLICATE_TEAM'
               for i in v.get_validation_summary()['issues'])


def test_same_license_different_bracket_is_ok():
    # Dieselbe Lizenz darf in Ü55 UND Ü65 nicht kollidieren (verschiedene Gruppen).
    v = SaoValidator(season=2027)
    issues = v.validate_teams([
        _team("L100", "L", "UE55", 1.0, 1),
        _team("L100", "L", "UE65", 1.0, 1),
    ])
    assert not any(i.code == 'DUPLICATE_TEAM' for i in issues)


def test_reserve_quota_exceeded_is_warning():
    v = SaoValidator(season=2027)
    teams = [_team(f"L{i}", "L", "UE55", 1.0, 100 + i, reserve=True) for i in range(4)]
    v.validate_teams(teams)
    summary = v.get_validation_summary()
    assert summary['errors'] == 0
    assert any(i['code'] == 'RESERVE_QUOTA_EXCEEDED' for i in summary['issues'])


def test_model_persists_and_labels(database):
    from app.models import SaoRanking, WmQualiStatus, WmQualiValidationStatus
    r = SaoRanking(
        season=2027, team_license="L100", dog_name="Fido",
        handler_name="Sam", category="L", age_bracket="UE55",
        total_points=3.0, aggregate_rank=1, is_reserve=False,
        qualification_status=WmQualiStatus.QUALIFIED,
        validation_status=WmQualiValidationStatus.OK,
    )
    database.session.add(r)
    database.session.commit()

    loaded = SaoRanking.query.filter_by(season=2027, team_license="L100").one()
    assert loaded.age_bracket_label == "Ü55"
    assert loaded.qualification_status == WmQualiStatus.QUALIFIED


def test_public_ranking_404_when_empty(client):
    resp = client.get("/sao/2099")
    assert resp.status_code == 404

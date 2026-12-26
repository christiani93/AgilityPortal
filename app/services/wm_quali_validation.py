"""
WM-Qualifikation Validierung.

Portal validiert importierte TKAMO-Ergebnisse auf Daten-Integrität und logische Fehler.
Keine Scoring-Berechnung (macht TKAMO), nur Kontrolle/Verifikation.
"""

from typing import List, Dict, Any
from dataclasses import dataclass
from app.models import WmQualiRanking, Person, License


@dataclass
class ValidationIssue:
    """Ein Validierungs-Problem bei WMQ-Import."""
    code: str  # z.B. 'FAULT_CUTOFF_EXCEEDED', 'DUPLICATE_TEAM', ...
    severity: str  # 'ERROR' oder 'WARNING'
    team_license: str = None
    dog_name: str = None
    category: str = None
    message: str = None

    def to_dict(self):
        return {
            'code': self.code,
            'severity': self.severity,
            'team_license': self.team_license,
            'dog_name': self.dog_name,
            'category': self.category,
            'message': self.message,
        }


class WmQualiValidator:
    """Validierungs-Engine für WMQ-Importe."""

    # TKAMO-Reglement: nur ≤ 5.99 FP qualifizieren sich
    FAULTS_CUTOFF = 5.99

    # WMQ-Struktur: max 100 qualified, max 3 reserves pro Kategorie
    QUALIFIED_LIMIT = 100
    RESERVES_PER_CATEGORY = 3

    def __init__(self, season: int):
        self.season = season
        self.issues: List[ValidationIssue] = []

    def validate_teams(self, teams: List[Dict[str, Any]]) -> List[ValidationIssue]:
        """
        Vollständige Validierung einer WMQ-Ranking-Liste.

        Args:
            teams: List von Dicts mit: team_license, dog_name, handler_name,
                   category, total_points, aggregate_rank, is_reserve, qualification_status

        Returns:
            List von ValidationIssue-Objekten (leer wenn OK)
        """
        self.issues = []

        # 1. Fault-Cutoff-Check
        self._validate_fault_cutoff(teams)

        # 2. Duplikate-Check
        self._validate_duplicates(teams)

        # 3. Rang-Limits-Check
        self._validate_rank_limits(teams)

        # 4. Lizenz-Check (optional: prüfen ob Lizenz in Portal existiert)
        self._validate_licenses(teams)

        return self.issues

    def _validate_fault_cutoff(self, teams: List[Dict]) -> None:
        """Check: total_points (Fehlerpunkte) ≤ 5.99 FP."""
        for team in teams:
            total_faults = team.get('total_points', 0)
            if total_faults and total_faults > self.FAULTS_CUTOFF:
                self.issues.append(ValidationIssue(
                    code='FAULT_CUTOFF_EXCEEDED',
                    severity='ERROR',
                    team_license=team.get('team_license'),
                    dog_name=team.get('dog_name'),
                    category=team.get('category'),
                    message=f"Fehlerpunkte {total_faults} > {self.FAULTS_CUTOFF} FP (Disqualifikation)",
                ))

    def _validate_duplicates(self, teams: List[Dict]) -> None:
        """Check: Keine Duplikate (gleiche Lizenz + Kategorie)."""
        seen = set()
        for team in teams:
            key = (team.get('team_license'), team.get('category'))
            if key in seen:
                self.issues.append(ValidationIssue(
                    code='DUPLICATE_TEAM',
                    severity='ERROR',
                    team_license=team.get('team_license'),
                    category=team.get('category'),
                    message=f"Team {team.get('team_license')} in Kategorie {team.get('category')} doppelt",
                ))
            seen.add(key)

    def _validate_rank_limits(self, teams: List[Dict]) -> None:
        """
        Check: Rang-Limits pro Kategorie.
        - Top 100 = qualified
        - 101-103 = reserve (max 3 pro Kategorie)
        - 104+ = eliminated
        """
        by_category = {}
        for team in teams:
            cat = team.get('category')
            if cat not in by_category:
                by_category[cat] = []
            by_category[cat].append(team)

        for category, teams_in_cat in by_category.items():
            qualified = [t for t in teams_in_cat if not t.get('is_reserve')]
            reserves = [t for t in teams_in_cat if t.get('is_reserve')]

            # Check: zu viele qualified
            if len(qualified) > self.QUALIFIED_LIMIT:
                self.issues.append(ValidationIssue(
                    code='QUALIFIED_LIMIT_EXCEEDED',
                    severity='WARNING',
                    category=category,
                    message=f"Kategorie {category}: {len(qualified)} qualified, max {self.QUALIFIED_LIMIT}",
                ))

            # Check: zu viele reserves
            if len(reserves) > self.RESERVES_PER_CATEGORY:
                self.issues.append(ValidationIssue(
                    code='RESERVE_QUOTA_EXCEEDED',
                    severity='WARNING',
                    category=category,
                    message=f"Kategorie {category}: {len(reserves)} reserves, max {self.RESERVES_PER_CATEGORY}",
                ))

    def _validate_licenses(self, teams: List[Dict]) -> None:
        """
        Optional: Prüfe, ob Lizenzen in Portal existieren.
        Warnung, kein Error (externe Daten können fehlen).
        """
        for team in teams:
            license_str = team.get('team_license')
            if not license_str:
                continue

            # Prüfe ob Lizenz in der Portal-DB existiert
            # (Person.license oder License-Tabelle, je nach Schema)
            # Für MVP: optional, später ergänzen
            pass

    def get_validation_summary(self) -> Dict[str, Any]:
        """Zusammenfassung der Validierungs-Ergebnisse."""
        errors = [i for i in self.issues if i.severity == 'ERROR']
        warnings = [i for i in self.issues if i.severity == 'WARNING']

        return {
            'total_issues': len(self.issues),
            'errors': len(errors),
            'warnings': len(warnings),
            'is_valid': len(errors) == 0,
            'issues': [i.to_dict() for i in self.issues],
        }

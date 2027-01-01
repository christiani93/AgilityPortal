"""
SAO (Swiss Agility Open) Validierung.

Analog zu WM-Quali: Portal validiert importierte TKAMO-Ergebnisse auf Daten-
Integrität und logische Fehler. KEINE Scoring-Berechnung (macht TKAMO), nur
Kontrolle/Verifikation. SAO-Besonderheit: Alters-Kategorie Ü55/Ü65.
"""

from typing import List, Dict, Any

# ValidationIssue wird mit dem WMQ-Validator geteilt (identische Struktur).
from app.services.wm_quali_validation import ValidationIssue


class SaoValidator:
    """Validierungs-Engine für SAO-Importe (gruppiert nach Kategorie + Altersklasse)."""

    # Fehlerpunkt-Grenze pro Altersklasse — differenziert gemäss SAO-Weisung 2027
    # Ziff. 10 (Wertung und Punktevergabe): Ü55 zählt Resultate bis 5 Fehlerpunkte,
    # Ü65 bis 10 Fehlerpunkte (jeweils ohne Überzeit). Ein Ergebnis oberhalb der
    # für seine Altersklasse gültigen Grenze wird nicht gewertet.
    FAULTS_CUTOFF_BY_BRACKET = {"UE55": 5.0, "UE65": 10.0}
    # Fallback für (eigentlich schon via _validate_age_bracket geflaggte) unbekannte
    # Altersklassen: strengere Ü55-Grenze, damit nichts fälschlich durchrutscht.
    FAULTS_CUTOFF_DEFAULT = 5.0

    # Gültige Werte
    VALID_CATEGORIES = {"S", "M", "I", "L"}
    VALID_AGE_BRACKETS = {"UE55", "UE65"}

    # Reserve-Quote pro Kategorie+Altersklasse (grosszügig; TKAMO liefert die echte
    # Selektion, Portal warnt nur bei Auffälligkeiten).
    RESERVES_PER_GROUP = 3

    def __init__(self, season: int):
        self.season = season
        self.issues: List[ValidationIssue] = []

    def validate_teams(self, teams: List[Dict[str, Any]]) -> List[ValidationIssue]:
        """
        Vollständige Validierung einer SAO-Ranking-Liste.

        Args:
            teams: List von Dicts mit: team_license, dog_name, handler_name,
                   category, age_bracket, total_points, aggregate_rank, is_reserve

        Returns:
            List von ValidationIssue-Objekten (leer wenn OK)
        """
        self.issues = []
        self._validate_age_bracket(teams)
        self._validate_category(teams)
        self._validate_fault_cutoff(teams)
        self._validate_duplicates(teams)
        self._validate_reserve_limits(teams)
        return self.issues

    def _validate_age_bracket(self, teams: List[Dict]) -> None:
        """Check: age_bracket vorhanden und gültig (UE55/UE65)."""
        for team in teams:
            bracket = (team.get('age_bracket') or '').strip().upper()
            if bracket not in self.VALID_AGE_BRACKETS:
                self.issues.append(ValidationIssue(
                    code='INVALID_AGE_BRACKET',
                    severity='ERROR',
                    team_license=team.get('team_license'),
                    dog_name=team.get('dog_name'),
                    category=team.get('category'),
                    message=f"Altersklasse '{team.get('age_bracket')}' ungültig "
                            f"(erwartet: UE55 oder UE65)",
                ))

    def _validate_category(self, teams: List[Dict]) -> None:
        """Check: Grössen-Kategorie gültig (S/M/I/L)."""
        for team in teams:
            cat = (team.get('category') or '').strip().upper()
            if cat not in self.VALID_CATEGORIES:
                self.issues.append(ValidationIssue(
                    code='INVALID_CATEGORY',
                    severity='WARNING',
                    team_license=team.get('team_license'),
                    dog_name=team.get('dog_name'),
                    category=team.get('category'),
                    message=f"Kategorie '{team.get('category')}' ungültig "
                            f"(erwartet: S/M/I/L)",
                ))

    def _validate_fault_cutoff(self, teams: List[Dict]) -> None:
        """Check: total_points (Fehlerpunkte) über der altersklassen-spezifischen
        Grenze (Ü55 ≤ 5, Ü65 ≤ 10 FP; SAO-Weisung 2027 Ziff. 10)."""
        for team in teams:
            total_faults = team.get('total_points', 0)
            bracket = (team.get('age_bracket') or '').strip().upper()
            cutoff = self.FAULTS_CUTOFF_BY_BRACKET.get(bracket, self.FAULTS_CUTOFF_DEFAULT)
            if total_faults and total_faults > cutoff:
                self.issues.append(ValidationIssue(
                    code='FAULT_CUTOFF_EXCEEDED',
                    severity='ERROR',
                    team_license=team.get('team_license'),
                    dog_name=team.get('dog_name'),
                    category=team.get('category'),
                    message=f"Fehlerpunkte {total_faults} > {cutoff} FP "
                            f"({team.get('age_bracket')}, nicht gewertet)",
                ))

    def _validate_duplicates(self, teams: List[Dict]) -> None:
        """Check: Keine Duplikate (gleiche Lizenz + Kategorie + Altersklasse)."""
        seen = set()
        for team in teams:
            key = (
                team.get('team_license'),
                (team.get('category') or '').strip().upper(),
                (team.get('age_bracket') or '').strip().upper(),
            )
            if key in seen:
                self.issues.append(ValidationIssue(
                    code='DUPLICATE_TEAM',
                    severity='ERROR',
                    team_license=team.get('team_license'),
                    category=team.get('category'),
                    message=f"Team {team.get('team_license')} in {key[2]}/{key[1]} doppelt",
                ))
            seen.add(key)

    def _validate_reserve_limits(self, teams: List[Dict]) -> None:
        """Check: Reserve-Quote pro Kategorie+Altersklasse."""
        by_group: Dict[Any, List[Dict]] = {}
        for team in teams:
            grp = (
                (team.get('age_bracket') or '').strip().upper(),
                (team.get('category') or '').strip().upper(),
            )
            by_group.setdefault(grp, []).append(team)

        for (bracket, category), group in by_group.items():
            reserves = [t for t in group if t.get('is_reserve')]
            if len(reserves) > self.RESERVES_PER_GROUP:
                self.issues.append(ValidationIssue(
                    code='RESERVE_QUOTA_EXCEEDED',
                    severity='WARNING',
                    category=category,
                    message=f"{bracket}/{category}: {len(reserves)} Reserves, "
                            f"max {self.RESERVES_PER_GROUP}",
                ))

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

"""Öffentlicher Newsletter-Double-Opt-in-Bestätigungs-Endpoint.

Der Link aus der DOI-Mail landet hier (kein Login nötig). Gültiger Token +
bestehende Einwilligung → newsletter_doi_confirmed=1.
"""
from flask import Blueprint, render_template

from app.extensions import db
from app.models import Person
from app.services.newsletter import confirm_doi_token

newsletter_bp = Blueprint("newsletter", __name__, url_prefix="/newsletter")


@newsletter_bp.get("/confirm/<token>")
def confirm(token):
    person_id = confirm_doi_token(token)
    person = db.session.get(Person, person_id) if person_id is not None else None
    if person is None:
        # Ungültiger/abgelaufener Link.
        return render_template("newsletter/confirm.html", status="invalid"), 400
    if not person.newsletter_consent:
        # Einwilligung wurde zwischenzeitlich zurückgezogen → nicht bestätigen.
        return render_template("newsletter/confirm.html", status="revoked"), 409
    if not person.newsletter_doi_confirmed:
        person.newsletter_doi_confirmed = True
        db.session.commit()
    return render_template("newsletter/confirm.html", status="ok", person=person)

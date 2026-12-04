"""Ranglisten-PDF-Upload: Quali- und Final-Lauf dürfen sich NICHT überschreiben.

Regression für den BCCS-/SKBS-SM-Bug: der Final-Lauf trägt dieselbe
(ring, discipline, category_code, class_level) wie der gleichnamige Quali-Lauf
(z.B. BCCS-Nachwuchs-Final "Agility Intermediate Final", klasse=1 → identisch zur
Klasse-1-Quali). Vor dem Fix (run_name nicht im Dedup-Key) überschrieben sie sich.
"""
import io

from app.extensions import db
from app.models import Event, ResultPDF


API_KEY = "dev-results-key"  # Default in app/__init__.py für Tests


def _post_pdf(client, ext_id, run_name, data_bytes, is_final,
              ring="Ring 1", discipline="agility", category="Intermediate", cls=1):
    return client.post(
        "/api/resultpdf",
        headers={"X-Api-Key": API_KEY},
        content_type="multipart/form-data",
        data={
            "file": (io.BytesIO(data_bytes), f"{run_name}.pdf"),
            "event_external_id": ext_id,
            "run_name": run_name,
            "ring": ring,
            "discipline": discipline,
            "category_code": category,
            "class_level": str(cls),
            "is_final": "true" if is_final else "false",
        },
    )


def test_quali_and_final_coexist(app):
    client = app.test_client()
    ev = Event(name="BCCS Nachwuchs", type="bccs_sm", status="open",
               is_published=True, external_id="bccs-pdf")
    db.session.add(ev)
    db.session.commit()

    # Klasse-1-Quali (is_final=false)
    r1 = _post_pdf(client, "bccs-pdf", "Agility Intermediate 1", b"%PDF-QUALI", False, cls=1)
    assert r1.status_code == 200
    # Nachwuchs-Final: gleiche (ring, disc, cat, class_level=1), aber anderer Name + is_final
    r2 = _post_pdf(client, "bccs-pdf", "Agility Intermediate Final", b"%PDF-FINAL", True, cls=1)
    assert r2.status_code == 200

    pdfs = ResultPDF.query.filter_by(event_id=ev.id).all()
    assert len(pdfs) == 2, "Quali- und Final-PDF müssen koexistieren (nicht überschreiben)"
    by_name = {p.run_name: p for p in pdfs}
    assert bytes(by_name["Agility Intermediate 1"].pdf_data) == b"%PDF-QUALI"
    assert bytes(by_name["Agility Intermediate Final"].pdf_data) == b"%PDF-FINAL"
    assert by_name["Agility Intermediate Final"].is_final is True
    assert by_name["Agility Intermediate 1"].is_final is False


def test_same_run_reupload_replaces(app):
    client = app.test_client()
    ev = Event(name="BCCS", type="bccs_sm", status="open",
               is_published=True, external_id="bccs-pdf2")
    db.session.add(ev)
    db.session.commit()

    _post_pdf(client, "bccs-pdf2", "Agility Large 3", b"%PDF-PRELIM", False, cls=3, category="Large")
    # Derselbe Lauf, jetzt als offizielle Liste (is_final=true) → ersetzt, kein Duplikat
    _post_pdf(client, "bccs-pdf2", "Agility Large 3", b"%PDF-OFFIZIELL", True, cls=3, category="Large")

    pdfs = ResultPDF.query.filter_by(event_id=ev.id).all()
    assert len(pdfs) == 1
    assert bytes(pdfs[0].pdf_data) == b"%PDF-OFFIZIELL"
    assert pdfs[0].is_final is True

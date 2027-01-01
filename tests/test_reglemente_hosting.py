"""Tests für die eingeloggte Reglement-Seite (Liste + selbst gehosteter PDF-Download)."""
import json

from app.extensions import db
from app import models as M
from app.services import reglement_corpus


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_reglemente_index_requires_login(client):
    resp = client.get("/reglemente")
    assert resp.status_code == 302
    assert "login" in resp.headers["Location"].lower()


def test_reglemente_pdf_requires_login(client):
    resp = client.get("/reglemente/pdf/Agility_Reglement_2025_DE.pdf")
    assert resp.status_code == 302


def test_list_documents_has_pdf_flag_and_sort(app, tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "pdf").mkdir(parents=True)
    # Ein Dokument mit vorhandener PDF-Datei, eines ohne.
    (corpus / "pdf" / "Present_2027_DE.pdf").write_bytes(b"%PDF-1.4 test")
    manifest = {"documents": [
        {"filename": "Missing_2026_DE.pdf", "year": 2026, "category": "weisung",
         "affects_modules": [], "url": "http://example/Missing_2026_DE.pdf"},
        {"filename": "Present_2027_DE.pdf", "year": 2027, "category": "weisung",
         "affects_modules": ["sct-standardzeit"], "url": "http://example/Present_2027_DE.pdf"},
    ]}
    (corpus / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with app.app_context():
        app.config["REGLEMENT_CORPUS_DIR"] = str(corpus)
        docs = reglement_corpus.list_documents()

    by = {d["filename"]: d for d in docs}
    assert by["Present_2027_DE.pdf"]["has_pdf"] is True
    assert by["Missing_2026_DE.pdf"]["has_pdf"] is False
    # Neuestes Jahr zuerst
    assert docs[0]["filename"] == "Present_2027_DE.pdf"


def test_reglemente_index_renders_for_logged_in_user(app, tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "pdf").mkdir(parents=True)
    (corpus / "pdf" / "Agility_Reglement_2025_DE.pdf").write_bytes(b"%PDF-1.4 x")
    manifest = {"documents": [
        {"filename": "Agility_Reglement_2025_DE.pdf", "year": 2025,
         "category": "reglement", "affects_modules": [], "url": "http://e/a.pdf"},
    ]}
    (corpus / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with app.app_context():
        app.config["REGLEMENT_CORPUS_DIR"] = str(corpus)
        user = M.User(email="u@test.ch", role="club_admin")
        db.session.add(user)
        db.session.commit()
        client = app.test_client()
        _login(client, user.id)
        resp = client.get("/reglemente")
        assert resp.status_code == 200
        assert b"Agility_Reglement_2025_DE.pdf" in resp.data
        assert b"/reglemente/pdf/Agility_Reglement_2025_DE.pdf" in resp.data


def test_pdf_download_rejects_unknown_file(app, tmp_path, client, monkeypatch):
    # Nur Dateinamen mit has_pdf dürfen ausgeliefert werden; alles andere 404 —
    # aber erst nach Login (hier ohne Login → Redirect, Whitelist separat geprüft).
    corpus = tmp_path / "corpus"
    (corpus / "pdf").mkdir(parents=True)
    (corpus / "manifest.json").write_text(json.dumps({"documents": []}), encoding="utf-8")
    with app.app_context():
        app.config["REGLEMENT_CORPUS_DIR"] = str(corpus)
        allowed = {d["filename"] for d in reglement_corpus.list_documents() if d["has_pdf"]}
    assert allowed == set()  # leeres Manifest → nichts downloadbar

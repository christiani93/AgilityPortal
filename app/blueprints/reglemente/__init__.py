"""Eingeloggte Reglement-Seite: Liste + selbst gehosteter PDF-Download + Suche.

Die PDFs/Volltexte liegen im geteilten Reglement-Corpus (``REGLEMENT_CORPUS_DIR``),
befüllt vom Reglement-Monitor (AdminPortal). Diese Seite ist rein lesend und für
alle eingeloggten Nutzer zugänglich (die Admin-Suche ``/admin/reglement`` bleibt
zusätzlich superadmin-/key-gated).
"""
import os

from flask import (Blueprint, render_template, request, abort,
                   send_from_directory)
from flask_login import login_required

from app.services import reglement_corpus

reglemente_bp = Blueprint("reglemente", __name__)


@reglemente_bp.get("/reglemente")
@login_required
def reglemente_index():
    query = (request.args.get("q") or "").strip()
    status = reglement_corpus.corpus_status()
    documents = reglement_corpus.list_documents()
    results = reglement_corpus.search(query) if query else None
    return render_template(
        "reglemente/index.html",
        status=status,
        documents=documents,
        results=results,
        query=query,
    )


@reglemente_bp.get("/reglemente/pdf/<path:filename>")
@login_required
def reglemente_pdf(filename):
    """Selbst gehosteter PDF-Download. Doppelt pfad-sicher: nur Dateinamen, die als
    herunterladbares Dokument im Manifest stehen (Whitelist), werden ausgeliefert;
    ``send_from_directory`` verhindert zusätzlich Directory-Traversal."""
    allowed = {d["filename"] for d in reglement_corpus.list_documents() if d["has_pdf"]}
    if filename not in allowed:
        abort(404)
    return send_from_directory(reglement_corpus.pdf_dir(), filename,
                               mimetype="application/pdf")

"""Liest die ersten Ranglisten-Zeilen aus den kombinierten BCCS-Final-PDFs.
Aufruf: python -I read_bccs_pdf.py <pdf> [<pdf> ...]
"""
import sys
import pdfplumber

for path in sys.argv[1:]:
    print("=" * 70)
    print("FILE:", path)
    with pdfplumber.open(path) as pdf:
        text = pdf.pages[0].extract_text() or ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # Kopf + die ersten ~5 Daten-Zeilen zeigen
    for ln in lines[:12]:
        print("  ", ln)

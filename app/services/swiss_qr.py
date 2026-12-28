"""
Swiss-QR-Code (SPC — Swiss Payments Code) für Zahlungen in der Bestätigungsmail.

Phase 1 (ohne QR-IBAN): normale IBAN, Referenztyp ``NON``, Verwendungszweck als
unstrukturierte Mitteilung (max. 140 Zeichen). Das reicht zum Scannen + Ausfüllen
in jeder Banking-App; ein automatischer Buchungsabgleich (QR-Referenz) kommt erst
mit QR-IBAN (Anmeldung V2 über Bexio).

Adresse IMMER strukturiert (Typ ``S``): Strasse / Hausnr. / PLZ / Ort / Land als
getrennte Felder. Die kombinierte Adresse (Typ ``K``) wurde von SIX per 21.11.2025
abgeschafft; PostFinance verarbeitet Typ ``K`` nur noch bis 21.11.2026 → danach
weisen Banking-Apps den Code ab (lesbar bleibt er, aber nicht buchbar). Siehe
SIX Implementation Guidelines v2.4, Kap. 4.2.2.

Rendering bewusst über ``qrcode`` + Pillow (beide reine Python-/Pillow-Abhängig-
keiten, kein Cairo/SVG→PNG) → direkt ein PNG, das Gmail & Co. als gehostetes Bild
anzeigen (Data-URI/Inline-SVG rendert Gmail nicht).
"""

import io

import qrcode
from qrcode.constants import ERROR_CORRECT_M
from PIL import Image, ImageDraw

# Swiss-QR benötigt Fehlerkorrektur-Level M (Vorgabe SIX-Implementation-Guidelines).
_QR_VERSION = "0200"


def _clean_iban(iban: str) -> str:
    return (iban or "").replace(" ", "").upper().strip()


def _fmt_amount(amount) -> str:
    """Betrag ohne Tausender-Trennzeichen, Punkt als Dezimaltrenner (z.B. 50.00).
    Leerer String = offener Betrag (Zahler trägt selbst ein)."""
    if amount is None or amount == "":
        return ""
    try:
        return f"{float(amount):.2f}"
    except (TypeError, ValueError):
        return ""


def build_spc_payload(*, iban: str, creditor_name: str, creditor_address: str,
                      creditor_postal_code: str, creditor_city: str,
                      creditor_country: str = "CH", amount=None,
                      currency: str = "CHF", message: str = "") -> str:
    """Baut den SPC-Payload (Version 0200) mit strukturierter Adresse ("S") und
    Referenztyp ``NON``. Die 31 Elemente sind durch CRLF getrennt; Reihenfolge
    laut QR-bill-Spezifikation (Cdtr / UltmtCdtr / CcyAmt / UltmtDbtr / RmtInf)."""
    iban = _clean_iban(iban)
    if not iban:
        raise ValueError("IBAN fehlt für Swiss-QR")
    if not (creditor_name and creditor_postal_code and creditor_city):
        raise ValueError("Kontoinhaber, PLZ und Ort sind für Swiss-QR Pflicht")

    country = (creditor_country or "CH").strip().upper()[:2] or "CH"
    # Strukturierte Adresse (Typ "S"): getrennte Felder. Hausnummer haben wir nicht
    # separat → ganze Strasse+Nr. ins Strassenfeld (Feld 7), Hausnr.-Feld (8) leer.
    # PLZ max. 16, Ort max. 35 Zeichen laut Spec.
    street = (creditor_address or "").strip()[:70]
    postal_code = creditor_postal_code.strip()[:16]
    town = creditor_city.strip()[:35]
    msg = (message or "").strip()[:140]

    fields = [
        "SPC",                       # 1  QRType
        _QR_VERSION,                 # 2  Version
        "1",                         # 3  Coding (UTF-8)
        iban,                        # 4  IBAN
        "S",                         # 5  Cdtr AdrTp (strukturiert)
        creditor_name.strip()[:70],  # 6  Cdtr Name
        street,                      # 7  Cdtr Strasse (ohne Hausnr.)
        "",                          # 8  Cdtr Hausnummer (leer — in Strasse enthalten)
        postal_code,                 # 9  Cdtr PLZ
        town,                        # 10 Cdtr Ort
        country,                     # 11 Cdtr Ctry
        "", "", "", "", "", "", "",  # 12-18 UltmtCdtr (reserviert, leer)
        _fmt_amount(amount),         # 19 Amt
        (currency or "CHF").upper(), # 20 Ccy
        "", "", "", "", "", "", "",  # 21-27 UltmtDbtr (leer)
        "NON",                       # 28 RmtInf Tp (keine QR-Referenz)
        "",                          # 29 RmtInf Ref (leer bei NON)
        msg,                         # 30 AddInf Ustrd (unstrukturiert)
        "EPD",                       # 31 Trailer
    ]
    return "\r\n".join(fields)


def _draw_swiss_cross(img: Image.Image, code_width: int) -> None:
    """Zeichnet das Schweizerkreuz mittig in den QR-Code, spec-konform:
    Das Kreuz ist 7 mm auf einem 46 mm-Code (ohne Ruhezone) → Seitenlänge =
    7/46 der reinen Code-Breite (``code_width`` = Module × box_size, ohne Border).
    Proportionen (schwarzes Quadrat, weisser Rahmen, Balken) wie in der SIX-Vorlage."""
    w, _ = img.size
    s = round(code_width * 7 / 46)          # Aussenkante (weisser Rahmen) = 7 mm
    black = round(s * 0.92)                  # schwarzes Quadrat
    arm_long = round(s * 0.58)               # Balkenlänge des weissen Kreuzes
    arm_short = round(s * 0.17)              # Balkenbreite
    cx = cy = w // 2
    draw = ImageDraw.Draw(img)
    draw.rectangle([cx - s // 2, cy - s // 2, cx + s // 2, cy + s // 2], fill="white")
    draw.rectangle([cx - black // 2, cy - black // 2, cx + black // 2, cy + black // 2], fill="black")
    draw.rectangle([cx - arm_short // 2, cy - arm_long // 2, cx + arm_short // 2, cy + arm_long // 2], fill="white")
    draw.rectangle([cx - arm_long // 2, cy - arm_short // 2, cx + arm_long // 2, cy + arm_short // 2], fill="white")


def render_qr_png(payload: str, *, box_size: int = 10, with_cross: bool = True) -> bytes:
    """Rendert den SPC-Payload als PNG (bytes).

    box_size 10 + border 4 (Pflicht-Ruhezone) → hohe native Auflösung, damit der
    im Mail auf ~300 px dargestellte Code scharf bleibt (Scannen vom Bildschirm)."""
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=box_size, border=4)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    if with_cross:
        _draw_swiss_cross(img, code_width=qr.modules_count * box_size)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()

"""Tests für den Swiss-QR-Zahlcode (Payload, PNG, Token, öffentliche Route)."""

from datetime import datetime

import pytest

from app.models import (Club, Organiser, Event, Dog, LicenseKind,
                        Registration, RegistrationStatus)
from app.services import swiss_qr, payment_qr


# ── SPC-Payload ───────────────────────────────────────────────────────────────

def test_payload_structure():
    payload = swiss_qr.build_spc_payload(
        iban="CH93 0076 2011 6238 5295 7", creditor_name="Agility Club Bern",
        creditor_address="Musterstrasse 12", creditor_postal_code="3000",
        creditor_city="Bern", amount=45, message="Startgeld Test, 13.03.2027, Lizenz 12345")
    lines = payload.split("\r\n")
    assert len(lines) == 31
    assert lines[0] == "SPC"
    assert lines[1] == "0200"
    assert lines[2] == "1"
    assert lines[3] == "CH9300762011623852957"      # IBAN ohne Leerzeichen
    assert lines[4] == "S"                            # strukturierte Adresse (Typ K seit 21.11.2025 abgeschafft)
    assert lines[5] == "Agility Club Bern"
    assert lines[6] == "Musterstrasse 12"             # Strasse (Hausnr. im Feld enthalten)
    assert lines[7] == ""                             # Hausnummer-Feld leer
    assert lines[8] == "3000"                         # PLZ
    assert lines[9] == "Bern"                         # Ort
    assert lines[18] == "45.00"                       # Betrag
    assert lines[19] == "CHF"
    assert lines[27] == "NON"                         # keine QR-Referenz
    assert lines[28] == ""                            # Referenz leer
    assert "Lizenz 12345" in lines[29]
    assert lines[30] == "EPD"


def test_payload_open_amount():
    payload = swiss_qr.build_spc_payload(
        iban="CH9300762011623852957", creditor_name="X",
        creditor_address="", creditor_postal_code="3000", creditor_city="Bern")
    assert payload.split("\r\n")[18] == ""            # offener Betrag


def test_payload_requires_iban_and_address():
    with pytest.raises(ValueError):
        swiss_qr.build_spc_payload(iban="", creditor_name="X",
                                   creditor_address="", creditor_postal_code="3000",
                                   creditor_city="Bern")
    with pytest.raises(ValueError):
        swiss_qr.build_spc_payload(iban="CH9300762011623852957", creditor_name="X",
                                   creditor_address="", creditor_postal_code="",
                                   creditor_city="")


def test_render_png_magic():
    payload = swiss_qr.build_spc_payload(
        iban="CH9300762011623852957", creditor_name="X",
        creditor_address="", creditor_postal_code="3000", creditor_city="Bern")
    png = swiss_qr.render_qr_png(payload)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# ── has_payment_qr ──────────────────────────────────────────────────────────────

def test_has_payment_qr_property():
    o = Organiser(name="X", slug="x")
    assert o.has_payment_qr is False
    o.payment_iban = "CH9300762011623852957"
    o.payment_creditor_name = "Club"
    o.payment_creditor_postal_code = "3000"
    o.payment_creditor_city = "Bern"
    assert o.has_payment_qr is True


# ── Token + Route ────────────────────────────────────────────────────────────────

def _make_registration(database, *, with_bank=True):
    club = Club(name="Verein", vereinsnummer="1234")
    database.session.add(club)
    database.session.flush()
    org = Organiser(club_id=club.id, name="Veranstalter", slug="v")
    if with_bank:
        org.payment_iban = "CH9300762011623852957"
        org.payment_creditor_name = "Veranstalter"
        org.payment_creditor_postal_code = "3000"
        org.payment_creditor_city = "Bern"
        org.payment_creditor_country = "CH"
    database.session.add(org)
    database.session.flush()
    ev = Event(name="Testturnier", starts_at=datetime(2027, 3, 13),
               organiser_id=org.id, entry_fee=45)
    dog = Dog(name="Rex", license_no="12345", license_kind=LicenseKind.CH)
    database.session.add_all([ev, dog])
    database.session.flush()
    reg = Registration(event_id=ev.id, dog_id=dog.id, class_level=1,
                       category_code="Small", status=RegistrationStatus.CONFIRMED)
    database.session.add(reg)
    database.session.commit()
    return reg


def test_qr_message_format(app, database):
    with app.app_context():
        reg = _make_registration(database)
        msg = payment_qr.qr_message(reg.event, reg.dog)
        assert msg.startswith("Startgeld, Testturnier")
        assert "13.03.2027" in msg
        assert "Lizenz 12345" in msg


def test_token_roundtrip(app, database):
    with app.app_context():
        reg = _make_registration(database)
        token = payment_qr.make_token(reg.id)
        assert payment_qr.load_token(token) == reg.id
        assert payment_qr.load_token("garbage") is None


def test_payment_qr_route_serves_png(app, client, database):
    with app.app_context():
        reg = _make_registration(database)
        token = payment_qr.make_token(reg.id)
    resp = client.get(f"/pay/qr/{token}.png")
    assert resp.status_code == 200
    assert resp.mimetype == "image/png"
    assert resp.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_payment_qr_route_bad_token_404(client):
    assert client.get("/pay/qr/not-a-real-token.png").status_code == 404


def test_payment_qr_route_without_bank_404(app, client, database):
    with app.app_context():
        reg = _make_registration(database, with_bank=False)
        token = payment_qr.make_token(reg.id)
    assert client.get(f"/pay/qr/{token}.png").status_code == 404


# ── Sammel-QR (mehrere Anmeldungen) ──────────────────────────────────────────────

def _make_two_registrations(database):
    """Zwei Anmeldungen (2 Hunde) desselben Events/Veranstalters mit Bankangaben."""
    club = Club(name="Verein", vereinsnummer="1234")
    database.session.add(club)
    database.session.flush()
    org = Organiser(club_id=club.id, name="Veranstalter", slug="v",
                    payment_iban="CH9300762011623852957", payment_creditor_name="Veranstalter",
                    payment_creditor_postal_code="3000", payment_creditor_city="Bern",
                    payment_creditor_country="CH")
    database.session.add(org)
    database.session.flush()
    ev = Event(name="Testturnier", starts_at=datetime(2027, 3, 13),
               organiser_id=org.id, entry_fee=45)
    dog_a = Dog(name="Alpha", license_no="111", license_kind=LicenseKind.CH)
    dog_b = Dog(name="Bravo", license_no="222", license_kind=LicenseKind.CH)
    database.session.add_all([ev, dog_a, dog_b])
    database.session.flush()
    r1 = Registration(event_id=ev.id, dog_id=dog_a.id, class_level=1,
                      category_code="Small", status=RegistrationStatus.CONFIRMED)
    r2 = Registration(event_id=ev.id, dog_id=dog_b.id, class_level=1,
                      category_code="Large", status=RegistrationStatus.CONFIRMED)
    database.session.add_all([r1, r2])
    database.session.commit()
    return r1, r2


def test_batch_token_roundtrip(app, database):
    with app.app_context():
        r1, r2 = _make_two_registrations(database)
        token = payment_qr.make_batch_token([r1.id, r2.id])
        assert payment_qr.load_batch_token(token) == [r1.id, r2.id]
        assert payment_qr.load_batch_token("garbage") is None


def test_batch_payload_sums_amount_and_structured(app, database):
    with app.app_context():
        r1, r2 = _make_two_registrations(database)
        png = payment_qr.payment_qr_png_for_registrations([r1, r2])
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        # Payload direkt prüfen: Typ S + Summe 90.00 (2 × 45)
        payload = swiss_qr.build_spc_payload(
            iban="CH9300762011623852957", creditor_name="Veranstalter",
            creditor_address="", creditor_postal_code="3000", creditor_city="Bern",
            amount=90.0, message=payment_qr.batch_qr_message(r1.event, [r1.dog, r2.dog]))
        lines = payload.split("\r\n")
        assert lines[4] == "S"
        assert lines[18] == "90.00"
        assert "Alpha" in lines[29] and "Bravo" in lines[29]


def test_batch_qr_route_serves_png(app, client, database):
    with app.app_context():
        r1, r2 = _make_two_registrations(database)
        token = payment_qr.make_batch_token([r1.id, r2.id])
    resp = client.get(f"/pay/qr/batch/{token}.png")
    assert resp.status_code == 200
    assert resp.mimetype == "image/png"
    assert resp.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_batch_qr_route_bad_token_404(client):
    assert client.get("/pay/qr/batch/not-a-real-token.png").status_code == 404

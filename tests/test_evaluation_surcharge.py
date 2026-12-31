"""Sonderwertungs-Zuschläge: Registration.total_fee = Startgeld + aktive Zuschläge.

Additiv und getrennt pro Wertung (ein Team kann SKBS-SM UND FMBB laufen).
"""
from decimal import Decimal

from app.models import Event, Registration


def _reg(entry_fee=None, skbs=False, fmbb=False, bccs=False, **ev_kw):
    ev = Event(entry_fee=entry_fee, **ev_kw)
    reg = Registration()
    reg.event = ev
    reg.skbs_sm = skbs
    reg.is_fmbb = fmbb
    reg.bccs_sm = bccs
    return reg


def test_no_surcharge_total_equals_entry_fee():
    reg = _reg(entry_fee=Decimal("45.00"))
    assert reg.applied_surcharge == Decimal("0")
    assert reg.total_fee == Decimal("45.00")


def test_flag_set_but_event_has_no_surcharge_adds_nothing():
    reg = _reg(entry_fee=Decimal("45.00"), skbs=True)  # surcharge_skbs_sm = None
    assert reg.total_fee == Decimal("45.00")


def test_single_surcharge_applied():
    reg = _reg(entry_fee=Decimal("45.00"), skbs=True,
               surcharge_skbs_sm=Decimal("10.00"))
    assert reg.applied_surcharge == Decimal("10.00")
    assert reg.total_fee == Decimal("55.00")


def test_surcharges_are_additive_across_evaluations():
    reg = _reg(entry_fee=Decimal("45.00"), skbs=True, fmbb=True,
               surcharge_skbs_sm=Decimal("10.00"),
               surcharge_fmbb=Decimal("15.00"),
               surcharge_bccs_sm=Decimal("5.00"))  # bccs flag NOT set
    assert reg.applied_surcharge == Decimal("25.00")  # skbs + fmbb, nicht bccs
    assert reg.total_fee == Decimal("70.00")


def test_surcharge_only_for_active_flag():
    reg = _reg(entry_fee=Decimal("45.00"), bccs=True,
               surcharge_skbs_sm=Decimal("10.00"),
               surcharge_bccs_sm=Decimal("8.00"))
    assert reg.applied_surcharge == Decimal("8.00")
    assert reg.total_fee == Decimal("53.00")


def test_free_event_total_fee_none():
    reg = _reg(entry_fee=None, skbs=True, surcharge_skbs_sm=Decimal("10.00"))
    assert reg.total_fee is None  # kein Startgeld → kein Betrag/QR

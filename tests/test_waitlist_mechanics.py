"""Tests für die aktive Wartelisten-Mechanik (ConfirmationPolicy.AFTER_DEADLINE):
Kapazitäts-/Wartelisten-Logik, 85%-Warnung, Zuteilungs-Mail mit QR + Zahlungsfrist,
und die Admin-Zuteilungs-Routen (confirm/reject/first-come/lottery/promote-next).
"""
from datetime import datetime, timedelta

from app.extensions import db
from app import models as M
from app.models import (Club, Organiser, Event, ConfirmationPolicy,
                        RegistrationStatus, Dog, LicenseKind, Person, Registration)
from app.services import registration_service as rs


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _seed(database, policy=ConfirmationPolicy.AFTER_DEADLINE, max_participants=3, n=0):
    club = Club(name="WL-Verein", vereinsnummer=f"88{n}")
    database.session.add(club)
    database.session.flush()
    org = Organiser(
        club_id=club.id, name="WL-Verein", slug="default",
        default_confirmation_policy=policy,
        payment_iban="CH9300762011623852957", payment_creditor_name="WL-Verein",
        payment_creditor_address="Musterstr. 1", payment_creditor_postal_code="3000",
        payment_creditor_city="Bern")
    database.session.add(org)
    database.session.flush()
    ev = Event(name="WL-Event", starts_at=datetime(2027, 3, 1), organiser_id=org.id,
               organiser_club_id=club.id, entry_fee=30, max_participants=max_participants,
               payment_deadline_days=7)
    database.session.add(ev)
    database.session.commit()
    return club, org, ev


def _add_reg(database, ev, status=RegistrationStatus.PENDING, idx=0, created=None):
    dog = Dog(name=f"Dog{idx}", license_no=f"9{ev.id}00{idx}", license_kind=LicenseKind.CH)
    handler = Person(first_name="H", last_name=str(idx), email=f"h{ev.id}-{idx}@test.ch")
    database.session.add_all([dog, handler])
    database.session.flush()
    reg = Registration(event_id=ev.id, dog_id=dog.id, handler_id=handler.id,
                       status=status, class_level=1, category_code="Large")
    if created:
        reg.created_at = created
    database.session.add(reg)
    database.session.commit()
    return reg


# ── Kapazitäts-/Wartelisten-Logik ─────────────────────────────────────────────

def test_capacity_counts_only_occupying_statuses(database):
    _, _, ev = _seed(database, max_participants=5)
    _add_reg(database, ev, RegistrationStatus.PENDING, 1)
    _add_reg(database, ev, RegistrationStatus.CONFIRMED, 2)
    _add_reg(database, ev, RegistrationStatus.WAITLIST, 3)   # zählt NICHT
    _add_reg(database, ev, RegistrationStatus.CANCELLED, 4)  # zählt NICHT
    is_full, count, max_cap, percent = rs.capacity_state(ev)
    assert count == 2
    assert max_cap == 5
    assert is_full is False


def test_should_waitlist_true_when_full_after_deadline(database):
    _, _, ev = _seed(database, ConfirmationPolicy.AFTER_DEADLINE, max_participants=2)
    _add_reg(database, ev, RegistrationStatus.PENDING, 1)
    _add_reg(database, ev, RegistrationStatus.PENDING, 2)
    assert rs.should_waitlist(ev) is True


def test_should_waitlist_false_when_not_full(database):
    _, _, ev = _seed(database, ConfirmationPolicy.AFTER_DEADLINE, max_participants=3)
    _add_reg(database, ev, RegistrationStatus.PENDING, 1)
    assert rs.should_waitlist(ev) is False


def test_should_waitlist_false_for_other_policy(database):
    _, _, ev = _seed(database, ConfirmationPolicy.ON_PAYMENT, max_participants=1)
    _add_reg(database, ev, RegistrationStatus.PENDING, 1)
    # Voll, aber nicht AFTER_DEADLINE → keine Warteliste.
    assert rs.should_waitlist(ev) is False


# ── 85%-Kapazitätswarnung ─────────────────────────────────────────────────────

def test_capacity_warning_sent_at_threshold(database, monkeypatch):
    from app.services import email_service
    sent = []
    monkeypatch.setattr(email_service, "send_capacity_warning",
                        lambda ev, c, m: sent.append((ev.id, c, m)))
    _, _, ev = _seed(database, max_participants=4)  # 85% von 4 = 3.4 → ab 4? nein: 3/4=0.75, 4/4=1.0
    # Mit max=4: 3/4 = 75% (<85), 4/4 = 100% (>=85). Wir brauchen >=85%.
    _add_reg(database, ev, RegistrationStatus.PENDING, 1)
    _add_reg(database, ev, RegistrationStatus.PENDING, 2)
    _add_reg(database, ev, RegistrationStatus.PENDING, 3)
    assert rs.maybe_send_capacity_warning(ev) is False   # 75%
    assert sent == []
    _add_reg(database, ev, RegistrationStatus.PENDING, 4)
    assert rs.maybe_send_capacity_warning(ev) is True     # 100%
    assert len(sent) == 1
    assert ev.capacity_warning_sent_at is not None


def test_capacity_warning_idempotent(database, monkeypatch):
    from app.services import email_service
    sent = []
    monkeypatch.setattr(email_service, "send_capacity_warning",
                        lambda ev, c, m: sent.append(ev.id))
    _, _, ev = _seed(database, max_participants=2)
    _add_reg(database, ev, RegistrationStatus.PENDING, 1)
    _add_reg(database, ev, RegistrationStatus.PENDING, 2)
    assert rs.maybe_send_capacity_warning(ev) is True
    assert rs.maybe_send_capacity_warning(ev) is False   # nicht erneut
    assert len(sent) == 1


# ── Zuteilungs-Mail (QR erzwungen + Zahlungsfrist) ────────────────────────────

def test_allocation_mail_forces_qr_and_deadline(database, monkeypatch):
    """force_payment=True erzeugt QR auch bei AFTER_DEADLINE und zeigt die Frist."""
    from app.services import email_service, payment_qr, mailer
    qr_calls = []
    sent_html = {}
    monkeypatch.setattr(payment_qr, "payment_qr_url",
                        lambda reg: qr_calls.append(reg.id) or "http://x/pay/qr/t.png")
    monkeypatch.setattr(payment_qr, "qr_message", lambda *a, **k: "msg")
    monkeypatch.setattr(mailer, "send_email",
                        lambda **kw: sent_html.update(kw) or True)

    _, _, ev = _seed(database, ConfirmationPolicy.AFTER_DEADLINE)
    reg = _add_reg(database, ev, RegistrationStatus.CONFIRMED, 1)
    reg.confirmed_at = datetime(2027, 1, 1, 12, 0)
    database.session.commit()

    email_service.send_registration_confirmation(reg, force_payment=True)
    assert reg.id in qr_calls                       # QR trotz AFTER_DEADLINE
    # Zahlungsfrist = confirmed_at + 7 Tage → 08.01.2027 im HTML
    assert "08.01.2027" in sent_html["html"]
    assert "zugeteilt" in sent_html["subject"].lower()


def test_waitlist_and_rejection_mail_send(database, monkeypatch):
    from app.services import email_service, mailer
    calls = []
    monkeypatch.setattr(mailer, "send_email", lambda **kw: calls.append(kw["subject"]) or True)
    _, _, ev = _seed(database)
    reg = _add_reg(database, ev, RegistrationStatus.WAITLIST, 1)
    email_service.send_waitlist_notification(reg)
    email_service.send_rejection_email(reg)
    assert len(calls) == 2


# ── Admin-Zuteilungs-Routen ───────────────────────────────────────────────────

def _admin_for(database, club):
    admin = M.User(email=f"admin{club.id}@test.ch", role="club_admin")
    database.session.add(admin)
    database.session.flush()
    admin.club_id = club.id
    database.session.commit()
    return admin


def test_route_confirm_allocates_and_mails(app, monkeypatch):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        from app.services import mailer
        mails = []
        monkeypatch.setattr(mailer, "send_email", lambda **kw: mails.append(kw) or True)
        club, org, ev = _seed(db, ConfirmationPolicy.AFTER_DEADLINE)
        admin = _admin_for(db, club)
        reg = _add_reg(db, ev, RegistrationStatus.WAITLIST, 1)
        reg_id, ev_id = reg.id, ev.id

        client = app.test_client()
        _login(client, admin.id)
        resp = client.post(f"/club/events/{ev_id}/waitlist/confirm",
                           data={"reg_id": reg_id})
        assert resp.status_code == 302
        db.session.refresh(reg)
        assert reg.status == RegistrationStatus.CONFIRMED
        assert reg.confirmed_at is not None
        assert len(mails) == 1


def test_route_first_come_orders_by_created_at(app, monkeypatch):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        from app.services import mailer
        monkeypatch.setattr(mailer, "send_email", lambda **kw: True)
        club, org, ev = _seed(db, ConfirmationPolicy.AFTER_DEADLINE)
        admin = _admin_for(db, club)
        old = _add_reg(db, ev, RegistrationStatus.WAITLIST, 1,
                       created=datetime(2027, 1, 1))
        new = _add_reg(db, ev, RegistrationStatus.WAITLIST, 2,
                       created=datetime(2027, 1, 5))
        ev_id, old_id, new_id = ev.id, old.id, new.id

        client = app.test_client()
        _login(client, admin.id)
        client.post(f"/club/events/{ev_id}/waitlist/first-come", data={"count": 1})
        db.session.refresh(old); db.session.refresh(new)
        assert old.status == RegistrationStatus.CONFIRMED   # ältere zuerst
        assert new.status == RegistrationStatus.WAITLIST


def test_route_promote_next_and_reject(app, monkeypatch):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        from app.services import mailer
        monkeypatch.setattr(mailer, "send_email", lambda **kw: True)
        club, org, ev = _seed(db, ConfirmationPolicy.AFTER_DEADLINE)
        admin = _admin_for(db, club)
        a = _add_reg(db, ev, RegistrationStatus.WAITLIST, 1, created=datetime(2027, 1, 1))
        b = _add_reg(db, ev, RegistrationStatus.WAITLIST, 2, created=datetime(2027, 1, 2))
        ev_id, a_id, b_id = ev.id, a.id, b.id

        client = app.test_client()
        _login(client, admin.id)
        # Nachrücken → älteste (a) wird CONFIRMED
        client.post(f"/club/events/{ev_id}/waitlist/promote-next")
        db.session.refresh(a)
        assert a.status == RegistrationStatus.CONFIRMED
        # Ablehnen von b → CANCELLED
        client.post(f"/club/events/{ev_id}/waitlist/reject", data={"reg_id": b_id})
        db.session.refresh(b)
        assert b.status == RegistrationStatus.CANCELLED


def test_route_waitlist_page_renders(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        club, org, ev = _seed(db, ConfirmationPolicy.AFTER_DEADLINE)
        admin = _admin_for(db, club)
        _add_reg(db, ev, RegistrationStatus.WAITLIST, 1)
        ev_id = ev.id
        client = app.test_client()
        _login(client, admin.id)
        resp = client.get(f"/club/events/{ev_id}/waitlist")
        assert resp.status_code == 200
        assert "Warteliste" in resp.get_data(as_text=True)

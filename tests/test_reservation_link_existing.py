"""
Tests für das Verknüpfen eines Turniers mit einer per ID bekannten
AdminPortal-Reservation (z.B. dort direkt erfasst, noch ohne Turnier-Link).

Deckt ab:
- Service `reservation_sync.fetch_reservation` / `link_existing_reservation`
  (requests.get/patch gemockt, kein echter AdminPortal-Call)
- Route `event_reservation_link`: nur Superadmin (Club-Admin -> 404), setzt
  `event.reservation_id` und synchronisiert
"""
from datetime import datetime

import pytest

from app.extensions import db
from app import models as M
from app.services import reservation_sync


class _FakeGetResp:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


class _FakePatchResp:
    def raise_for_status(self):
        pass


@pytest.fixture()
def cfg(app):
    with app.app_context():
        app.config["WEBSITE_API_URL"] = "https://admin.example.test"
        app.config["WEBSITE_API_TOKEN"] = "tok"
        app.config["WTF_CSRF_ENABLED"] = False
        yield app


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_fetch_reservation_not_found(cfg, monkeypatch):
    with cfg.app_context():
        monkeypatch.setattr(reservation_sync.requests, "get",
                             lambda *a, **k: _FakeGetResp(status_code=404))
        data, err = reservation_sync.fetch_reservation(999)
        assert data is None
        assert "nicht gefunden" in err


def test_link_existing_reservation_sets_id_and_syncs(cfg, monkeypatch):
    with cfg.app_context():
        e = M.Event(name="Meeting", starts_at=datetime(2027, 1, 30), ais_turniernummer=12374)
        db.session.add(e)
        db.session.commit()

        monkeypatch.setattr(reservation_sync.requests, "get",
                             lambda *a, **k: _FakeGetResp(data={"id": 65, "event_name": "Seeland"}))
        captured = {}

        def fake_patch(url, json=None, headers=None, timeout=None):
            captured["url"] = url
            captured["json"] = json
            return _FakePatchResp()

        monkeypatch.setattr(reservation_sync.requests, "patch", fake_patch)

        ok, err = reservation_sync.link_existing_reservation(e, 65)
        assert ok, err
        assert e.reservation_id == 65
        assert captured["url"].endswith("/api/reservations/65")


def test_route_404_for_club_admin(cfg, monkeypatch):
    with cfg.app_context():
        club = M.Club(vereinsnummer="V1", name="Club")
        club_admin = M.User(email="clubadmin@test.ch", role="club_admin", club=club)
        db.session.add_all([club, club_admin])
        db.session.flush()
        event = M.Event(name="Event", organiser_club_id=club.id)
        db.session.add(event)
        db.session.commit()

        client = cfg.test_client()
        _login(client, club_admin.id)
        resp = client.post(f"/club/events/{event.id}/reservation-link", data={"reservation_id": "65"})
        assert resp.status_code == 404


def test_route_links_for_superadmin(cfg, monkeypatch):
    with cfg.app_context():
        superadmin = M.User(email="super@test.ch", role="superadmin")
        db.session.add(superadmin)
        db.session.flush()
        event = M.Event(name="Event", starts_at=datetime(2027, 1, 30))
        db.session.add(event)
        db.session.commit()
        event_id = event.id

        monkeypatch.setattr(reservation_sync.requests, "get",
                             lambda *a, **k: _FakeGetResp(data={"id": 65}))
        monkeypatch.setattr(reservation_sync.requests, "patch",
                             lambda *a, **k: _FakePatchResp())

        client = cfg.test_client()
        _login(client, superadmin.id)
        resp = client.post(f"/club/events/{event_id}/reservation-link",
                            data={"reservation_id": "65"}, follow_redirects=True)
        assert resp.status_code == 200

        linked = db.session.get(M.Event, event_id)
        assert linked.reservation_id == 65

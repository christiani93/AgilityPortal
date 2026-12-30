"""Tests für die SEO-Endpunkte: robots.txt + dynamische sitemap.xml, plus die
Meta-Tags/Schema.org auf den öffentlichen Event-Seiten."""
from datetime import datetime

from app.extensions import db
from app.models import Club, Event


def _published_event(name, starts_at):
    club = Club(name="SEO-Verein", vereinsnummer="7001")
    db.session.add(club)
    db.session.flush()
    ev = Event(name=name, starts_at=starts_at, organiser_club_id=club.id,
               is_published=True, is_test=False, location="Bern")
    db.session.add(ev)
    db.session.commit()
    return ev


def test_robots_txt(app):
    with app.app_context():
        client = app.test_client()
        resp = client.get("/robots.txt")
        assert resp.status_code == 200
        assert resp.mimetype == "text/plain"
        body = resp.get_data(as_text=True)
        assert "Disallow: /admin/" in body
        assert "Disallow: /club/" in body
        assert "Sitemap:" in body
        assert "/sitemap.xml" in body


def test_sitemap_lists_published_events(app):
    with app.app_context():
        ev = _published_event("Future Turnier", datetime(2099, 6, 1))
        ev_id = ev.id
        client = app.test_client()
        resp = client.get("/sitemap.xml")
        assert resp.status_code == 200
        assert resp.mimetype == "application/xml"
        body = resp.get_data(as_text=True)
        assert "<urlset" in body
        assert "/events" in body
        assert f"/events/{ev_id}" in body
        assert "<priority>0.9</priority>" in body   # zukünftig → hohe Priorität
        # Kanonische URLs müssen https sein (Reverse-Proxy-Schema erzwungen).
        assert "<loc>https://" in body
        assert "<loc>http://" not in body


def test_sitemap_excludes_test_events(app):
    with app.app_context():
        club = Club(name="T", vereinsnummer="7002")
        db.session.add(club)
        db.session.flush()
        ev = Event(name="Testevent", starts_at=datetime(2099, 6, 1),
                   organiser_club_id=club.id, is_published=False, is_test=True)
        db.session.add(ev)
        db.session.commit()
        ev_id = ev.id
        client = app.test_client()
        body = client.get("/sitemap.xml").get_data(as_text=True)
        assert f"/events/{ev_id}" not in body


def test_event_page_has_meta_and_schema(app):
    with app.app_context():
        ev = _published_event("SEO Turnier", datetime(2099, 6, 1))
        ev_id = ev.id
        client = app.test_client()
        html = client.get(f"/events/{ev_id}").get_data(as_text=True)
        assert 'property="og:type" content="event"' in html
        assert 'application/ld+json' in html
        assert '"@type": "SportsEvent"' in html
        assert "SEO Turnier" in html
        assert 'rel="canonical"' in html

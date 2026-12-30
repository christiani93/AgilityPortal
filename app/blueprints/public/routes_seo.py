"""SEO-Endpunkte: robots.txt + dynamische sitemap.xml.

Nur öffentliche, login-freie Seiten werden exponiert: die Event-Übersicht
(/events) und die publizierten Event-Landingpages (/events/<id>). Admin-,
Club-, API- und Auth-Bereiche sind in robots.txt gesperrt.
"""
from flask import Blueprint, Response, url_for

from app.models import Event

public_seo_bp = Blueprint("public_seo", __name__)


def _ext(endpoint, **values):
    """Externe URL mit erzwungenem https-Schema. Hinter dem Reverse-Proxy leitet
    Flask sonst http ab (kein X-Forwarded-Proto ausgewertet) — für kanonische
    SEO-URLs/Sitemap unerwünscht."""
    return url_for(endpoint, _external=True, _scheme="https", **values)


@public_seo_bp.get("/robots.txt")
def robots_txt():
    sitemap_url = _ext("public_seo.sitemap_xml")
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin/\n"
        "Disallow: /club/\n"
        "Disallow: /api/\n"
        "Disallow: /auth/\n"
        "Disallow: /pay/\n"
        f"Sitemap: {sitemap_url}\n"
    )
    return Response(body, mimetype="text/plain")


@public_seo_bp.get("/sitemap.xml")
def sitemap_xml():
    """Liste der öffentlich indexierbaren URLs: Event-Übersicht + publizierte
    Event-Seiten (zukünftige mit höherer Priorität)."""
    from datetime import datetime

    urls = [{
        "loc": _ext("public_events.public_events_index"),
        "changefreq": "daily",
        "priority": "1.0",
    }]

    today = datetime.utcnow().date()
    events = (
        Event.query.filter_by(is_published=True, is_test=False)
        .order_by(Event.starts_at)
        .all()
    )
    for ev in events:
        is_upcoming = bool(ev.starts_at and ev.starts_at.date() >= today)
        urls.append({
            "loc": _ext("public_events.public_overview", event_id=ev.id),
            "changefreq": "weekly" if is_upcoming else "monthly",
            "priority": "0.9" if is_upcoming else "0.5",
        })

    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u in urls:
        lines.append("  <url>")
        lines.append(f"    <loc>{u['loc']}</loc>")
        lines.append(f"    <changefreq>{u['changefreq']}</changefreq>")
        lines.append(f"    <priority>{u['priority']}</priority>")
        lines.append("  </url>")
    lines.append("</urlset>")
    return Response("\n".join(lines), mimetype="application/xml")

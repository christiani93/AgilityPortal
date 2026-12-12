"""Tests für das Anlegen von Läufen aus TKAMO-Importdaten.

Parser (parse_tkamo_categories / parse_tkamo_run_types / tkamo_runs_plan) und die
Route club.event_runs_from_tkamo, die das Kreuzprodukt dedupliziert anlegt.
"""
from app.extensions import db
from app import models as M
from app.services.tkamo_importer import (
    parse_tkamo_categories, parse_tkamo_run_types, tkamo_runs_plan,
)


# ── Parser ─────────────────────────────────────────────────────────────────

def test_parse_categories_compact_real_tkamo_string():
    """Echtes TKAMO-Format: 'S1, S2, S3, M1, …, L3'."""
    s = "S1, S2, S3, M1, M2, M3, I1, I2, I3, L1, L2, L3"
    pairs = parse_tkamo_categories(s)
    assert len(pairs) == 12
    assert ("S", 1) in pairs and ("L", 3) in pairs
    # Reihenfolge erhalten
    assert pairs[0] == ("S", 1)
    assert pairs[-1] == ("L", 3)


def test_parse_categories_long_form_and_dedup():
    pairs = parse_tkamo_categories("Large 1, Large 1, Medium 3")
    assert pairs == [("L", 1), ("M", 3)]


def test_parse_categories_subset_only_what_is_listed():
    assert parse_tkamo_categories("S1, S2, M2") == [("S", 1), ("S", 2), ("M", 2)]


def test_parse_categories_empty_or_junk():
    assert parse_tkamo_categories("") == []
    assert parse_tkamo_categories(None) == []
    assert parse_tkamo_categories("keine Angaben") == []


def test_parse_run_types_detects_both():
    types = parse_tkamo_run_types("Jumping, Agility, Sonstiges Spiel / Autre jeux")
    assert set(types) == {"agility", "jumping"}


def test_parse_run_types_single_discipline():
    assert parse_tkamo_run_types("Nur Agility") == ["agility"]
    assert parse_tkamo_run_types("Jumping") == ["jumping"]


def test_parse_run_types_defaults_to_both_when_unknown():
    assert parse_tkamo_run_types("") == ["agility", "jumping"]
    # "Sonstiges Spiel" ist weder Agility/Jumping noch Open → Standard
    assert parse_tkamo_run_types("Sonstiges Spiel") == ["agility", "jumping"]


def test_parse_run_types_open_is_a_normal_type():
    # Open ist ein normaler kategoriegebundener Lauftyp (wie Agi/Jump)
    assert parse_tkamo_run_types("Jumping, Agility, Open") == ["agility", "jumping", "open"]
    assert parse_tkamo_run_types("Open") == ["open"]


def test_runs_plan_cross_product():
    plan = tkamo_runs_plan("S1, M2", "Agility, Jumping")
    assert ("agility", "S", 1) in plan
    assert ("jumping", "M", 2) in plan
    assert len(plan) == 4
    # Agility vor Jumping
    assert plan[0][0] == "agility"


def test_runs_plan_empty_without_categories():
    assert tkamo_runs_plan("", "Agility, Jumping") == []
    assert tkamo_runs_plan("", "Open") == []


def test_runs_plan_open_is_per_category_class():
    """'Open' in den Wettbewerben → Open-Läufe PRO Kategorie/Klasse (wie Agi/Jump),
    kein gemischter Einzel-Lauf."""
    plan = tkamo_runs_plan("S1, M2", "Jumping, Agility, Open")
    open_runs = [p for p in plan if p[0] == "open"]
    assert set(open_runs) == {("open", "S", 1), ("open", "M", 2)}
    # 2 Kat/Klasse × 3 Disziplinen = 6
    assert len(plan) == 6


# ── Route ────────────────────────────────────────────────────────────────────

def _seed_event(categories="S1, S2, S3, M1, M2, M3, I1, I2, I3, L1, L2, L3",
                disciplines="Jumping, Agility, Sonstiges Spiel / Autre jeux"):
    club = M.Club(vereinsnummer="V1", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    db.session.add_all([club, admin])
    db.session.flush()
    event = M.Event(name="TKAMO-Run-Test", organiser_club_id=club.id, status="open",
                    tkamo_categories=categories, tkamo_disciplines=disciplines)
    db.session.add(event)
    db.session.commit()
    return event.id, admin.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_route_creates_full_agility_and_jumping_grid(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/events/{event_id}/runs/from-tkamo",
                            follow_redirects=True)
        assert resp.status_code == 200
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        # 12 Kategorie/Klasse × 2 Disziplinen = 24 Läufe
        assert len(runs) == 24
        assert {r.run_type for r in runs} == {"agility", "jumping"}
        assert {r.category for r in runs} == {"S", "M", "I", "L"}
        assert all(not r.is_final for r in runs)


def test_route_creates_open_runs_per_category_when_open_discipline(app):
    """Wettbewerbe 'Jumping, Agility, Open' (wie AIS 11731) → Open-Läufe PRO
    Kategorie/Klasse, genau wie Agility/Jumping."""
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event(categories="L1, L2, L3",
                                         disciplines="Jumping, Agility, Open")
        client = app.test_client()
        _login(client, admin_id)

        client.post(f"/club/events/{event_id}/runs/from-tkamo", follow_redirects=True)
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        # 3 Kat/Klasse × 3 Disziplinen (Agi/Jump/Open) = 9
        assert len(runs) == 9
        open_runs = [r for r in runs if r.run_type == "open"]
        assert len(open_runs) == 3
        assert {r.class_level for r in open_runs} == {1, 2, 3}
        assert all(r.category == "L" for r in open_runs)


def test_route_respects_discipline_subset(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event(categories="L1, L2, L3",
                                         disciplines="Nur Agility")
        client = app.test_client()
        _login(client, admin_id)

        client.post(f"/club/events/{event_id}/runs/from-tkamo", follow_redirects=True)
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 3
        assert {r.run_type for r in runs} == {"agility"}


def test_route_deduplicates_existing_runs(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event(categories="S1, S2", disciplines="Agility")
        db.session.add(M.EventRun(event_id=event_id, run_type="agility",
                                  category="S", class_level=1))
        db.session.commit()
        client = app.test_client()
        _login(client, admin_id)

        client.post(f"/club/events/{event_id}/runs/from-tkamo", follow_redirects=True)
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        # S1 war schon da → nur S2 kommt dazu
        assert len(runs) == 2
        assert {(r.category, r.class_level) for r in runs} == {("S", 1), ("S", 2)}


def test_route_warns_when_no_tkamo_categories(app):
    with app.app_context():
        app.config["WTF_CSRF_ENABLED"] = False
        event_id, admin_id = _seed_event(categories=None, disciplines=None)
        client = app.test_client()
        _login(client, admin_id)

        client.post(f"/club/events/{event_id}/runs/from-tkamo", follow_redirects=True)
        runs = db.session.execute(
            db.select(M.EventRun).filter_by(event_id=event_id)
        ).scalars().all()
        assert len(runs) == 0

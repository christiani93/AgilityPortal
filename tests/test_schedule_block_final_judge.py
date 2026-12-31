"""Finale-Blöcke (block_type=='final') haben keinen EventRun-Link (fassen
mehrere Kategorien/Klassen zusammen), brauchen im Zeitplan aber trotzdem
einen Richter. ScheduleBlock.judge_id erlaubt das direkt am Block, getrennt
vom EventRun-basierten Richter der normalen Lauf-Blöcke."""
from app.extensions import db
from app import models as M


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _seed_event_with_judges():
    club = M.Club(vereinsnummer="V1", name="Club")
    admin = M.User(email="admin@test.ch", role="superadmin")
    judge_a = M.Judge(first_name="Ismael", last_name="Elpida")
    judge_b = M.Judge(first_name="Salas", last_name="Alejandro")
    db.session.add_all([club, admin, judge_a, judge_b])
    db.session.flush()

    event = M.Event(name="Zeitplan-Test", organiser_club_id=club.id)
    db.session.add(event)
    db.session.flush()
    db.session.commit()
    return event.id, admin.id, judge_a.id, judge_b.id


def test_judge_property_prefers_event_run_for_run_blocks(app):
    """Bei verknüpften 'run'-Blöcken bleibt der EventRun kanonisch, auch wenn
    (fälschlich) ein direct_judge_id gesetzt wäre."""
    with app.app_context():
        run = M.EventRun(run_type="agility", category="L", class_level=3)
        run.judge = M.Judge(first_name="Via", last_name="EventRun")
        block = M.ScheduleBlock(block_type="run")
        block.event_run = run
        block.judge_id = 999  # sollte ignoriert werden
        assert block.judge is run.judge


def test_judge_property_falls_back_to_direct_judge_without_event_run(app):
    with app.app_context():
        direct = M.Judge(first_name="Direkt", last_name="Final")
        block = M.ScheduleBlock(block_type="final")
        block.direct_judge = direct
        assert block.judge is direct


def test_add_final_block_with_judge(app):
    with app.app_context():
        event_id, admin_id, judge_a_id, judge_b_id = _seed_event_with_judges()
        db.session.add(M.EventJudge(event_id=event_id, judge_id=judge_a_id))
        db.session.commit()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/events/{event_id}/schedule/add", data={
            "block_type": "final",
            "ring": "Ring 1",
            "title": "Jumping Finale I/L BCCS",
            "judge_id": str(judge_a_id),
        })
        assert resp.status_code == 302
        block = db.session.execute(
            db.select(M.ScheduleBlock).filter_by(event_id=event_id, block_type="final")
        ).scalar_one()
        assert block.judge_id == judge_a_id
        assert block.judge.full_name == "Ismael Elpida"
        assert block.event_run_id is None


def test_set_judge_on_mixed_run_block_without_category_class(app):
    """Gemischte 'run'-Blöcke ohne Kategorie/Klasse (z.B. 'Open Best of Day',
    alle Kategorien/Klassen zusammen in einem Lauf) können keinem EventRun
    entsprechen (category/class_level sind dort NOT NULL). Richter-Zuweisung
    darf hier NICHT crashen (IntegrityError beim Versuch, einen ungültigen
    EventRun anzulegen), sondern muss wie bei 'final'-Blöcken direkt am Block
    landen (Regression für Bug vom 01.12.2026)."""
    with app.app_context():
        event_id, admin_id, judge_a_id, judge_b_id = _seed_event_with_judges()
        block = M.ScheduleBlock(
            event_id=event_id, ring="Ring 1", block_type="run",
            discipline="open", category_code=None, class_level=None,
            title="Open Best of Day", sort_index=10,
        )
        db.session.add(block)
        db.session.commit()
        block_id = block.id

        client = app.test_client()
        _login(client, admin_id)
        resp = client.post(
            f"/club/events/{event_id}/schedule/blocks/{block_id}/judge",
            data={"judge_id": str(judge_a_id)},
        )
        assert resp.status_code == 302

        block = db.session.get(M.ScheduleBlock, block_id)
        assert block.event_run_id is None  # kein EventRun angelegt
        assert block.judge_id == judge_a_id
        assert block.judge.full_name == "Ismael Elpida"


def test_add_mixed_open_block_with_judge_keeps_judge(app):
    """Beim ANLEGEN eines gemischten Open-Blocks (keine Kategorie/Klasse) mit
    gewähltem Richter muss der Richter erhalten bleiben: da kein EventRun
    entsteht, gehört er direkt an den Block (ScheduleBlock.judge_id). Regression
    für Bug 31.12.2026: schedule_block_add setzte den Richter nur am Lauf und
    verwarf ihn, wenn kein Lauf gefunden wurde."""
    with app.app_context():
        event_id, admin_id, judge_a_id, judge_b_id = _seed_event_with_judges()
        db.session.add(M.EventJudge(event_id=event_id, judge_id=judge_a_id))
        db.session.commit()
        client = app.test_client()
        _login(client, admin_id)

        resp = client.post(f"/club/events/{event_id}/schedule/add", data={
            "block_type": "run",
            "ring": "Ring 1",
            "run_type": "open",
            "category": "",       # gemischt über Kategorien
            "class_level": "",    # gemischt über Klassen
            "title": "Open Best of Day",
            "judge_id": str(judge_a_id),
        })
        assert resp.status_code == 302
        block = db.session.execute(
            db.select(M.ScheduleBlock).filter_by(
                event_id=event_id, block_type="run", discipline="open")
        ).scalar_one()
        assert block.event_run_id is None      # kein EventRun für gemischt
        assert block.judge_id == judge_a_id    # Richter am Block erhalten
        assert block.judge.full_name == "Ismael Elpida"


def test_set_judge_on_existing_final_block(app):
    with app.app_context():
        event_id, admin_id, judge_a_id, judge_b_id = _seed_event_with_judges()
        block = M.ScheduleBlock(event_id=event_id, ring="Ring 1", block_type="final",
                                title="Finale", sort_index=10)
        db.session.add(block)
        db.session.commit()
        block_id = block.id

        client = app.test_client()
        _login(client, admin_id)
        resp = client.post(
            f"/club/events/{event_id}/schedule/blocks/{block_id}/judge",
            data={"judge_id": str(judge_b_id)},
        )
        assert resp.status_code == 302
        block = db.session.get(M.ScheduleBlock, block_id)
        assert block.judge_id == judge_b_id

        # Wieder auf "kein Richter" zurücksetzen
        client.post(
            f"/club/events/{event_id}/schedule/blocks/{block_id}/judge",
            data={"judge_id": "0"},
        )
        block = db.session.get(M.ScheduleBlock, block_id)
        assert block.judge_id is None

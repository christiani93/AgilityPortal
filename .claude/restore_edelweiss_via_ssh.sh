#!/bin/bash
# Restore Edelweiss Finals via SSH to HostPoint prod server
# Executed on: xahizivi (HostPoint)

cd ~/apps/agilityportal
source venv/bin/activate

# Run the restore script in Flask app context
python3 << 'PYTHON_EOF'
import sys, os
sys.path.insert(0, '.')
os.environ['FLASK_ENV'] = 'production'

from app import create_app, db
from app.models import EventTemplate, EventTemplateRun

app = create_app()

with app.app_context():
    template = EventTemplate.query.filter_by(id=3).first()
    if not template:
        print("ERROR: Template ID 3 not found!")
        sys.exit(1)

    print(f"Found template: {template.name}")

    # Check if finals already exist
    existing = EventTemplateRun.query.filter(
        EventTemplateRun.template_id == 3,
        EventTemplateRun.run_type == "agility",
        EventTemplateRun.is_final == True
    ).all()

    if existing:
        print(f"WARNING: {len(existing)} Final run(s) already exist. Skipping.")
        sys.exit(0)

    # Get max sort index
    max_sort = db.session.query(db.func.max(EventTemplateRun.sort_index)).filter(
        EventTemplateRun.template_id == 3
    ).scalar() or 0
    sort_idx = max_sort + 1

    # Create 4 Finals
    for i, cat in enumerate(["S", "M", "I", "L"]):
        run = EventTemplateRun(
            template_id=3,
            run_type="agility",
            category=cat,
            class_level=0,  # All classes
            is_final=True,
            sort_index=sort_idx + i
        )
        db.session.add(run)
        print(f"  Added: Agility Final {cat}")

    db.session.commit()
    print("SUCCESS: 4 Finals restored to Template ID 3")
PYTHON_EOF

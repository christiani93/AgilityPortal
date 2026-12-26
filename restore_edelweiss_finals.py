#!/usr/bin/env python3
"""
Restore the 4 Agility Final runs to EventTemplate ID 3 (Edelweiss Classic).
Deleted on 2026-10-09 when switching to Team-Challenge, now back to classic format.

Runs to restore:
- Template ID 3 (Edelweiss Challenge)
- run_type: "agility"
- categories: "S", "M", "I", "L"
- is_final: True
- class_level: 0 (Wildcard "all classes")
"""

import sys
import os
import io

# UTF-8 output on Windows
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Add app to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app, db
from app.models import EventTemplate, EventTemplateRun

def restore_edelweiss_finals():
    """Restore the 4 Final runs to Edelweiss template."""
    app = create_app()

    with app.app_context():
        # Get the template
        template = EventTemplate.query.filter_by(id=3).first()
        if not template:
            print("❌ Template ID 3 (Edelweiss) not found!")
            return False

        print(f"📋 Found template: {template.name}")

        # Check if finals already exist
        existing_finals = EventTemplateRun.query.filter(
            EventTemplateRun.template_id == 3,
            EventTemplateRun.run_type == "agility",
            EventTemplateRun.is_final == True
        ).all()

        if existing_finals:
            print(f"⚠️  {len(existing_finals)} Final run(s) already exist. Skipping restore.")
            return True

        # Get max sort_index for new runs
        max_sort = db.session.query(db.func.max(EventTemplateRun.sort_index)).filter(
            EventTemplateRun.template_id == 3
        ).scalar() or 0
        sort_index = max_sort + 1

        # Create the 4 Final runs
        categories = ["S", "M", "I", "L"]
        for i, category in enumerate(categories):
            run = EventTemplateRun(
                template_id=3,
                run_type="agility",
                category=category,
                class_level=0,  # Wildcard: all classes (1+2+3)
                is_final=True,
                sort_index=sort_index + i
            )
            db.session.add(run)
            print(f"  ✓ Created: Agility Final {category} (sort_index={sort_index + i})")

        try:
            db.session.commit()
            print("\n✅ Successfully restored 4 Final runs to Template ID 3 (Edelweiss Classic)")
            return True
        except Exception as e:
            db.session.rollback()
            print(f"\n❌ Error: {e}")
            return False

if __name__ == "__main__":
    success = restore_edelweiss_finals()
    sys.exit(0 if success else 1)

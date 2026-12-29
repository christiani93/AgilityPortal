"""ConfirmationPolicy.AFTER_DEADLINE + RegistrationStatus.WAITLIST

Revision ID: waitlist01
Revises: runsuffix01
Create Date: 2026-12-29

Erweitert drei inline-ENUM-Spalten (MariaDB/MySQL) um je einen Wert:
- organisers.default_confirmation_policy : + AFTER_DEADLINE
- events.confirmation_policy             : + AFTER_DEADLINE
- registrations.status                   : + WAITLIST

Nur MySQL/MariaDB: dort sind ENUMs inline-Spaltentypen und müssen per MODIFY neu
gesetzt werden. Auf anderen Dialekten (z.B. SQLite in Tests, die aber via
create_all laufen) ist das ein No-op.
"""
from alembic import op


revision = 'waitlist01'
down_revision = 'runsuffix01'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'mysql':
        return
    op.execute(
        "ALTER TABLE organisers MODIFY COLUMN default_confirmation_policy "
        "ENUM('AUTO','ON_PAYMENT','AFTER_DEADLINE') NOT NULL DEFAULT 'AUTO'")
    op.execute(
        "ALTER TABLE events MODIFY COLUMN confirmation_policy "
        "ENUM('AUTO','ON_PAYMENT','AFTER_DEADLINE') NULL")
    op.execute(
        "ALTER TABLE registrations MODIFY COLUMN status "
        "ENUM('PENDING','SUBMITTED','CONFIRMED','CANCELLED','WAITLIST') NOT NULL")


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'mysql':
        return
    # Rückbau nur möglich, wenn die neuen Werte nirgends mehr verwendet werden.
    op.execute(
        "ALTER TABLE registrations MODIFY COLUMN status "
        "ENUM('PENDING','SUBMITTED','CONFIRMED','CANCELLED') NOT NULL")
    op.execute(
        "ALTER TABLE events MODIFY COLUMN confirmation_policy "
        "ENUM('AUTO','ON_PAYMENT') NULL")
    op.execute(
        "ALTER TABLE organisers MODIFY COLUMN default_confirmation_policy "
        "ENUM('AUTO','ON_PAYMENT') NOT NULL DEFAULT 'AUTO'")

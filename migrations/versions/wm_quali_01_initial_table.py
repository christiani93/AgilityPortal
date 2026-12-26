"""Add WmQualiRanking table for TKAMO result import and validation

Revision ID: wm_quali_01
Revises: org003
Create Date: 2026-12-26 12:30:00.000000

WM-Qualifikation: Import + Kontrolle der TKAMO-Ergebnisse (Punkte-Vergleich).
Neue Tabelle für Speicherung importierter Rankings mit Validierungs-Flags.

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'wm_quali_01'
down_revision = 'org003'
branch_labels = None
depends_on = None


def upgrade():
    # Create enums (MySQL-spezifisch)
    op.execute("""
    CREATE TYPE wm_quali_status AS ENUM('QUALIFIED', 'RESERVE', 'WITHDRAWN', 'REVOKED')
    """)
    op.execute("""
    CREATE TYPE wm_quali_validation_status AS ENUM('OK', 'FLAGGED', 'APPROVED', 'MANUALLY_MODIFIED')
    """)

    # Create table
    op.create_table(
        'wm_quali_rankings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('season', sa.Integer(), nullable=False),
        sa.Column('team_license', sa.String(length=50), nullable=False),
        sa.Column('dog_name', sa.String(length=120), nullable=True),
        sa.Column('handler_name', sa.String(length=120), nullable=True),
        sa.Column('category', sa.String(length=1), nullable=False),
        sa.Column('total_points', sa.Float(), nullable=True),
        sa.Column('aggregate_rank', sa.Integer(), nullable=True),
        sa.Column('is_reserve', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('qualification_status', sa.Enum('QUALIFIED', 'RESERVE', 'WITHDRAWN', 'REVOKED',
                                                   name='wm_quali_status'), nullable=False, server_default='QUALIFIED'),
        sa.Column('validation_status', sa.Enum('OK', 'FLAGGED', 'APPROVED', 'MANUALLY_MODIFIED',
                                               name='wm_quali_validation_status'), nullable=False, server_default='OK'),
        sa.Column('validation_issues', sa.Text(), nullable=True),
        sa.Column('validation_notes', sa.Text(), nullable=True),
        sa.Column('imported_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('imported_by_id', sa.Integer(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['imported_by_id'], ['users.id'], name='fk_wm_quali_imported_by'),
        sa.ForeignKeyConstraint(['approved_by_id'], ['users.id'], name='fk_wm_quali_approved_by'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('season', 'team_license', 'category', name='uq_wm_quali_team_per_season'),
    )

    # Create indexes
    op.create_index(op.f('ix_wm_quali_rankings_season'), 'wm_quali_rankings', ['season'], unique=False)
    op.create_index(op.f('ix_wm_quali_rankings_category'), 'wm_quali_rankings', ['category'], unique=False)
    op.create_index(op.f('ix_wm_quali_rankings_qualification_status'), 'wm_quali_rankings', ['qualification_status'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_wm_quali_rankings_qualification_status'), table_name='wm_quali_rankings')
    op.drop_index(op.f('ix_wm_quali_rankings_category'), table_name='wm_quali_rankings')
    op.drop_index(op.f('ix_wm_quali_rankings_season'), table_name='wm_quali_rankings')
    op.drop_table('wm_quali_rankings')
    op.execute("DROP TYPE IF EXISTS wm_quali_validation_status")
    op.execute("DROP TYPE IF EXISTS wm_quali_status")

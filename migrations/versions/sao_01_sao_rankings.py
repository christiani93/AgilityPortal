"""Add SaoRanking table (Swiss Agility Open — Ü55/Ü65 TKAMO result import + validation)

Revision ID: sao_01
Revises: merge01
Create Date: 2026-12-27

Swiss Agility Open (FCI-Senioren, ex SOAWC). Analog zur WM-Quali eine reine
Kontroll-/Validierungs-Ebene über importierten TKAMO-Ergebnissen, zusätzlich mit
Alters-Kategorie (Ü55/Ü65). ENUMs werden inline via sa.Enum() erzeugt
(MariaDB/MySQL-kompatibel — KEIN PostgreSQL 'CREATE TYPE').
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'sao_01'
down_revision = 'merge01'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'sao_rankings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('season', sa.Integer(), nullable=False),
        sa.Column('team_license', sa.String(length=50), nullable=False),
        sa.Column('dog_name', sa.String(length=120), nullable=True),
        sa.Column('handler_name', sa.String(length=120), nullable=True),
        sa.Column('category', sa.String(length=1), nullable=False),
        sa.Column('age_bracket', sa.String(length=8), nullable=False),
        sa.Column('total_points', sa.Float(), nullable=True),
        sa.Column('aggregate_rank', sa.Integer(), nullable=True),
        sa.Column('is_reserve', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('qualification_status',
                  sa.Enum('QUALIFIED', 'RESERVE', 'WITHDRAWN', 'REVOKED', name='sao_status'),
                  nullable=False, server_default='QUALIFIED'),
        sa.Column('validation_status',
                  sa.Enum('OK', 'FLAGGED', 'APPROVED', 'MANUALLY_MODIFIED', name='sao_validation_status'),
                  nullable=False, server_default='OK'),
        sa.Column('validation_issues', sa.Text(), nullable=True),
        sa.Column('validation_notes', sa.Text(), nullable=True),
        sa.Column('imported_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('imported_by_id', sa.Integer(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['imported_by_id'], ['users.id'], name='fk_sao_imported_by'),
        sa.ForeignKeyConstraint(['approved_by_id'], ['users.id'], name='fk_sao_approved_by'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('season', 'team_license', 'category', 'age_bracket',
                            name='uq_sao_team_per_season'),
    )
    op.create_index(op.f('ix_sao_rankings_season'), 'sao_rankings', ['season'], unique=False)
    op.create_index(op.f('ix_sao_rankings_age_bracket'), 'sao_rankings', ['age_bracket'], unique=False)
    op.create_index(op.f('ix_sao_rankings_category'), 'sao_rankings', ['category'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_sao_rankings_category'), table_name='sao_rankings')
    op.drop_index(op.f('ix_sao_rankings_age_bracket'), table_name='sao_rankings')
    op.drop_index(op.f('ix_sao_rankings_season'), table_name='sao_rankings')
    op.drop_table('sao_rankings')

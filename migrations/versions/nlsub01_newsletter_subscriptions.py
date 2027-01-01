"""Themenbezogene Newsletter-Abos (NewsletterSubscription)

Ersetzt den einzelnen globalen newsletter_consent-Schalter durch feingranulare
Abos pro Veranstalter/Ort (topic_type/topic_ref). Die personenweiten DOI-Spalten
auf people bleiben unverändert (newsletter_consent wird vom Service gepflegt =
"hat mindestens ein Abo").

Idempotent: legt die Tabelle nur an, wenn sie (auf der geteilten DB) noch fehlt.

Revision ID: nlsub01
Revises: surcharge01
Create Date: 2027-01-01 21:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'nlsub01'
down_revision = 'surcharge01'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if 'newsletter_subscriptions' in insp.get_table_names():
        return
    op.create_table(
        'newsletter_subscriptions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('person_id', sa.Integer(), nullable=False),
        sa.Column('topic_type', sa.String(length=20), nullable=False),
        sa.Column('topic_ref', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['person_id'], ['people.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('person_id', 'topic_type', 'topic_ref',
                            name='uq_newsletter_sub_person_topic'),
    )
    op.create_index('ix_newsletter_subscriptions_person_id',
                    'newsletter_subscriptions', ['person_id'])


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if 'newsletter_subscriptions' not in insp.get_table_names():
        return
    op.drop_index('ix_newsletter_subscriptions_person_id',
                  table_name='newsletter_subscriptions')
    op.drop_table('newsletter_subscriptions')

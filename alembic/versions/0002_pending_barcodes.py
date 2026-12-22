"""Create pending barcodes."""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_table(
        "pending_barcodes",
        sa.Column("barcode", sa.String(64), primary_key=True),
        sa.Column("last_scanned_at", sa.DateTime(), nullable=False),
        sa.Column("ignored", sa.Boolean(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("pending_barcodes")

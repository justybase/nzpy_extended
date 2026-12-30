"""initial example users table"""

from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE SEQUENCE "EXAMPLE_USERS_SEQ" START WITH 1 INCREMENT BY 1')
    op.create_table(
        "EXAMPLE_USERS",
        sa.Column("id", sa.BigInteger(), sa.Sequence("EXAMPLE_USERS_SEQ"), primary_key=True),
        sa.Column("name", sa.String(length=50), nullable=False),
        netezza_distribute_on=["id"],
    )


def downgrade() -> None:
    op.drop_table("EXAMPLE_USERS")
    op.execute('DROP SEQUENCE "EXAMPLE_USERS_SEQ"')

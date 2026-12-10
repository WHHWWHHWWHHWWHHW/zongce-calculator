"""审核人认定的重复项目标识与学生附减分逐笔台账。"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("declarations", sa.Column("event_key", sa.String(100)))
    op.add_column("declarations", sa.Column("work_key", sa.String(100)))
    op.create_table(
        "deduction_registers",
        sa.Column("year_id", sa.Integer(), sa.ForeignKey("academic_years.id"), primary_key=True),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("entries", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    conn = op.get_bind()
    if conn.scalar(sa.text("SELECT COUNT(*) FROM deduction_registers")) or conn.scalar(
        sa.text(
            "SELECT COUNT(*) FROM declarations WHERE event_key IS NOT NULL OR work_key IS NOT NULL"
        )
    ):
        raise RuntimeError("回退会丢失已核定的事项标识或附减分台账")
    op.drop_table("deduction_registers")
    op.drop_column("declarations", "work_key")
    op.drop_column("declarations", "event_key")

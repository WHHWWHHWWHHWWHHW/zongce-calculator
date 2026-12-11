"""保存尚待核对的成绩来源，原始数值与核定历史独立保留。"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "score_input_issues",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("year_id", sa.Integer(), sa.ForeignKey("academic_years.id"), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.Column("identity_key", sa.String(64), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("class_name", sa.String(64)),
        sa.Column("field", sa.String(32)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("message", sa.String(512), nullable=False),
        sa.Column("batch_id", sa.Integer(), sa.ForeignKey("import_batches.id"), nullable=False),
        sa.Column("source_row", sa.Integer(), nullable=False),
        sa.UniqueConstraint("year_id", "identity_key"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_score_input_issues_year_id", "score_input_issues", ["year_id"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM score_input_issues WHERE NOT resolved")):
        raise RuntimeError("请先处理未核实的成绩记录，再回退数据库版本")
    op.drop_table("score_input_issues")

"""保存已关闭学年的学生名册，采用学校下发的第二课堂汇总。"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

# 同一判定用于升级回填以及回退前检查历史名册能否重建。
_RECONSTRUCTED = """
    EXISTS (SELECT 1 FROM score_results s
            WHERE s.year_id = year_classes.year_id AND s.student_id = year_classes.user_id)
    OR user_id IN (SELECT u.id FROM users u JOIN user_roles r ON r.user_id = u.id
                   WHERE u.is_active = 1 AND r.role = 'student')
"""
_CLOSED = "year_id IN (SELECT id FROM academic_years WHERE status = 'closed')"


def upgrade() -> None:
    op.add_column(
        "year_classes",
        sa.Column("archived_student", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    db = op.get_bind()
    # 旧库没有关账时的账号状态。保留已有成绩，也保留升级前仍须核对的在籍学生。
    db.execute(
        sa.text(
            f"UPDATE year_classes SET archived_student = 1 WHERE {_CLOSED} AND ({_RECONSTRUCTED})"
        )
    )
    # 0006 的第 0 行标记对应已保存的积分；实际导入被拒的行未保存原值，须重导。
    db.execute(
        sa.text("""
        UPDATE score_input_issues SET resolved = 1
        WHERE field = 'second_classroom' AND kind = 'period' AND resolved = 0 AND source_row = 0
    """)
    )
    db.execute(
        sa.text("""
        UPDATE score_input_issues SET kind = 'missing', message = '此前导入未保存本次积分，请重导学校下发的第二课堂文件'
        WHERE field = 'second_classroom' AND kind = 'period' AND resolved = 0 AND source_row > 0
    """)
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(f"""
        SELECT COUNT(*) FROM year_classes WHERE {_CLOSED}
        AND archived_student <> CASE WHEN ({_RECONSTRUCTED}) THEN 1 ELSE 0 END
    """)
    ):
        raise RuntimeError("回退会丢失关账时的学生名册")
    op.drop_column("year_classes", "archived_student")

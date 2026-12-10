"""按学年保存通选课学分加权平均分。"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_PREVIOUS = (
    "gpa",
    "quality_direct",
    "political",
    "morality",
    "discipline",
    "integrity",
    "second_classroom",
    "public_service",
    "fitness_test",
    "dorm_check",
    "moral_deduction",
)


def _allowed(fields: tuple[str, ...]) -> None:
    name = op.f("ck_college_records_scorefield")
    values = ", ".join(f"'{field}'" for field in fields)
    with op.batch_alter_table("college_records") as batch:
        batch.drop_constraint(name, type_="check")
        batch.create_check_constraint(name, f"field IN ({values})")


def upgrade() -> None:
    _allowed((*_PREVIOUS, "elective_average"))


def downgrade() -> None:
    for table in ("college_records", "score_input_issues"):
        if op.get_bind().scalar(
            sa.text(f"SELECT COUNT(*) FROM {table} WHERE field = 'elective_average'")
        ):
            raise RuntimeError("存在通选课成绩或复核记录，无法回退到不支持该字段的版本")
    _allowed(_PREVIOUS)

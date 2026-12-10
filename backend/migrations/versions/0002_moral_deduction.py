"""允许按学年保存经核定的思想品德附减分合计。"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_FIELDS = (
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
)


def _replace_check(fields: tuple[str, ...]) -> None:
    name = op.f("ck_college_records_scorefield")
    allowed = ", ".join(f"'{field}'" for field in fields)
    with op.batch_alter_table("college_records") as batch:
        batch.drop_constraint(name, type_="check")
        batch.create_check_constraint(name, f"field IN ({allowed})")


def upgrade() -> None:
    _replace_check((*_FIELDS, "moral_deduction"))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT COUNT(*) FROM college_records WHERE field = 'moral_deduction'")
    ):
        raise RuntimeError("库中已有思想品德附减分记录，无法回退到不支持该字段的版本")
    _replace_check(_FIELDS)

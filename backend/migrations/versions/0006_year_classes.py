"""按学年保存综测归属班级，优先采用已有公示中的历史班级。"""

import json
from collections import defaultdict

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    roster = op.create_table(
        "year_classes",
        sa.Column("year_id", sa.Integer(), sa.ForeignKey("academic_years.id"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("class_name", sa.String(64), nullable=True),
    )
    op.create_index("ix_year_classes_class_name", "year_classes", ["class_name"])
    db = op.get_bind()
    db.execute(
        sa.text(
            "INSERT INTO year_classes (year_id, user_id, class_name) "
            "SELECT y.id, u.id, u.class_name FROM academic_years y CROSS JOIN users u"
        )
    )
    accounts = dict(db.execute(sa.text("SELECT username, id FROM users")).all())
    classes: dict[tuple[int, int], set[str]] = defaultdict(set)
    for year_id, cl, snapshot in db.execute(
        sa.text("SELECT year_id, class_name, snapshot FROM publications")
    ):
        for row in json.loads(snapshot) if isinstance(snapshot, str) else snapshot:
            uid = accounts.get(row.get("username"))
            if uid is not None:
                classes[year_id, uid].add(cl)
    for (year_id, uid), known in classes.items():
        db.execute(
            roster.update()
            .where(roster.c.year_id == year_id, roster.c.user_id == uid)
            .values(class_name=next(iter(known)) if len(known) == 1 else None)
        )

    # 旧版本未保存汇总的结束日期。只复核来源可辨认且尚可更正的学年。
    records = (
        db.execute(
            sa.text("""
        SELECT c.year_id, c.student_id, c.batch_id, r.class_name
        FROM college_records c JOIN import_batches b ON b.id = c.batch_id
        JOIN academic_years y ON y.id = c.year_id JOIN rule_versions v ON v.id = y.rule_version_id
        JOIN year_classes r ON r.year_id = c.year_id AND r.user_id = c.student_id
        WHERE c.field = 'second_classroom' AND v.rule_id = 'ujn-2020-023' AND y.status <> 'closed'
          AND (b.filename LIKE '%到梦空间%' OR b.filename LIKE '%学分汇总%')
    """)
        )
        .mappings()
        .all()
    )
    for record in records:
        args = dict(record, key=f"{record['student_id']}.second_classroom")
        db.execute(
            sa.text("""
            INSERT INTO score_input_issues (year_id, identity_key, resolved, student_id, class_name,
                                            field, kind, message, batch_id, source_row)
            SELECT :year_id, :key, 0, :student_id, :class_name, 'second_classroom', 'period',
                   '旧汇总未保存参与结束日期，请重导符合本学年截止条件的原表或凭依据补录', :batch_id, 0
            WHERE NOT EXISTS (SELECT 1 FROM score_input_issues WHERE year_id=:year_id AND identity_key=:key)
        """),
            args,
        )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT COUNT(*) FROM year_classes r JOIN users u ON r.user_id = u.id "
            "WHERE COALESCE(r.class_name, '') <> COALESCE(u.class_name, '')"
        )
    ):
        raise RuntimeError("存在不同于当前账号班级的学年名册，回退将丢失历史班级")
    op.drop_table("year_classes")

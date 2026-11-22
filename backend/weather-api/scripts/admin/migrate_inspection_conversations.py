"""Non-destructive step-two migration. Default is read-only; --apply upgrades Inspection only."""
import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import Boolean, Integer, inspect, text
from sqlalchemy.schema import CreateColumn, CreateIndex, CreateTable

from app.core.database import engine
from app.models.models import User  # Register the existing users FK target.
from app.models.inspection import INSPECTION_TABLES


def check_schema(bind, allow_time_upgrade=False):
    inspector, missing = inspect(bind), []
    if not inspector.has_table(User.__tablename__):
        raise ValueError("users 表不存在，请先初始化现有 Weather 数据库。")
    for table in INSPECTION_TABLES:
        if not inspector.has_table(table.name):
            missing.append(table.name)
            continue
        actual = {item["name"]: item for item in inspector.get_columns(table.name)}
        def matches(column):
            found = actual.get(column.name)
            if (found is None and allow_time_upgrade and table.name == "inspection_conversations"
                    and column.name == "title_source"):
                return True
            if found is None or column.nullable != found["nullable"]:
                return False
            expected_type, actual_type = column.type._type_affinity, found["type"]._type_affinity
            boolean_alias = bind.dialect.name == "mysql" and expected_type is Boolean and actual_type is Integer
            if expected_type != actual_type and not boolean_alias:
                return False
            if bind.dialect.name == "mysql":
                precision = getattr(column.type.dialect_impl(bind.dialect), "fsp", None)
                if precision is not None and precision != getattr(found["type"], "fsp", None):
                    # Early hot-reload builds may already have created DATETIME(0).
                    # Widen precision only, never narrow it or drop a server default.
                    if not (allow_time_upgrade and not getattr(found["type"], "fsp", None)
                            and found.get("default") is None):
                        return False
            length = getattr(column.type, "length", None)
            return length is None or length == getattr(found["type"], "length", None)
        if not all(matches(column) for column in table.columns):
            raise ValueError("已有表结构或时间精度不匹配：" + table.name + "；请检查 --sql，缺少标题来源字段或 DATETIME(0) 可用 --apply 无损升级，其余差异需人工检查。")
        unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints(table.name)}
        unique.update(tuple(item["column_names"]) for item in inspector.get_indexes(table.name) if item.get("unique"))
        expected = {tuple(column.name for column in constraint.columns) for constraint in table.constraints
                    if constraint.__class__.__name__ == "UniqueConstraint"}
        if not expected.issubset(unique):
            raise ValueError("已有表缺少唯一约束：" + table.name)
        actual_pk = tuple(inspector.get_pk_constraint(table.name)["constrained_columns"])
        if actual_pk != tuple(column.name for column in table.primary_key.columns):
            raise ValueError("已有表主键不匹配：" + table.name)
        foreign_keys = {(tuple(item["constrained_columns"]), item["referred_table"], tuple(item["referred_columns"]))
                        for item in inspector.get_foreign_keys(table.name)}
        expected_fks = {(tuple(column.name for column in constraint.columns), constraint.referred_table.name,
                         tuple(element.column.name for element in constraint.elements))
                        for constraint in table.foreign_key_constraints}
        if not expected_fks.issubset(foreign_keys):
            raise ValueError("已有表缺少外键约束：" + table.name)
        indexes = {tuple(item["column_names"]) for item in inspector.get_indexes(table.name)}
        if any(tuple(column.name for column in index.columns) not in indexes for index in table.indexes):
            raise ValueError("已有表缺少查询索引：" + table.name)
        if bind.dialect.name == "mysql" and inspector.get_table_options(table.name).get("mysql_engine", "").lower() != "innodb":
            raise ValueError("事务表必须使用 InnoDB：" + table.name)
        if bind.dialect.name == "mysql":
            for column in table.columns:
                expected_collation = getattr(column.type.dialect_impl(bind.dialect), "collation", None)
                if expected_collation and getattr(actual[column.name]["type"], "collation", None) != expected_collation:
                    raise ValueError("已有表请求/会话标识排序规则不匹配：" + table.name)
    return missing


def migrate(bind):
    check_schema(bind, allow_time_upgrade=True)  # Check all existing tables first.
    for table in INSPECTION_TABLES:
        table.create(bind=bind, checkfirst=True)
    inspector = inspect(bind)
    if "title_source" not in {item["name"] for item in inspector.get_columns("inspection_conversations")}:
        with bind.begin() as connection:
            connection.execute(text("ALTER TABLE inspection_conversations ADD COLUMN "
                                    "title_source VARCHAR(12) NOT NULL DEFAULT 'manual'"))
    if bind.dialect.name == "mysql":
        inspector = inspect(bind)
        for table in INSPECTION_TABLES:
            actual = {item["name"]: item for item in inspector.get_columns(table.name)}
            for column in table.columns:
                precision = getattr(column.type.dialect_impl(bind.dialect), "fsp", None)
                if precision is not None and not getattr(actual[column.name]["type"], "fsp", None):
                    quoted_table = bind.dialect.identifier_preparer.quote(table.name)
                    definition = str(CreateColumn(column).compile(dialect=bind.dialect))
                    with bind.begin() as connection:
                        connection.execute(text("ALTER TABLE " + quoted_table + " MODIFY COLUMN " + definition))
    return check_schema(bind)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true", help="新增 Inspection 表、标题来源字段或升级时间精度；保留现有标题和业务数据")
    group.add_argument("--sql", action="store_true", help="打印本环境方言的建表 SQL，不连接数据库")
    args = parser.parse_args()
    engine.hide_parameters = True
    try:
        if args.sql:
            for table in INSPECTION_TABLES:
                print(str(CreateTable(table).compile(dialect=engine.dialect)) + ";")
                for index in table.indexes:
                    print(str(CreateIndex(index).compile(dialect=engine.dialect)) + ";")
            return 0
        missing = migrate(engine) if args.apply else check_schema(engine)
        if missing:
            print("待创建表：" + ", ".join(missing) + "。检查备份后使用 --apply。")
            return 2
        print("Inspection 会话表及唯一约束检查通过；未删除或修改已有业务数据。")
        return 0
    except ValueError as failure:
        print(str(failure), file=sys.stderr)
        return 1
    except Exception:
        print("迁移失败，请检查数据库、InnoDB 和建表权限；未输出连接凭据。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

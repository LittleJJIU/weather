"""Interactive, local-only provisioning. No password arguments or public API."""
import getpass
import sys
import warnings
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.database import SessionLocal
from app.core.security import get_password_hash
from app.models.models import User


class UserCreationError(ValueError):
    pass


def create_user(db, username, password):
    """Insert one ordinary user; never overwrite or promote an existing account."""
    username = username.strip()
    if not 1 <= len(username) <= 50 or any(c.isspace() or not c.isprintable() for c in username):
        raise UserCreationError("用户名须为 1–50 个字符，不能包含空白或控制字符。")
    # bcrypt silently truncates beyond 72 bytes. Enforce bytes for Chinese too.
    if len(password) < 6 or len(password.encode("utf-8")) > 72 or not password.strip():
        raise UserCreationError("密码须至少 6 个字符，UTF-8 编码不超过 72 字节，不能全为空白。")
    if db.query(User).filter(User.username == username).first() is not None:
        raise UserCreationError("用户名已存在；未修改已有账号。")
    user = User(username=username, hashed_password=get_password_hash(password), role="user")
    try:
        db.add(user)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise UserCreationError("用户创建冲突；请检查用户名是否已存在。") from None
    except SQLAlchemyError:
        db.rollback()
        raise


def main():
    if len(sys.argv) != 1:
        print("用法：python -m scripts.admin.create_user（用户名和密码均通过终端输入）", file=sys.stderr)
        return 2
    if not sys.stdin.isatty():
        print("请在交互式终端运行，禁止通过管道或命令行传递密码。", file=sys.stderr)
        return 2
    try:
        username = input("用户名：")
        with warnings.catch_warnings():
            # Fail closed instead of getpass falling back to echoed input.
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("密码（至少 6 个字符）：")
            confirmation = getpass.getpass("再次输入密码：")
        if password != confirmation:
            raise UserCreationError("两次密码不一致；未创建用户。")
        with SessionLocal() as db:
            # SQLAlchemy errors must not include bound password hashes in logs.
            db.get_bind().hide_parameters = True
            create_user(db, username, password)
        print("普通用户已创建（role=user）。")
        return 0
    except UserCreationError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("已取消；请使用支持隐藏密码输入的终端。", file=sys.stderr)
        return 2
    except Exception:
        # Database connection strings and exception bodies may contain secrets.
        print("创建失败，请检查数据库连接、users 表及服务端配置；未输出凭据。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

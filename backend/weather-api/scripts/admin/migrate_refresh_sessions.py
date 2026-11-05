"""Non-destructive upgrade: PYTHONPATH=. python scripts/admin/migrate_refresh_sessions.py"""
from sqlalchemy import inspect, text
from app.core.database import engine
from app.models.models import RefreshSession, RefreshCredential


def migrate(target):
    for table in (RefreshSession.__table__, RefreshCredential.__table__):
        table.create(target, checkfirst=True)
    columns = {column['name'] for column in inspect(target).get_columns('users')}
    if 'is_active' not in columns:
        with target.begin() as connection:
            connection.execute(text('ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE'))


if __name__ == '__main__':
    migrate(engine)
    print('Refresh session schema ready; existing users and history preserved.')

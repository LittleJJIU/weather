"""Add upload sources without rewriting existing reconstruction records.

Run from weather-api: python -m scripts.admin.migrate_event_simulation_sources
Review the printed statements, then run again with --apply.
"""
import argparse

from sqlalchemy import inspect, text

from app.core.database import engine


def statements(target):
    inspector = inspect(target)
    if not inspector.has_table('event_simulation_jobs'):
        return []  # A fresh database gets the current ORM table at startup.
    columns = {item['name']: item for item in inspector.get_columns('event_simulation_jobs')}
    pending = []
    if not columns['event_id']['nullable']:
        pending.append('ALTER TABLE event_simulation_jobs MODIFY COLUMN event_id INTEGER NULL')
    if 'source_kind' not in columns:
        pending.append("ALTER TABLE event_simulation_jobs ADD COLUMN source_kind VARCHAR(16) NOT NULL DEFAULT 'event'")
    if 'source_name' not in columns:
        pending.append('ALTER TABLE event_simulation_jobs ADD COLUMN source_name VARCHAR(160) NULL')
    if pending and target.dialect.name not in {'mysql', 'mariadb'}:
        raise RuntimeError('Existing-table migration supports MySQL/MariaDB only; create a fresh isolated test schema instead.')
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    options = parser.parse_args()
    pending = statements(engine)
    for statement in pending:
        print(statement + ';')
    if options.apply:
        for statement in pending:
            with engine.begin() as connection:
                connection.execute(text(statement))
        print('Reconstruction source schema ready; existing records and files preserved.')
    elif pending:
        print('Review only. Use --apply to execute these schema changes.')
    else:
        print('No existing-table migration required.')


if __name__ == '__main__':
    main()

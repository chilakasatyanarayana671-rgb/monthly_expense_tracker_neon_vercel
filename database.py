import os
from datetime import date, time
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv()


def template_row(cursor):
    """Keep existing HTML date/time and field names compatible with PostgreSQL."""
    make_row = dict_row(cursor)
    def convert(values):
        row = make_row(values)
        for source, target in [('expense_date', 'date'), ('entry_date', 'date'), ('day_of_week', 'day')]:
            if source in row:
                row[target] = row[source]
        for key in ('date', 'start_time', 'end_time'):
            value = row.get(key)
            if isinstance(value, time):
                row[key] = value.strftime('%H:%M')
            elif isinstance(value, date):
                row[key] = value.isoformat()
        return row
    return convert


def get_connection():
    url = os.getenv('DATABASE_URL')
    if not url:
        raise RuntimeError('Set DATABASE_URL in .env or Vercel environment variables.')
    return psycopg.connect(url, row_factory=template_row, connect_timeout=10)

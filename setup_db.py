from pathlib import Path
from database import get_connection
with get_connection() as conn:
    conn.execute(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8-sig'))
print('Database schema ready.')

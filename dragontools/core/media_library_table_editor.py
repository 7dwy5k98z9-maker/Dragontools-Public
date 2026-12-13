"""Browse SQLite rows and remove a single confirmed record from the local library."""
from contextlib import closing

from .media_library_db import _connect, backup_database, initialize_database
from .media_library_types import _now


def _identifier(name):
    return '"' + name.replace('"', '""') + '"'


def library_tables(db_path):
    with closing(_connect(initialize_database(db_path))) as conn:
        return [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]


def library_rows(db_path, table, query="", *, limit=200, offset=0, item_type=None):
    with closing(_connect(initialize_database(db_path))) as conn:
        schema = list(conn.execute(f"PRAGMA table_info({_identifier(table)})"))
        columns = [row[1] for row in schema]
        keys = [row[1] for row in sorted(schema, key=lambda row: row[5]) if row[5]]
        if not columns:
            return [], [], []
        filters, parameters = [], []
        if item_type is not None and table == "media_items":
            filters.append("item_type = ?")
            parameters.append(item_type)
        if query:
            filters.append("(" + " OR ".join(
                f"instr(dt_casefold({_identifier(col)}), ?) > 0" for col in columns
            ) + ")")
            parameters.extend([query.casefold()] * len(columns))
        where = " WHERE " + " AND ".join(filters) if filters else ""
        order = " ORDER BY " + ", ".join(map(_identifier, keys)) if keys else ""
        cursor = conn.execute(f"SELECT * FROM {_identifier(table)}{where}{order} LIMIT ? OFFSET ?",
                              (*parameters, limit, offset))
        return columns, keys, [tuple(row) for row in cursor]


def delete_library_row(db_path, table, columns, keys, record):
    if not keys or table == "meta":
        raise ValueError("Für diese Tabelle ist grafisches Löschen nicht verfügbar.")
    db = initialize_database(db_path)
    if backup_database(db, "pre_table_delete") is None:
        raise OSError("Sicherung der Mediathek-Datenbank fehlgeschlagen.")
    where = " AND ".join(f"{_identifier(key)} IS ?" for key in keys)
    values = tuple(record[columns.index(key)] for key in keys)
    with closing(_connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        selected = conn.execute(f"SELECT * FROM {_identifier(table)} WHERE {where}", values).fetchone()
        if selected is None or tuple(selected) != record:
            raise ValueError("Der Eintrag wurde inzwischen geändert. Bitte neu laden.")
        deleted = conn.execute(f"DELETE FROM {_identifier(table)} WHERE {where}", values)
        if deleted.rowcount != 1:
            raise ValueError("Der gewählte Eintrag konnte nicht eindeutig gelöscht werden.")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('updated_at', ?)", (_now(),))

"""Bootstrap an empty staging database under the migration owner's credentials."""
from pathlib import Path

from alembic import command
from alembic.config import Config

from .db import Base, engine

revision = "0002_record_types"


def reject(conn, table, events, condition, message):
    conn.exec_driver_sql(f"""
        CREATE FUNCTION guard_{table}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF {condition} THEN
                RAISE EXCEPTION '{message}' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$""")
    conn.exec_driver_sql(f"CREATE TRIGGER guard_{table} BEFORE {events} ON {table} "
                         f"FOR EACH ROW EXECUTE FUNCTION guard_{table}()")


def reseed(conn):
    """Advance allocators after explicit fixture IDs, while the staging app is stopped."""
    floor = 1_000_000_000
    for table in Base.metadata.tables.values():
        if "id" not in table.c:
            continue
        maximum = conn.exec_driver_sql(f"SELECT max(id) FROM {table.name}").scalar()
        if maximum is None:
            continue
        if table.c.id.default is not None:
            floor = max(floor, maximum)
        else:
            sequence = conn.exec_driver_sql(
                f"SELECT pg_get_serial_sequence('{table.name}', 'id')").scalar_one()
            conn.exec_driver_sql(f"SELECT setval('{sequence}', greatest(last_value, %s)) FROM {sequence}",
                                 (maximum,))
    conn.exec_driver_sql("""
        INSERT INTO identity_counter (key, last_id) VALUES ('workbench', %s)
        ON CONFLICT (key) DO UPDATE SET last_id=greatest(identity_counter.last_id, excluded.last_id)
    """, (floor,))


def upgrade(target):
    if target.dialect.name != "postgresql":
        raise ValueError("PostgreSQL staging URL required.")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("pg_schema")))
    with target.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(643859)")
        config.attributes["connection"] = conn
        command.upgrade(config, revision)
        reseed(conn)


if __name__ == "__main__":
    upgrade(engine)

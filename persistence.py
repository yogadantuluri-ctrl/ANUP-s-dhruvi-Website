"""Persistent data for the local library and its hosted Postgres deployment."""
import json
import os
from pathlib import Path

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.engine import make_url


ROOT = Path(__file__).resolve().parent
DATABASE_URL = os.environ.get("FIELDNOTES_DATABASE_URL")
USING_POSTGRES = bool(DATABASE_URL)

if USING_POSTGRES:
    url = make_url(DATABASE_URL).set(drivername="postgresql+psycopg")
    password = os.environ.get("FIELDNOTES_DATABASE_PASSWORD")
    if password:
        url = url.set(password=password)
    if not url.password or url.password == "[YOUR-PASSWORD]":
        raise SystemExit("Set FIELDNOTES_DATABASE_PASSWORD to the Supabase database password.")
    engine = create_engine(
        url, pool_size=2, max_overflow=2, pool_pre_ping=True,
        connect_args={"sslmode": "require", "connect_timeout": 10},
        hide_parameters=True,
    )
    ARTICLE_ORDER = "articles.sequence"
    BOOKMARK_ORDER = "bookmarks.sequence"
else:
    data = Path(os.environ.get("FIELDNOTES_DATA", ROOT / "data"))
    data.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(data / "library.sqlite3")),
                           connect_args={"timeout": 15})
    ARTICLE_ORDER = "articles.rowid"
    BOOKMARK_ORDER = "bookmarks.rowid"


@event.listens_for(engine, "connect", insert=True)
def configure_connection(connection, record):
    if USING_POSTGRES:
        connection.autocommit = True
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET search_path TO fieldnotes, pg_catalog")
        finally:
            connection.autocommit = False
    else:
        connection.execute("PRAGMA foreign_keys=ON")


def query(statement, params=None, *, many=False):
    with engine.connect() as connection:
        rows = connection.execute(text(statement), params or {}).mappings()
        return rows.all() if many else rows.first()


def initialize():
    sequence = "sequence BIGINT GENERATED ALWAYS AS IDENTITY," if USING_POSTGRES else ""
    source_type = "BYTEA" if USING_POSTGRES else "BLOB"
    with engine.begin() as connection:
        if USING_POSTGRES:
            connection.execute(text("CREATE SCHEMA IF NOT EXISTS fieldnotes"))
        for statement in (
            f"""CREATE TABLE IF NOT EXISTS articles (
                {sequence}
                id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL,
                kind TEXT NOT NULL, topic TEXT NOT NULL, description TEXT NOT NULL,
                body TEXT NOT NULL, source_name TEXT, source {source_type},
                status TEXT NOT NULL CHECK (status IN ('draft','published')),
                published TEXT, sample INTEGER NOT NULL DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS readers (
                email TEXT PRIMARY KEY, password TEXT NOT NULL
            )""",
            f"""CREATE TABLE IF NOT EXISTS bookmarks (
                {sequence}
                email TEXT REFERENCES readers(email), article TEXT REFERENCES articles(id) ON DELETE CASCADE,
                PRIMARY KEY (email, article)
            )""",
            """CREATE TABLE IF NOT EXISTS library_settings (key TEXT PRIMARY KEY)""",
            """CREATE TABLE IF NOT EXISTS storage_cleanup (article TEXT PRIMARY KEY)""",
        ):
            connection.execute(text(statement))
        if USING_POSTGRES:
            for table in ("articles", "readers", "bookmarks", "library_settings", "storage_cleanup"):
                connection.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        if os.environ.get("FIELDNOTES_SAMPLES", "1") == "1" and connection.execute(text("""
            INSERT INTO library_settings VALUES ('samples_initialized') ON CONFLICT DO NOTHING
        """)).rowcount:
            for item in json.loads((ROOT / "samples.json").read_text(encoding="utf-8")):
                connection.execute(text("""
                    INSERT INTO articles
                    (id,title,author,kind,topic,description,body,status,published,sample)
                    VALUES (:id,:title,:author,:kind,:topic,:description,:body,'published',NULL,1)
                    ON CONFLICT DO NOTHING
                """), item)

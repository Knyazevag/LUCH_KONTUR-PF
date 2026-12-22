"""SQLite index of extracted chunks and Ollama embeddings."""

from __future__ import annotations

import json
import math
import sqlite3

from paths import DB_PATH


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY,
            folder TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            chars INTEGER NOT NULL,
            indexed_at TEXT NOT NULL,
            error TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL,
            folder TEXT NOT NULL,
            chunk_no INTEGER NOT NULL,
            page INTEGER,
            text TEXT NOT NULL,
            embedding TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_folder ON chunks(folder)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path)")
    cols = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
    if "page" not in cols:
        conn.execute("ALTER TABLE chunks ADD COLUMN page INTEGER")
    conn.commit()
    return conn


def file_record(conn: sqlite3.Connection, path: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM files WHERE path = ?", (path,)).fetchone()


def upsert_file(
    conn: sqlite3.Connection,
    *,
    path: str,
    folder: str,
    mtime_ns: int,
    size: int,
    chars: int,
    indexed_at: str,
    error: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO files(path, folder, mtime_ns, size, chars, indexed_at, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            folder=excluded.folder,
            mtime_ns=excluded.mtime_ns,
            size=excluded.size,
            chars=excluded.chars,
            indexed_at=excluded.indexed_at,
            error=excluded.error
        """,
        (path, folder, mtime_ns, size, chars, indexed_at, error),
    )


def replace_chunks(
    conn: sqlite3.Connection,
    path: str,
    folder: str,
    chunks: list[tuple[int, str, list[float], int | None]],
) -> None:
    conn.execute("DELETE FROM chunks WHERE path = ?", (path,))
    conn.executemany(
        "INSERT INTO chunks(path, folder, chunk_no, page, text, embedding) VALUES (?, ?, ?, ?, ?, ?)",
        [(path, folder, n, page, text, json.dumps(vec)) for n, text, vec, page in chunks],
    )


def files_missing_pages(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        """
        SELECT DISTINCT path FROM chunks
        WHERE page IS NULL AND lower(path) LIKE '%.pdf'
        """
    ).fetchall()
    return {row["path"] for row in rows}


def delete_missing(conn: sqlite3.Connection, live_paths: set[str]) -> None:
    rows = conn.execute("SELECT path FROM files").fetchall()
    for row in rows:
        if row["path"] not in live_paths:
            conn.execute("DELETE FROM chunks WHERE path = ?", (row["path"],))
            conn.execute("DELETE FROM files WHERE path = ?", (row["path"],))


def stats(conn: sqlite3.Connection) -> dict:
    files = conn.execute("SELECT COUNT(*) AS n FROM files WHERE error IS NULL AND chars > 0").fetchone()["n"]
    chunks = conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
    errors = conn.execute("SELECT COUNT(*) AS n FROM files WHERE error IS NOT NULL").fetchone()["n"]
    return {"files": files, "chunks": chunks, "errors": errors}


def load_chunks(conn: sqlite3.Connection, folder: str | None) -> list[sqlite3.Row]:
    if folder:
        return conn.execute(
            "SELECT path, folder, chunk_no, page, text, embedding FROM chunks WHERE folder = ?",
            (folder,),
        ).fetchall()
    return conn.execute("SELECT path, folder, chunk_no, page, text, embedding FROM chunks").fetchall()


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / math.sqrt(na * nb)

"""SQLite job store for tracking BN-MOM-Tool analysis and formatting jobs."""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


@contextmanager
def get_conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with get_conn(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                video_path TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'media',
                meeting_title TEXT NOT NULL DEFAULT '',
                meeting_date TEXT NOT NULL DEFAULT '',
                start_time TEXT NOT NULL DEFAULT '',
                end_time TEXT NOT NULL DEFAULT '',
                venue TEXT NOT NULL DEFAULT '',
                ref_no TEXT NOT NULL DEFAULT '',
                prepared_by TEXT NOT NULL DEFAULT '',
                recorded_by TEXT NOT NULL DEFAULT '',
                next_meeting_date TEXT NOT NULL DEFAULT '',
                client_org TEXT NOT NULL DEFAULT '',
                bn_attendees TEXT NOT NULL DEFAULT '',
                client_attendees TEXT NOT NULL DEFAULT '',
                internal_attendees TEXT NOT NULL DEFAULT '',
                absentees TEXT NOT NULL DEFAULT '',
                attendees TEXT NOT NULL DEFAULT '',
                agenda TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT 'auto',
                expected_speakers INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                duration_sec REAL,
                report_md_path TEXT,
                report_html_path TEXT,
                report_json_path TEXT,
                report_docx_path TEXT,
                transcript_txt_path TEXT,
                error TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )

        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        migrations = {
            "source_type": "TEXT NOT NULL DEFAULT 'media'",
            "start_time": "TEXT NOT NULL DEFAULT ''",
            "end_time": "TEXT NOT NULL DEFAULT ''",
            "venue": "TEXT NOT NULL DEFAULT ''",
            "ref_no": "TEXT NOT NULL DEFAULT ''",
            "prepared_by": "TEXT NOT NULL DEFAULT ''",
            "recorded_by": "TEXT NOT NULL DEFAULT ''",
            "next_meeting_date": "TEXT NOT NULL DEFAULT ''",
            "client_org": "TEXT NOT NULL DEFAULT ''",
            "bn_attendees": "TEXT NOT NULL DEFAULT ''",
            "client_attendees": "TEXT NOT NULL DEFAULT ''",
            "internal_attendees": "TEXT NOT NULL DEFAULT ''",
            "absentees": "TEXT NOT NULL DEFAULT ''",
            "expected_speakers": "INTEGER NOT NULL DEFAULT 0",
            "report_docx_path": "TEXT",
        }
        for col, col_def in migrations.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {col_def}")

        now = time.time()
        conn.execute(
            """
            UPDATE jobs
               SET status = 'queued',
                   stage = 'queued',
                   progress = 0,
                   message = 'Re-queued after server restart',
                   updated_at = ?
             WHERE status = 'running'
            """,
            (now,),
        )


def _combine_attendees(bn: str, client: str, internal: str, extra: str) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    for block in (bn, client, internal, extra):
        for raw in block.replace(";", ",").replace("\n", ",").split(","):
            clean = " ".join(raw.split()).strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                parts.append(clean)
    return ", ".join(parts)


def create_job(
    db_path: Path,
    job_id: str,
    filename: str,
    video_path: str,
    *,
    source_type: str = "media",
    meeting_title: str = "",
    meeting_date: str = "",
    start_time: str = "",
    end_time: str = "",
    venue: str = "",
    ref_no: str = "",
    prepared_by: str = "",
    recorded_by: str = "",
    next_meeting_date: str = "",
    client_org: str = "",
    bn_attendees: str = "",
    client_attendees: str = "",
    internal_attendees: str = "",
    absentees: str = "",
    attendees: str = "",
    agenda: str = "",
    language: str = "auto",
    expected_speakers: int = 0,
) -> None:
    now = time.time()
    speakers_val = max(0, int(expected_speakers or 0))
    combined_attendees = _combine_attendees(bn_attendees, client_attendees, internal_attendees, attendees)
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO jobs (
                id, filename, video_path, source_type,
                meeting_title, meeting_date, start_time, end_time,
                venue, ref_no, prepared_by, recorded_by, next_meeting_date,
                client_org, bn_attendees, client_attendees, internal_attendees, absentees,
                attendees, agenda, language, expected_speakers,
                status, stage, progress, message, created_at, updated_at
            )
            VALUES (
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                'queued', 'queued', 0, 'Waiting in queue', ?, ?
            )
            """,
            (
                job_id,
                filename,
                video_path,
                (source_type or "media").strip(),
                meeting_title.strip(),
                meeting_date.strip(),
                start_time.strip(),
                end_time.strip(),
                venue.strip(),
                ref_no.strip(),
                prepared_by.strip(),
                recorded_by.strip(),
                next_meeting_date.strip(),
                client_org.strip(),
                bn_attendees.strip(),
                client_attendees.strip(),
                internal_attendees.strip(),
                absentees.strip(),
                combined_attendees,
                agenda.strip(),
                (language or "auto").strip() or "auto",
                speakers_val,
                now,
                now,
            ),
        )


def list_jobs(db_path: Path) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_job(db_path: Path, job_id: str) -> Optional[dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None


def claim_next_queued_job(db_path: Path) -> Optional[dict[str, Any]]:
    now = time.time()
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """
            UPDATE jobs
               SET status = 'running',
                   stage = 'starting',
                   progress = 5,
                   message = 'Starting BN MoM pipeline',
                   updated_at = ?
             WHERE id = ? AND status = 'queued'
            """,
            (now, row["id"]),
        )
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
        return dict(updated) if updated else None


def update_job_progress(
    db_path: Path,
    job_id: str,
    *,
    status: Optional[str] = None,
    stage: Optional[str] = None,
    progress: Optional[int] = None,
    message: Optional[str] = None,
    duration_sec: Optional[float] = None,
    report_md_path: Optional[str] = None,
    report_html_path: Optional[str] = None,
    report_json_path: Optional[str] = None,
    report_docx_path: Optional[str] = None,
    transcript_txt_path: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    fields: list[str] = ["updated_at = ?"]
    values: list[Any] = [time.time()]

    for col, val in (
        ("status", status),
        ("stage", stage),
        ("progress", progress),
        ("message", message),
        ("duration_sec", duration_sec),
        ("report_md_path", report_md_path),
        ("report_html_path", report_html_path),
        ("report_json_path", report_json_path),
        ("report_docx_path", report_docx_path),
        ("transcript_txt_path", transcript_txt_path),
        ("error", error),
    ):
        if val is not None:
            fields.append(f"{col} = ?")
            values.append(val)

    values.append(job_id)
    sql = f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?"
    with get_conn(db_path) as conn:
        conn.execute(sql, values)


def delete_job(db_path: Path, job_id: str) -> None:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

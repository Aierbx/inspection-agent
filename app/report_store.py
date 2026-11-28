import sqlite3
from contextlib import closing
from pathlib import Path

from app.schemas import DetectionResult, GenerateResponse, ReportModelOutput


class ReportStore:
    def __init__(self, path: Path):
        self.path = path

    def connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return closing(connection)

    def init(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS report_sessions (
                    session_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    batch_id TEXT NOT NULL,
                    detection_json TEXT NOT NULL,
                    latest_version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS report_versions (
                    session_id TEXT NOT NULL REFERENCES report_sessions(session_id),
                    version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    model_json TEXT NOT NULL,
                    PRIMARY KEY (session_id, version)
                );
                CREATE TABLE IF NOT EXISTS chat_turns (
                    request_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    report_id TEXT,
                    base_version INTEGER,
                    status TEXT NOT NULL,
                    new_version INTEGER
                );
            """)

    @staticmethod
    def insert_version(conn, report: GenerateResponse, model: ReportModelOutput):
        conn.execute("""INSERT INTO report_versions
            (session_id, version, created_at, status, response_json, model_json)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (report.session_id, report.version, report.created_at.isoformat(), report.status,
             report.model_dump_json(), model.model_dump_json()))

    def create(self, detection: DetectionResult, report: GenerateResponse, model: ReportModelOutput, job_id=None, expected_instruction_revision=None):
        with self.connect() as conn, conn:
            if job_id is not None:
                conn.execute('BEGIN IMMEDIATE')
                job = conn.execute('SELECT status FROM report_jobs WHERE id=?',(job_id,)).fetchone()
                if job is None or job['status'] != 'running':
                    return False
                from app.runtime_instructions import check_revision
                check_revision(conn,'report',job_id,expected_instruction_revision)
            conn.execute("""INSERT INTO report_sessions
                (session_id, event_id, batch_id, detection_json, latest_version, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (report.session_id, detection.event_id, detection.batch_id, detection.model_dump_json(),
                 report.version, report.created_at.isoformat()))
            self.insert_version(conn, report, model)
            if job_id is not None:
                conn.execute("UPDATE report_jobs SET status='complete', result=?, message='报告已生成' WHERE id=?",
                             (report.model_dump_json(),job_id))
            return True

    def append(self, report: GenerateResponse, model: ReportModelOutput, request_id: str | None = None, expected_instruction_revision=None) -> bool:
        with self.connect() as conn, conn:
            if request_id is not None:
                conn.execute("BEGIN IMMEDIATE")
                from app.runtime_instructions import check_revision
                check_revision(conn,'chat',request_id,expected_instruction_revision)
                turn = conn.execute("SELECT * FROM chat_turns WHERE request_id = ?", (request_id,)).fetchone()
                if (turn is None or turn["status"] != "running" or turn["new_version"] is not None
                        or turn["report_id"] != report.session_id or turn["base_version"] != report.version - 1):
                    return False
            current = conn.execute("""UPDATE report_sessions SET latest_version = ?, updated_at = ?
                WHERE session_id = ? AND latest_version = ?""",
                (report.version, report.created_at.isoformat(), report.session_id, report.version - 1))
            if current.rowcount != 1:
                return False
            self.insert_version(conn, report, model)
            if request_id is not None:
                conn.execute("UPDATE chat_turns SET new_version = ? WHERE request_id = ?", (report.version, request_id))
            return True

    def start_turn(self, request_id, session_id, report_id, base_version):
        with self.connect() as conn, conn:
            row = conn.execute("""INSERT OR IGNORE INTO chat_turns
                (request_id, session_id, report_id, base_version, status) VALUES (?, ?, ?, ?, 'running')""",
                (request_id, session_id, report_id, base_version))
            return row.rowcount == 1

    def turn(self, request_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM chat_turns WHERE request_id = ?", (request_id,)).fetchone()
            return dict(row) if row else None

    def finish_turn(self, request_id,expected_instruction_revision=None):
        with self.connect() as conn, conn:
            if expected_instruction_revision is not None:
                conn.execute('BEGIN IMMEDIATE')
                from app.runtime_instructions import check_revision
                check_revision(conn,'chat',request_id,expected_instruction_revision)
            conn.execute("UPDATE chat_turns SET status = 'complete' WHERE request_id = ? AND status = 'running'", (request_id,))

    def cancel_turn(self, request_id):
        with self.connect() as conn, conn:
            conn.execute("INSERT OR IGNORE INTO chat_turns (request_id, status) VALUES (?, 'cancelled')", (request_id,))
            conn.execute("UPDATE chat_turns SET status = 'cancelled' WHERE request_id = ? AND status = 'running'", (request_id,))
            return dict(conn.execute("SELECT * FROM chat_turns WHERE request_id = ?", (request_id,)).fetchone())

    def list(self):
        with self.connect() as conn:
            rows = conn.execute("""SELECT session_id, event_id, batch_id, latest_version, updated_at
                FROM report_sessions ORDER BY updated_at DESC, session_id""")
            return [dict(row) for row in rows]

    def history(self, session_id: str):
        with self.connect() as conn:
            rows = [dict(row) for row in conn.execute("""SELECT version, created_at, status,
                json_extract(response_json, '$.restored_from_version') AS restored_from_version
                FROM report_versions WHERE session_id = ? ORDER BY version DESC""", (session_id,))]
            return {"session_id": session_id, "latest_version": rows[0]["version"], "versions": rows} if rows else None

    def version(self, session_id: str, version: int):
        with self.connect() as conn:
            row = conn.execute("""SELECT response_json FROM report_versions
                WHERE session_id = ? AND version = ?""", (session_id, version)).fetchone()
            return GenerateResponse.model_validate_json(row["response_json"]) if row else None

    def restore_source(self, session_id: str, version: int):
        with self.connect() as conn:
            row = conn.execute("""SELECT latest_version, response_json, model_json
                FROM report_sessions JOIN report_versions USING (session_id)
                WHERE session_id = ? AND version = ?""", (session_id, version)).fetchone()
        if row is None:
            return None
        return (row["latest_version"], GenerateResponse.model_validate_json(row["response_json"]),
                ReportModelOutput.model_validate_json(row["model_json"]))

    def latest(self, session_id: str):
        with self.connect() as conn:
            row = conn.execute("""SELECT detection_json, response_json, model_json
                FROM report_sessions JOIN report_versions USING (session_id)
                WHERE session_id = ? AND version = latest_version""", (session_id,)).fetchone()
        if row is None:
            return None
        return (DetectionResult.model_validate_json(row["detection_json"]),
                GenerateResponse.model_validate_json(row["response_json"]),
                ReportModelOutput.model_validate_json(row["model_json"]))

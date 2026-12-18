"""SQLite 저장소: 프로젝트, 강의, 미디어, 작업, 연속 녹화 배치, 사이트별 녹화 허용 정책."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from lecture_manager.domain.models import (
    BatchOptions,
    Job,
    JobStatus,
    Lecture,
    LectureInput,
    MediaAsset,
    Project,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    root_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lectures (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    course TEXT NOT NULL DEFAULT '',
    instructor TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    expected_duration INTEGER
);
CREATE TABLE IF NOT EXISTS media_assets (
    id INTEGER PRIMARY KEY,
    lecture_id INTEGER NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    source_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    duration REAL,
    format TEXT,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_sha ON media_assets(sha256);
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    options_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    lecture_id INTEGER NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
    adapter TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    message TEXT,
    updated_at TEXT NOT NULL,
    batch_id INTEGER REFERENCES batches(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS recording_policies (
    domain TEXT PRIMARY KEY,
    allowed INTEGER NOT NULL,              -- 화면 녹화 허용
    note TEXT NOT NULL DEFAULT '',
    confirmed_at TEXT NOT NULL,
    download_allowed INTEGER               -- 공개 영상 다운로드 허용 (NULL = 미확인)
);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


_DOMAIN_ALIASES = {"youtu.be": "youtube.com", "youtube-nocookie.com": "youtube.com"}


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    return _DOMAIN_ALIASES.get(host, host)


class Database:
    """스레드 간 공유 가능한 얇은 SQLite 래퍼 (녹화 작업 스레드와 UI 스레드가 함께 사용)."""

    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL") if str(path) != ":memory:" else None
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(recording_policies)")}
            if "download_allowed" not in cols:  # v0.1 DB 마이그레이션
                self._conn.execute("ALTER TABLE recording_policies ADD COLUMN download_allowed INTEGER")
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    # ---- projects / lectures ----------------------------------------
    def ensure_project(self, name: str, root_path: str) -> Project:
        row = self._one("SELECT * FROM projects WHERE name = ?", (name,))
        if row is None:
            self._exec("INSERT INTO projects(name, root_path, created_at) VALUES (?,?,?)", (name, root_path, now()))
            row = self._one("SELECT * FROM projects WHERE name = ?", (name,))
        return Project(**dict(row))

    def get_project(self, project_id: int) -> Project:
        return Project(**dict(self._one("SELECT * FROM projects WHERE id = ?", (project_id,))))

    def add_lecture(self, project_id: int, url: str, title: str = "", course: str = "",
                    expected_duration: int | None = None) -> Lecture:
        cur = self._exec(
            "INSERT INTO lectures(project_id, title, url, course, expected_duration) VALUES (?,?,?,?,?)",
            (project_id, title, url, course, expected_duration),
        )
        return self.get_lecture(cur.lastrowid)

    def get_lecture(self, lecture_id: int) -> Lecture:
        return Lecture(**dict(self._one("SELECT * FROM lectures WHERE id = ?", (lecture_id,))))

    def update_lecture_title(self, lecture_id: int, title: str) -> None:
        self._exec("UPDATE lectures SET title = ? WHERE id = ?", (title, lecture_id))

    def update_lecture_duration(self, lecture_id: int, seconds: int | None) -> None:
        self._exec("UPDATE lectures SET expected_duration = ? WHERE id = ?", (seconds, lecture_id))

    # ---- media -------------------------------------------------------
    def add_media_asset(self, lecture_id: int, path: str, source_type: str, size: int,
                        duration: float | None, fmt: str | None, sha256: str) -> MediaAsset:
        cur = self._exec(
            "INSERT INTO media_assets(lecture_id, path, source_type, size, duration, format, sha256, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (lecture_id, path, source_type, size, duration, fmt, sha256, now()),
        )
        return MediaAsset(**dict(self._one("SELECT * FROM media_assets WHERE id = ?", (cur.lastrowid,))))

    def find_assets_by_sha(self, sha256: str) -> list[MediaAsset]:
        return [MediaAsset(**dict(r)) for r in self._all("SELECT * FROM media_assets WHERE sha256 = ?", (sha256,))]

    def assets_for_lecture(self, lecture_id: int) -> list[MediaAsset]:
        return [MediaAsset(**dict(r)) for r in self._all("SELECT * FROM media_assets WHERE lecture_id = ?", (lecture_id,))]

    # ---- batches / jobs ---------------------------------------------
    def create_batch(self, project_id: int, name: str, options: BatchOptions) -> int:
        cur = self._exec(
            "INSERT INTO batches(project_id, name, options_json, created_at) VALUES (?,?,?,?)",
            (project_id, name, json.dumps(options.to_dict()), now()),
        )
        return cur.lastrowid

    def get_batch(self, batch_id: int) -> dict:
        row = self._one("SELECT * FROM batches WHERE id = ?", (batch_id,))
        return dict(row) if row else {}

    def latest_batch_id(self) -> int | None:
        row = self._one("SELECT id FROM batches ORDER BY id DESC LIMIT 1")
        return row["id"] if row else None

    def batch_history(self) -> list[dict]:
        return [dict(row) for row in self._all("""
            SELECT b.id, p.name AS project, b.created_at, COUNT(j.id) AS total,
                   COUNT(CASE WHEN j.status='completed' THEN 1 END) AS completed
            FROM batches b JOIN projects p ON p.id=b.project_id
            LEFT JOIN jobs j ON j.batch_id=b.id GROUP BY b.id ORDER BY b.id DESC
        """)]

    def library(self) -> list[dict]:
        return [dict(row) for row in self._all("""
            SELECT a.*, p.name AS project, l.title
            FROM media_assets a JOIN lectures l ON a.lecture_id=l.id
            JOIN projects p ON p.id=l.project_id ORDER BY a.id DESC
        """)]

    def batch_options(self, batch_id: int) -> BatchOptions:
        return BatchOptions.from_dict(json.loads(self.get_batch(batch_id)["options_json"]))

    def save_batch_options(self, batch_id: int, options: BatchOptions) -> None:
        self._exec("UPDATE batches SET options_json = ? WHERE id = ?", (json.dumps(options.to_dict()), batch_id))

    def add_batch_items(self, batch_id: int, items: list[LectureInput], course: str = "",
                        adapter: str | None = None) -> list[Job]:
        """adapter = 수집 방식(auto/download/record). 생략하면 배치 옵션의 method."""
        batch = self.get_batch(batch_id)
        adapter = adapter or self.batch_options(batch_id).method.value
        row = self._one("SELECT COALESCE(MAX(position), -1) AS p FROM jobs WHERE batch_id = ?", (batch_id,))
        pos = row["p"] + 1
        jobs = []
        for item in items:
            lecture = self.add_lecture(batch["project_id"], item.url, item.title, course, item.expected_duration)
            cur = self._exec(
                "INSERT INTO jobs(lecture_id, adapter, status, updated_at, batch_id, position) VALUES (?,?,?,?,?,?)",
                (lecture.id, adapter, JobStatus.PENDING.value, now(), batch_id, pos),
            )
            jobs.append(self.get_job(cur.lastrowid))
            pos += 1
        return jobs

    def _job(self, row: sqlite3.Row) -> Job:
        d = dict(row)
        d["status"] = JobStatus(d["status"])
        return Job(**d)

    def get_job(self, job_id: int) -> Job:
        return self._job(self._one("SELECT * FROM jobs WHERE id = ?", (job_id,)))

    def batch_jobs(self, batch_id: int) -> list[Job]:
        rows = self._all("SELECT * FROM jobs WHERE batch_id = ? ORDER BY position, id", (batch_id,))
        return [self._job(r) for r in rows]

    def update_job(self, job_id: int, *, status: JobStatus | None = None, progress: float | None = None,
                   attempts: int | None = None, error: str | None | type(...) = ...,
                   message: str | None | type(...) = ...) -> None:
        sets, params = ["updated_at = ?"], [now()]
        if status is not None:
            sets.append("status = ?"); params.append(JobStatus(status).value)
        if progress is not None:
            sets.append("progress = ?"); params.append(progress)
        if attempts is not None:
            sets.append("attempts = ?"); params.append(attempts)
        if error is not ...:
            sets.append("error = ?"); params.append(error)
        if message is not ...:
            sets.append("message = ?"); params.append(message)
        params.append(job_id)
        self._exec(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", tuple(params))

    def move_job(self, job_id: int, delta: int) -> None:
        """대기열 순서 변경 (delta=-1 위로, +1 아래로)."""
        job = self.get_job(job_id)
        jobs = self.batch_jobs(job.batch_id)
        idx = next(i for i, j in enumerate(jobs) if j.id == job_id)
        other = idx + delta
        if not 0 <= other < len(jobs):
            return
        jobs[idx], jobs[other] = jobs[other], jobs[idx]
        with self._lock:
            for pos, j in enumerate(jobs):
                self._conn.execute("UPDATE jobs SET position = ? WHERE id = ?", (pos, j.id))
            self._conn.commit()

    def set_job_adapter(self, job_id: int, adapter: str) -> None:
        self._exec("UPDATE jobs SET adapter = ?, updated_at = ? WHERE id = ?", (adapter, now(), job_id))

    def remove_job(self, job_id: int) -> None:
        self._exec("DELETE FROM jobs WHERE id = ?", (job_id,))

    def reset_job(self, job_id: int) -> None:
        """실패/건너뜀 항목을 다시 대기 상태로."""
        self.update_job(job_id, status=JobStatus.PENDING, progress=0.0, attempts=0, error=None, message=None)

    def mark_interrupted_jobs(self) -> int:
        """앱 시작 시: 'running' 으로 남아 있는 작업 = 비정상 종료된 작업."""
        cur = self._exec(
            "UPDATE jobs SET status = ?, message = ?, updated_at = ? WHERE status = ?",
            (JobStatus.INTERRUPTED.value, "앱 비정상 종료로 중단됨", now(), JobStatus.RUNNING.value),
        )
        return cur.rowcount

    # ---- recording policy -------------------------------------------
    def set_recording_policy(self, domain: str, allowed: bool, note: str = "") -> None:
        self.set_site_policy(domain, record=allowed, note=note)

    def set_site_policy(self, domain: str, *, record: bool | None = None, download: bool | None = None,
                        note: str | None = None) -> None:
        """사이트(도메인)별 허용 확인. None 인 항목은 기존 값을 유지한다."""
        domain = domain.lower().strip()
        if domain.startswith("www."):
            domain = domain[4:]
        row = self._one("SELECT * FROM recording_policies WHERE domain = ?", (domain,))
        cur = dict(row) if row else {"allowed": 0, "download_allowed": None, "note": ""}
        self._exec(
            "INSERT INTO recording_policies(domain, allowed, download_allowed, note, confirmed_at)"
            " VALUES (?,?,?,?,?) ON CONFLICT(domain) DO UPDATE SET allowed=excluded.allowed,"
            " download_allowed=excluded.download_allowed, note=excluded.note, confirmed_at=excluded.confirmed_at",
            (domain,
             int(record) if record is not None else cur["allowed"],
             int(download) if download is not None else cur["download_allowed"],
             note if note is not None else cur["note"], now()),
        )

    def recording_policies(self) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM recording_policies ORDER BY domain")]

    def _policy_value(self, url: str, column: str) -> bool:
        """가장 구체적인 도메인부터 상위 도메인 순으로, 값이 기록된 첫 정책을 따른다.
        기록이 없으면 False (요구사항서 3장: 확인되지 않은 수집 방식은 비활성)."""
        parts = domain_of(url).split(".")
        for i in range(len(parts) - 1):
            row = self._one(f"SELECT {column} AS v FROM recording_policies WHERE domain = ?", (".".join(parts[i:]),))
            if row is not None and row["v"] is not None:
                return bool(row["v"])
        return False

    def is_recording_allowed(self, url: str) -> bool:
        return self._policy_value(url, "allowed")

    def is_download_allowed(self, url: str) -> bool:
        return self._policy_value(url, "download_allowed")

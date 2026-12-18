"""SQLite 저장소: 프로젝트, 강의, 미디어, 작업, 연속 녹화 배치.

recording_policies 테이블은 이전 버전 DB 호환을 위해 남겨 두지만 더 이상 사용하지 않는다 (모든 사이트 허용)."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from lecture_manager.storage.paths import write_json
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
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(projects)")}
            if "media_folder" not in cols:  # v0.3: 프로젝트별 저장 폴더
                self._conn.execute("ALTER TABLE projects ADD COLUMN media_folder TEXT")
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
    def project_exists(self, name: str) -> bool:
        return self._one("SELECT 1 FROM projects WHERE name = ?", (name,)) is not None

    def ensure_project(self, name: str, root_path: str) -> Project:
        row = self._one("SELECT * FROM projects WHERE name = ?", (name,))
        if row is None:
            self._exec("INSERT INTO projects(name, root_path, created_at) VALUES (?,?,?)", (name, root_path, now()))
            row = self._one("SELECT * FROM projects WHERE name = ?", (name,))
        return Project(**dict(row))

    def rename_project(self, project_id: int, new_name: str) -> None:
        """같은 이름의 프로젝트가 있으면 ValueError."""
        other = self._one("SELECT id FROM projects WHERE name = ? AND id != ?", (new_name, project_id))
        if other is not None:
            raise ValueError(f"'{new_name}' 프로젝트가 이미 있습니다. 다른 이름을 입력하세요.")
        self._exec("UPDATE projects SET name = ? WHERE id = ?", (new_name, project_id))

    def set_project_folder(self, project_id: int, folder: str | None) -> None:
        self._exec("UPDATE projects SET media_folder = ? WHERE id = ?", (folder, project_id))

    def move_asset_paths(self, old_dir: str, new_dir: str) -> list[Path]:
        """폴더 이름을 바꾼 뒤, 그 아래 파일들의 경로 기록을 새 폴더로 고친다."""
        old_prefix = old_dir.rstrip("\\/") + os.sep
        new_prefix = new_dir.rstrip("\\/") + os.sep
        rows = self._all("SELECT id, path FROM media_assets")
        failed = []
        for r in rows:
            if r["path"].startswith(old_prefix):
                updated = new_prefix + r["path"][len(old_prefix):]
                self._exec("UPDATE media_assets SET path = ? WHERE id = ?", (updated, r["id"]))
                meta = Path(updated).parent.parent / "metadata" / "lecture.json"
                if not meta.is_file():
                    continue
                try:
                    data = json.loads(meta.read_text(encoding="utf-8"))
                    if data["asset"]["id"] != r["id"]:
                        continue  # 같은 강의의 이전 파일
                    data["asset"]["path"] = updated
                    write_json(meta, data)
                except (OSError, ValueError, KeyError, TypeError):
                    failed.append(meta)
        return failed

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
        jobs = []
        # 한 번에 붙여넣은 목록은 한 트랜잭션으로 저장한다. 중간 실패 시 고아 강의가 남지 않는다.
        with self._lock, self._conn:
            row = self._one("SELECT COALESCE(MAX(position), -1) AS p FROM jobs WHERE batch_id = ?", (batch_id,))
            for pos, item in enumerate(items, row["p"] + 1):
                lecture = self._conn.execute(
                    "INSERT INTO lectures(project_id, title, url, course, expected_duration) VALUES (?,?,?,?,?)",
                    (batch["project_id"], item.title, item.url, course, item.expected_duration),
                )
                cur = self._conn.execute(
                    "INSERT INTO jobs(lecture_id, adapter, status, updated_at, batch_id, position) VALUES (?,?,?,?,?,?)",
                    (lecture.lastrowid, adapter, JobStatus.PENDING.value, now(), batch_id, pos),
                )
                jobs.append(self.get_job(cur.lastrowid))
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
        with self._lock, self._conn:
            job = self._one("SELECT batch_id, position FROM jobs WHERE id = ?", (job_id,))
            if job:
                self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
                self._conn.execute("UPDATE jobs SET position=position-1 WHERE batch_id=? AND position>?",
                                   (job["batch_id"], job["position"]))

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

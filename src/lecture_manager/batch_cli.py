"""연속 수집 CLI (UI 없이 사용). 공개 URL 은 자동 다운로드, 인증이 필요한 URL 은 녹화.

  python -m lecture_manager.batch_cli obs-test
  python -m lecture_manager.batch_cli run urls.txt --project "Digital DJ Tips"
  python -m lecture_manager.batch_cli resume            # 마지막 배치의 남은 항목 이어서 녹화
"""

from __future__ import annotations

import argparse
import signal
import sys
import threading
from pathlib import Path

from lecture_manager.app_context import AppContext
from lecture_manager.browser import chromium
from lecture_manager.config import AppSettings
from lecture_manager.domain.models import AcquireMethod, BatchOptions, EndDetection, RecordMode
from lecture_manager.queue.batch_recording import BatchCallbacks, BatchRecordingRunner
from lecture_manager.queue.url_list import parse_url_list


def _run_batch(ctx: AppContext, batch_id: int) -> int:
    resume_evt = threading.Event()

    def attention(msg: str) -> None:
        print(f"\n[!] {msg}\n    해결 후 Enter 를 누르면 재개합니다 (Ctrl+C: 중지)")
        resume_evt.set()

    cb = BatchCallbacks(
        on_log=lambda m: print(m),
        on_attention=attention,
        on_job_update=lambda j: None,
    )
    runner = BatchRecordingRunner(ctx.db, ctx.settings, batch_id, ctx.make_recorder,
                                  ctx.browser_factory(ctx.db.batch_options(batch_id).record_mode), cb,
                                  obs_connector=ctx.connect_obs)
    signal.signal(signal.SIGINT, lambda *_: runner.cancel())
    t = threading.Thread(target=runner.run, daemon=True)
    t.start()
    while t.is_alive():
        if resume_evt.wait(0.5):
            resume_evt.clear()
            try:
                input()
            except EOFError:
                runner.cancel()
                break
            runner.resume()
    t.join()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lecture-batch", description="여러 강의 URL 연속 수집 (다운로드/녹화)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("obs-test", help="OBS 연결 테스트")

    sub.add_parser("install-browser", help=f"전용 브라우저 설치 (약 {chromium.DOWNLOAD_MB}MB 다운로드)")

    run = sub.add_parser("run", help="URL 목록 파일로 새 배치 실행")
    run.add_argument("url_file", type=Path)
    run.add_argument("--project", default="Default")
    run.add_argument("--course", default="")
    run.add_argument("--gap", type=float, default=5.0, help="항목 간 대기(초)")
    run.add_argument("--method", choices=[m.value for m in AcquireMethod], default="auto",
                     help="auto=공개 영상 다운로드, 안 되면 녹화 / download / record / audio=소리만 MP3 로 다운로드")
    run.add_argument("--end", choices=[e.value for e in EndDetection], default="auto")
    run.add_argument("--attempts", type=int, default=2)
    run.add_argument("--no-fullscreen", action="store_true")
    run.add_argument("--record-mode", choices=[m.value for m in RecordMode], default="screen",
                     help="screen=모니터 전체 / window=Chrome 창만 (Windows·macOS) / "
                          "browser=전용 브라우저 창만 (Windows·macOS, 먼저 install-browser)")
    run.add_argument("--dry-run", action="store_true", help="목록 해석 결과만 출력")

    sub.add_parser("resume", help="마지막 배치의 남은 항목 이어서 실행")

    args = p.parse_args(argv)
    if args.cmd == "obs-test":
        ctx = AppContext()
        from lecture_manager.acquisition.obs_setup import describe, diagnose, install_command, DOWNLOAD_URL

        d = diagnose(ctx.settings.obs_host, ctx.make_recorder, ctx.settings.obs_path)
        print(describe(d))
        if not d.installed and d.local:
            print(f"\n다운로드: {DOWNLOAD_URL}" + (f"\n설치 명령: {install_command()}" if install_command() else ""))
        return 0 if d.connected else 1

    if args.cmd == "install-browser":
        folder = AppSettings.load().dedicated_browser_dir
        try:
            exe = chromium.installed_exe(folder) or chromium.install(folder, lambda p: print(f"\r{p}%", end="", flush=True))
        except RuntimeError as e:
            print(f"\n[오류] {e}")
            return 1
        print(f"\n전용 브라우저 준비됨: {exe}")
        return 0

    if args.cmd == "resume":
        ctx = AppContext()
        batch_id = ctx.db.latest_batch_id()
        if batch_id is None:
            print("배치가 없습니다")
            return 1
        return _run_batch(ctx, batch_id)

    # run
    try:
        text = args.url_file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as e:
        print(f"[오류] UTF-8 URL 목록을 읽을 수 없습니다. {e}")
        return 1
    result = parse_url_list(text, strict_duration=True)
    for e in result.errors:
        print(f"[오류] {e}")
    for d in result.duplicates:
        print(f"[중복 제외] {d}")
    for i, item in enumerate(result.items, 1):
        print(f"{i:3}. {item.url}  {item.title}")
    if not result.items:
        return 1
    if args.dry_run:
        return 0
    ctx = AppContext()
    project = ctx.db.ensure_project(args.project, str(ctx.settings.root_path))
    opts = BatchOptions(gap_seconds=args.gap, end_detection=EndDetection(args.end),
                        method=AcquireMethod(args.method),
                        max_attempts=args.attempts, fullscreen=not args.no_fullscreen,
                        record_mode=RecordMode(args.record_mode))
    batch_id = ctx.db.create_batch(project.id, args.url_file.stem, opts)
    ctx.db.add_batch_items(batch_id, result.items, course=args.course)
    return _run_batch(ctx, batch_id)


if __name__ == "__main__":
    sys.exit(main())

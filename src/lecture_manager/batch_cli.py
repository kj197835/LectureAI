"""연속 수집 CLI (UI 없이 사용). 공개 URL 은 자동 다운로드, 인증이 필요한 URL 은 녹화.

  python -m lecture_manager.batch_cli policy allow-download youtube.com --note "본인 채널 영상"
  python -m lecture_manager.batch_cli policy allow training.digitaldjtips.com --note "권리자 서면 허가 2026-12-18"
  python -m lecture_manager.batch_cli policy list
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
from lecture_manager.domain.models import AcquireMethod, BatchOptions, EndDetection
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
    runner = BatchRecordingRunner(ctx.db, ctx.settings, batch_id, ctx.make_recorder, ctx.make_browser, cb)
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

    pol = sub.add_parser("policy", help="사이트별 다운로드·녹화 허용 확인 기록")
    pol.add_argument("action", choices=["allow", "deny", "allow-download", "deny-download", "list"],
                     help="allow/deny = 녹화, allow-download/deny-download = 공개 영상 다운로드")
    pol.add_argument("domain", nargs="?")
    pol.add_argument("--note", default="", help="허용 근거 (약관 조항, 권리자 허가 등)")

    sub.add_parser("obs-test", help="OBS 연결 테스트")

    run = sub.add_parser("run", help="URL 목록 파일로 새 배치 실행")
    run.add_argument("url_file", type=Path)
    run.add_argument("--project", default="Default")
    run.add_argument("--course", default="")
    run.add_argument("--gap", type=float, default=5.0, help="항목 간 대기(초)")
    run.add_argument("--method", choices=[m.value for m in AcquireMethod], default="auto",
                     help="auto=공개 영상 다운로드, 안 되면 녹화 / download / record")
    run.add_argument("--end", choices=[e.value for e in EndDetection], default="auto")
    run.add_argument("--attempts", type=int, default=2)
    run.add_argument("--no-fullscreen", action="store_true")
    run.add_argument("--dry-run", action="store_true", help="목록 해석 결과만 출력")

    sub.add_parser("resume", help="마지막 배치의 남은 항목 이어서 실행")

    args = p.parse_args(argv)
    ctx = AppContext()

    if args.cmd == "policy":
        if args.action == "list":
            for row in ctx.db.recording_policies():
                dl = {None: "미확인", 0: "불가", 1: "허용"}[row["download_allowed"]]
                rec = "허용" if row["allowed"] else "불가"
                print(f"{row['domain']:36} 다운로드 {dl:4} 녹화 {rec:4} {row['confirmed_at']}  {row['note']}")
            return 0
        if not args.domain:
            p.error("domain 이 필요합니다")
        allowed = args.action.startswith("allow")
        if args.action.endswith("download"):
            ctx.db.set_site_policy(args.domain, download=allowed, note=args.note or None)
            what = "다운로드"
        else:
            ctx.db.set_site_policy(args.domain, record=allowed, note=args.note or None)
            what = "녹화"
        print(f"{args.domain}: {what} {'허용 확인' if allowed else '불가'} 로 기록했습니다")
        return 0

    if args.cmd == "obs-test":
        from lecture_manager.acquisition.obs_setup import describe, diagnose, install_command, DOWNLOAD_URL

        d = diagnose(ctx.settings.obs_host, ctx.make_recorder, ctx.settings.obs_path)
        print(describe(d))
        if not d.installed and d.local:
            print(f"\n다운로드: {DOWNLOAD_URL}" + (f"\n설치 명령: {install_command()}" if install_command() else ""))
        return 0 if d.connected else 1

    if args.cmd == "resume":
        batch_id = ctx.db.latest_batch_id()
        if batch_id is None:
            print("배치가 없습니다")
            return 1
        return _run_batch(ctx, batch_id)

    # run
    result = parse_url_list(args.url_file.read_text(encoding="utf-8-sig"))
    for e in result.errors:
        print(f"[오류] {e}")
    for d in result.duplicates:
        print(f"[중복 제외] {d}")
    for i, item in enumerate(result.items, 1):
        flags = ("다운로드" if ctx.db.is_download_allowed(item.url) else "") + \
                ("+녹화" if ctx.db.is_recording_allowed(item.url) else "")
        print(f"{i:3}. [{flags.strip('+') or '허용 미확인(CC 영상만 다운로드)'}]  {item.url}  {item.title}")
    if not result.items:
        return 1
    if args.dry_run:
        return 0
    project = ctx.db.ensure_project(args.project, str(ctx.settings.root_path))
    opts = BatchOptions(gap_seconds=args.gap, end_detection=EndDetection(args.end),
                        method=AcquireMethod(args.method),
                        max_attempts=args.attempts, fullscreen=not args.no_fullscreen)
    batch_id = ctx.db.create_batch(project.id, args.url_file.stem, opts)
    ctx.db.add_batch_items(batch_id, result.items, course=args.course)
    return _run_batch(ctx, batch_id)


if __name__ == "__main__":
    sys.exit(main())

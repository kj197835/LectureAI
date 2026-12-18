"""python -m lecture_manager  → 연속 녹화 화면 실행."""

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from lecture_manager.app_context import AppContext
    from lecture_manager.ui.batch_recording_window import BatchRecordingWindow

    app = QApplication(sys.argv)
    win = BatchRecordingWindow(AppContext())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

"""python -m lecture_manager  → 연속 녹화 화면 실행."""

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from lecture_manager.app_context import AppContext
    from lecture_manager.ui.batch_recording_window import BatchRecordingWindow
    from lecture_manager.ui.sunset import application_icon, apply_theme

    if sys.platform == "win32":
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("com.lecturemanager.app")
    app = QApplication(sys.argv)
    app.setApplicationName("LectureAI")
    app.setWindowIcon(application_icon())
    apply_theme(app)
    win = BatchRecordingWindow(AppContext())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

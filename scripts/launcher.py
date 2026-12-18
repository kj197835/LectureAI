"""PyInstaller 진입점: 패키지 밖에서 lecture_manager UI를 실행한다."""

import sys

from lecture_manager.__main__ import main

if __name__ == "__main__":
    sys.exit(main())

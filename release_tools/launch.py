"""Frozen entry point. Import the old profile before loading role data."""
from pathlib import Path
import sqlite3
import sys

from profile_paths import DATA, LEGACY_MARKER, import_legacy_profile


def launch():
    try:
        if len(sys.argv) > 1 and sys.argv[1] == '--import-legacy':
            if len(sys.argv) != 3 or DATA.exists():
                raise ValueError('仅可向尚未初始化的用户目录导入旧版数据。')
            source = Path(sys.argv[2])
            import_legacy_profile(source, DATA)
            del sys.argv[1:]
        elif not DATA.exists() and LEGACY_MARKER.is_file():
            source = Path(LEGACY_MARKER.read_text(encoding='utf-8').strip())
            if (source / 'data').is_dir():
                import_legacy_profile(source, DATA)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        from PySide6.QtWidgets import QApplication, QMessageBox
        application = QApplication([])
        QMessageBox.critical(None, 'VoiceChat 数据导入失败', str(error))
        return 1
    from app import main
    return main()


if __name__ == '__main__':
    sys.exit(launch())

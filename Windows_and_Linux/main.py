import logging
import logging.handlers
import os
import sys
import tempfile

import capture_diagnostics
from WritingToolApp import WritingToolApp

LOG_FORMAT = '%(asctime)s - %(levelname)s - %(message)s'


def setup_logging():
    """
    Log to the console and to `WritingTools.log`. The Windows build is
    packaged with `--windowed`, so without the file every log line is lost and
    a failure on a user's machine (e.g. "Please select text..." in Outlook)
    leaves nothing to diagnose. The file sits next to config.json and falls
    back to the temp folder if that folder isn't writable. Rotated at 1 MB,
    one backup kept. Selected text and AI responses are never logged, only
    their lengths.
    """
    logging.basicConfig(level=logging.DEBUG, format=LOG_FORMAT)
    for folder in (os.path.dirname(os.path.abspath(sys.argv[0])), tempfile.gettempdir()):
        path = os.path.join(folder, 'WritingTools.log')
        try:
            handler = logging.handlers.RotatingFileHandler(
                path, maxBytes=1_000_000, backupCount=1, encoding='utf-8')
        except OSError:
            continue
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        logging.getLogger().addHandler(handler)
        capture_diagnostics.log_path = path
        logging.info(f'Logging to {path}')
        return


def main():
    """
    The main entry point of the application.
    """
    setup_logging()
    app = WritingToolApp(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    sys.exit(app.exec())


if __name__ == '__main__':
    main()

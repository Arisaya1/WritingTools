import logging
import logging.handlers
import os
import sys
import tempfile
import threading

LOG_FORMAT = '%(asctime)s - %(levelname)s - %(threadName)s - %(name)s - %(message)s'
LOG_FILE_NAME = 'writingtools.log'


def _open_log_file_handler():
    """
    Create a rotating log file handler next to the executable (where config.json lives).
    Falls back to the system temp folder if the app folder is not writable.
    """
    candidates = [
        os.path.dirname(os.path.abspath(sys.argv[0])),
        tempfile.gettempdir(),
    ]
    for folder in candidates:
        path = os.path.join(folder, LOG_FILE_NAME)
        try:
            handler = logging.handlers.RotatingFileHandler(
                path, maxBytes=2 * 1024 * 1024, backupCount=2, encoding='utf-8'
            )
            return handler, path
        except OSError:
            continue
    return None, None


def setup_logging():
    """
    Log to a file (always) and to the console (when one exists).
    The packaged app is built --windowed, so it has no console; the log file is the
    only way to see what it is doing.
    """
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    formatter = logging.Formatter(LOG_FORMAT)

    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(formatter)
        root.addHandler(console)

    file_handler, log_path = _open_log_file_handler()
    if file_handler is not None:
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    # A windowed app dies silently on an unhandled exception: record it first.
    def log_uncaught(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logging.critical('Uncaught exception', exc_info=(exc_type, exc_value, exc_tb))

    def log_uncaught_thread(args):
        logging.critical(
            f'Uncaught exception in thread {args.thread.name if args.thread else "?"}',
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = log_uncaught
    threading.excepthook = log_uncaught_thread

    logging.info('=' * 60)
    logging.info(f'Writing Tools starting (python {sys.version.split()[0]}, platform {sys.platform}, '
                 f'frozen={getattr(sys, "frozen", False)})')
    logging.info(f'Log file: {log_path or "unavailable"}')


setup_logging()

from WritingToolApp import WritingToolApp  # noqa: E402  (imported after logging is configured)


def main():
    """
    The main entry point of the application.
    """
    app = WritingToolApp(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    sys.exit(app.exec())


if __name__ == '__main__':
    main()

"""PHP's "Alert admins on SQL errors": every database error that is logged with its exception (requests and jobs) goes
to the system log and, when the setting is on, to the admin by e-mail. Loaded by the logging settings, before the apps."""

import logging
import threading
import time
import traceback

from django.db import Error as DatabaseError

REPEAT_AFTER = 600  # one mail per distinct error in this many seconds, so a broken table does not flood the admin
_busy = threading.local()
_mailed: dict[str, float] = {}


class DatabaseErrorHandler(logging.Handler):
    def emit(self, record):
        exc = record.exc_info[1] if record.exc_info else None
        if not isinstance(exc, DatabaseError) or getattr(_busy, "on", False):
            return
        _busy.on = True
        try:
            _report(exc, record.getMessage())
        except Exception:  # noqa: BLE001 - reporting must never raise into the code that logged
            logging.getLogger("errorlog").warning("could not report a database error", exc_info=True)
        finally:
            _busy.on = False


def _report(exc: BaseException, where: str) -> None:
    from . import security, syslog

    now, key = time.monotonic(), f"{type(exc).__name__}: {exc}"[:200]
    fresh = now - _mailed.get(key, -REPEAT_AFTER) >= REPEAT_AFTER
    wanted = fresh and security.setting("send_sql_errors", "1") not in ("0", "")
    if wanted:
        if len(_mailed) > 200:
            _mailed.clear()
        _mailed[key] = now
    syslog.write("Error", "DB Error", f"{where}\n\n{''.join(traceback.format_exception(exc))}", alert=wanted)

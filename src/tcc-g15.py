# ... existing code ...
import sys
import os
import tempfile
from GUI.AppGUI import runApp, errorExit
# from pyuac import main_requires_admin

_LOCK_FD: int | None = None
_LOCK_PATH: str | None = None


def _getLockFilePath() -> str:
    """Compute platform-specific single-instance lock file path in temp directory."""
    basename = (
        os.path.splitext(os.path.abspath(sys.argv[0]))[0]
            .replace("/", "-").replace(":", "").replace("\\", "-")
            + ".lock"
    )
    return os.path.normpath(os.path.join(tempfile.gettempdir(), basename))


def createAppLockFile() -> bool:
    """Acquire an exclusive lock file; clean up stale lock files left by dead PIDs."""
    global _LOCK_FD, _LOCK_PATH
    lockfile = _getLockFilePath()
    _LOCK_PATH = lockfile

    # Check if an existing lock file belongs to a dead process or is stale
    if os.path.exists(lockfile):
        try:
            with open(lockfile, "r", encoding="utf-8") as f:
                rawPid = f.read().strip()
            if rawPid.isdigit():
                pid = int(rawPid)
                if pid > 0 and pid != os.getpid():
                    try:
                        import psutil  # type: ignore
                        if not psutil.pid_exists(pid):
                            os.unlink(lockfile)
                    except Exception:
                        pass
            else:
                os.unlink(lockfile)
        except Exception:
            pass

    try:
        fd = os.open(lockfile, os.O_CREAT | os.O_EXCL | os.O_RDWR)
    except FileExistsError:
        return False
    except Exception:
        return False

    _LOCK_FD = fd
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.fsync(fd)
    except Exception:
        pass
    return True


def releaseAppLockFile() -> None:
    """Close and remove the single-instance lock file on exit."""
    global _LOCK_FD, _LOCK_PATH
    if _LOCK_FD is not None:
        try:
            os.close(_LOCK_FD)
        except Exception:
            pass
        _LOCK_FD = None
    if _LOCK_PATH and os.path.exists(_LOCK_PATH):
        try:
            os.unlink(_LOCK_PATH)
        except Exception:
            pass
    _LOCK_PATH = None


# @main_requires_admin
def main():
    if not createAppLockFile():
        errorExit("Another instance of this app is already running")
        return 1
    startMinimized = "--minimized" in sys.argv
    try:
        return runApp(startMinimized)
    finally:
        releaseAppLockFile()


if __name__ == "__main__":
    print("Starting")
    exitCode = 1
    try:
        exitCode = main()
    finally:
        releaseAppLockFile()
    # Force-terminate any lingering non-daemon threads (e.g., WMI/COM/pynvml) so Python exits cleanly
    os._exit(int(exitCode if isinstance(exitCode, int) else 0))
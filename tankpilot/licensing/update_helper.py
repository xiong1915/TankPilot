"""Detached, windowless atomic directory swapper and 15s healthcheck rollback helper.

Never modifies %APPDATA%\\TankPilot or %LOCALAPPDATA%\\TankPilot\\data.
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil

DEFAULT_HEALTH_TIMEOUT_SECONDS = 15.0
DEFAULT_PARENT_EXIT_TIMEOUT_SECONDS = 20.0


def _setup_helper_logger(log_file: Path | None) -> logging.Logger:
    logger = logging.getLogger("tankpilot.update_helper")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(str(log_file), encoding="utf-8")
        fh.setFormatter(formatter)
        logger.addHandler(fh)
    else:
        sh = logging.StreamHandler()
        sh.setFormatter(formatter)
        logger.addHandler(sh)
    return logger


def _wait_for_parent_exit(
    parent_pid: int,
    timeout_seconds: float,
    logger: logging.Logger,
) -> bool:
    if parent_pid <= 0 or parent_pid == os.getpid():
        return True
    try:
        proc = psutil.Process(parent_pid)
    except psutil.NoSuchProcess:
        return True

    logger.info("Waiting for parent PID %s to exit (timeout=%.1fs)", parent_pid, timeout_seconds)
    try:
        proc.wait(timeout=timeout_seconds)
        time.sleep(0.15)
        return True
    except psutil.TimeoutExpired:
        logger.error("Parent PID %s did not exit within %.1fs", parent_pid, timeout_seconds)
        return False
    except psutil.NoSuchProcess:
        time.sleep(0.15)
        return True


def _rmtree_with_retry(path: Path, retries: int = 8, delay: float = 0.25) -> None:
    if not path.exists():
        return
    last_exc: Exception | None = None
    for _ in range(retries):
        try:
            shutil.rmtree(path)
            return
        except OSError as exc:
            last_exc = exc
            time.sleep(delay)
    if path.exists() and last_exc is not None:
        raise last_exc


def _move_with_retry(src: Path, dst: Path, retries: int = 8, delay: float = 0.25) -> None:
    last_exc: Exception | None = None
    for _ in range(retries):
        try:
            shutil.move(str(src), str(dst))
            return
        except OSError as exc:
            last_exc = exc
            time.sleep(delay)
    if last_exc is not None:
        raise last_exc


def _rollback_install(
    install_dir: Path,
    backup_dir: Path,
    logger: logging.Logger,
) -> bool:
    logger.warning("Initiating automatic rollback from %s to %s", backup_dir, install_dir)
    try:
        if install_dir.exists():
            _rmtree_with_retry(install_dir)
        if backup_dir.exists():
            _move_with_retry(backup_dir, install_dir)
            logger.info("Automatic rollback succeeded; previous version restored at %s", install_dir)
            return True
        logger.error("Rollback backup directory missing: %s", backup_dir)
        return False
    except Exception as exc:
        logger.exception("Automatic rollback failed: %s", exc)
        return False


def execute_update_swap(
    *,
    parent_pid: int,
    install_dir: Path,
    staged_dir: Path,
    backup_dir: Path,
    target_exe: Path,
    new_version: str,
    health_file: Path,
    health_timeout_seconds: float = DEFAULT_HEALTH_TIMEOUT_SECONDS,
    parent_exit_timeout_seconds: float = DEFAULT_PARENT_EXIT_TIMEOUT_SECONDS,
    log_file: Path | None = None,
) -> int:
    """Perform atomic swap, launch post-update check, and rollback on timeout/failure."""
    install_dir = Path(install_dir).resolve()
    staged_dir = Path(staged_dir).resolve()
    backup_dir = Path(backup_dir).resolve()
    target_exe = Path(target_exe).resolve()
    health_file = Path(health_file).resolve()
    if log_file is not None:
        log_file = Path(log_file).resolve()

    logger = _setup_helper_logger(log_file)
    try:
        if not staged_dir.exists():
            logger.error("Staged update directory does not exist: %s", staged_dir)
            return 2

        if not _wait_for_parent_exit(parent_pid, parent_exit_timeout_seconds, logger):
            return 3

        health_file.parent.mkdir(parents=True, exist_ok=True)
        if health_file.exists():
            health_file.unlink()

        if backup_dir.exists():
            _rmtree_with_retry(backup_dir)

        logger.info("Backing up %s -> %s", install_dir, backup_dir)
        _move_with_retry(install_dir, backup_dir)

        try:
            logger.info("Promoting staged update %s -> %s", staged_dir, install_dir)
            _move_with_retry(staged_dir, install_dir)
        except Exception as exc:
            logger.exception("Failed moving staged dir into install_dir: %s", exc)
            _rollback_install(install_dir, backup_dir, logger)
            return 4

        if not target_exe.exists():
            logger.error("Target executable missing after swap: %s", target_exe)
            _rollback_install(install_dir, backup_dir, logger)
            return 5

        if target_exe.suffix.lower() == ".py" and not getattr(sys, "frozen", False):
            cmd = [sys.executable, str(target_exe), "--post-update-check"]
        else:
            cmd = [str(target_exe), "--post-update-check"]

        child_env = os.environ.copy()
        child_env["TANKPILOT_UPDATE_HEALTH_FILE"] = str(health_file)
        child_env["TANKPILOT_POST_UPDATE_VERSION"] = new_version

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        logger.info("Launching post-update healthcheck: %s", cmd)
        proc = subprocess.Popen(
            cmd,
            cwd=str(install_dir),
            env=child_env,
            creationflags=creationflags,
            close_fds=True,
        )

        deadline = time.monotonic() + max(0.2, float(health_timeout_seconds))
        healthy = False
        while time.monotonic() < deadline:
            rc = proc.poll()
            health_ready = health_file.exists() and health_file.stat().st_size > 0
            if rc is not None:
                if rc == 0 and health_ready:
                    healthy = True
                else:
                    logger.error(
                        "New version exited early (rc=%s, health_ready=%s)", rc, health_ready
                    )
                break
            if health_ready:
                healthy = True
                break
            time.sleep(0.05)

        if healthy:
            logger.info(
                "Post-update healthcheck passed for %s (%s)",
                new_version,
                health_file,
            )
            return 0

        logger.error(
            "Post-update healthcheck failed/timed out after %.1fs for %s",
            health_timeout_seconds,
            new_version,
        )
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

        _rollback_install(install_dir, backup_dir, logger)
        return 1
    finally:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TankPilot detached update swap helper")
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--install-dir", type=Path, required=True)
    parser.add_argument("--staged-dir", type=Path, required=True)
    parser.add_argument("--backup-dir", type=Path, required=True)
    parser.add_argument("--target-exe", type=Path, required=True)
    parser.add_argument("--new-version", type=str, required=True)
    parser.add_argument("--health-file", type=Path, required=True)
    parser.add_argument("--health-timeout", type=float, default=DEFAULT_HEALTH_TIMEOUT_SECONDS)
    parser.add_argument(
        "--parent-exit-timeout",
        type=float,
        default=DEFAULT_PARENT_EXIT_TIMEOUT_SECONDS,
    )
    parser.add_argument("--log-file", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return execute_update_swap(
        parent_pid=args.parent_pid,
        install_dir=args.install_dir,
        staged_dir=args.staged_dir,
        backup_dir=args.backup_dir,
        target_exe=args.target_exe,
        new_version=args.new_version,
        health_file=args.health_file,
        health_timeout_seconds=args.health_timeout,
        parent_exit_timeout_seconds=args.parent_exit_timeout,
        log_file=args.log_file,
    )


if __name__ == "__main__":
    raise SystemExit(main())

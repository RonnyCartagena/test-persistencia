"""Gestión de bloqueos atómicos para la promoción automática de un hijo a Monitor."""
from __future__ import annotations

import os
from pathlib import Path

import psutil

from log_config import get_logger

log = get_logger("promotion")


def clean_stale_lock(filepath: str | Path) -> None:
    """Elimina el lock si el proceso que lo creó ya no está vivo (stale lock)."""
    path = Path(filepath)
    if not path.exists():
        return
    try:
        pid_str = path.read_text(encoding="utf-8").strip()
        if not pid_str:
            path.unlink(missing_ok=True)
            return
        pid = int(pid_str)
        if not psutil.pid_exists(pid):
            path.unlink(missing_ok=True)
            log.info(f"Stale lock eliminado (PID muerto {pid}): {path}")
    except Exception:
        path.unlink(missing_ok=True)


def acquire_promotion_lock(filepath: str | Path) -> bool:
    """Intenta adquirir el candado de promoción de forma atómica.

    Devuelve True si este proceso ganó la carrera; False si otro hijo ya la ganó.
    """
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Limpiar antes por si un Monitor promovido previamente también murió abruptamente
    clean_stale_lock(path)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode("utf-8"))
        finally:
            os.close(fd)
        return True
    except FileExistsError:
        return False


def release_promotion_lock(filepath: str | Path, only_if_owner: bool = True) -> None:
    """Libera el candado al finalizar correctamente."""
    path = Path(filepath)
    if not path.exists():
        return
    try:
        if only_if_owner:
            pid_str = path.read_text(encoding="utf-8").strip()
            if pid_str and int(pid_str) != os.getpid():
                return
        path.unlink(missing_ok=True)
        log.info(f"Lock de promoción liberado: {path}")
    except Exception:
        pass
"""Persistencia atómica de estado (checkpoints) del agente Monitor."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from log_config import get_logger

log = get_logger("checkpoint")


def save_checkpoint(state_dict: dict[str, Any], filepath: str | Path) -> None:
    """Guarda el estado en JSON de forma atómica para evitar corrupción."""
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = Path(f"{path}.tmp")

    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state_dict, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception as exc:
        log.error(f"No se pudo guardar el checkpoint en {path}: {exc}")
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def load_checkpoint(filepath: str | Path) -> dict[str, Any] | None:
    """Carga el estado desde disco. Devuelve None si no existe o está corrupto."""
    path = Path(filepath)
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        log.error(f"No se pudo cargar el checkpoint {path}: {exc}")
        return None


def clear_checkpoint(filepath: str | Path) -> None:
    """Elimina el checkpoint cuando la corrida finaliza correctamente."""
    path = Path(filepath)
    try:
        if path.exists():
            path.unlink()
            log.info(f"Checkpoint eliminado tras finalizar: {path}")
    except Exception as exc:
        log.warning(f"No se pudo eliminar el checkpoint {path}: {exc}")
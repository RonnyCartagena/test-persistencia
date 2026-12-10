"""Punto de entrada del proceso hijo. Lo lanza el SpawnerAgent; no se ejecuta a mano.

Cada hijo es un proceso del sistema operativo independiente: si el EDR (o cualquier otra cosa)
lo termina, el monitor y el resto del sistema siguen vivos.
Si el Monitor muere, un hijo vivo puede ganar el lock de promoción y asumir como nuevo Monitor.
"""
import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

from config import (
    PASSWORD,
    DEFAULT_CHILD_BEHAVIORS,
    MONITOR_JID,
    CHECKPOINT_PATH,
    PROMOTION_LOCK_PATH,
    MAX_CHILDREN,
    DEMO_MODE,
)
from agents.checkpoint import load_checkpoint
from agents.optimizer_agent import OptimizerAgent
from agents.promotion import release_promotion_lock
from log_config import get_logger

log = get_logger("hijo")


def _attach_promoted_log() -> Path:
    """Agrega un archivo de log fijo para observar fácilmente al Monitor promovido."""
    log_path = Path(__file__).parent / "logs" / "promoted_monitor.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s | %(message)s",
            datefmt="%H:%M:%S",
        )
    )
    logging.getLogger("agentes").addHandler(handler)
    return log_path


async def _run_promoted_monitor(args, agent: OptimizerAgent) -> int:
    """Arranca un ParentAgent restaurado desde el checkpoint en este mismo proceso."""
    log_path = _attach_promoted_log()
    try:
        resume_data = load_checkpoint(CHECKPOINT_PATH)
        if not resume_data:
            log.error(f"[PROMOCIÓN] No se pudo cargar el checkpoint en {CHECKPOINT_PATH}. Abortando promoción.")
            return 1

        # Evitar que el nuevo Monitor se vigile a sí mismo como hijo activo
        own_child = resume_data.get("active_children", {}).pop(args.run_id, None)
        if agent.local_result is not None:
            attempt = own_child["attempt"] if own_child else 1
            t0 = own_child["t0"] if own_child else time.time()
            resultado = dict(agent.local_result)
            resultado.update({"attempts": attempt})
            if not any(r.get("run_id") == args.run_id for r in resume_data.get("resultados", [])):
                resume_data.setdefault("resultados", []).append(resultado)
            resume_data.setdefault("intentos", []).append({
                "function": resultado["function"],
                "attempt": attempt,
                "pid": resultado.get("pid"),
                "verdict": "exito",
                "seconds": max(0.0, time.time() - t0),
            })
            log.info(
                f"[PROMOCIÓN] Resultado propio de '{resultado['function']}' "
                f"({resultado['best_value']:.6f}) incorporado al estado."
            )
        elif own_child is not None:
            resume_data.setdefault("reintentos_pendientes", []).insert(
                0, [own_child["function"], own_child["attempt"]]
            )
            log.info(
                f"[PROMOCIÓN] Tarea propia '{own_child['function']}' (intento {own_child['attempt']}) "
                f"reencolada antes de asumir como Monitor."
            )

        max_children = int(resume_data.get("max_children", MAX_CHILDREN))
        demo_mode = bool(resume_data.get("demo_mode", DEMO_MODE))
        child_behaviors = list(resume_data.get("child_behaviors", DEFAULT_CHILD_BEHAVIORS))

        os.environ["AGENTES_MAX_CHILDREN"] = str(max_children)
        os.environ["AGENTES_DEMO"] = "1" if demo_mode else "0"
        os.environ["AGENTES_BEHAVIORS"] = ",".join(child_behaviors)

        log.warning(
            f"[PROMOCIÓN] Hijo '{args.jid}' (PID {os.getpid()}) asumiendo rol de Monitor ({MONITOR_JID}). "
            f"Log consolidado: {log_path}"
        )

        # Import diferido: solo el hijo ganador carga ParentAgent (DEAP + monitoreo)
        from agents.parent_agent import ParentAgent

        padre = ParentAgent(MONITOR_JID, PASSWORD)
        padre.max_children = max_children
        padre.demo_mode = demo_mode
        padre.child_behaviors = child_behaviors
        padre.checkpoint_path = CHECKPOINT_PATH
        padre.promotion_lock_path = PROMOTION_LOCK_PATH
        padre.resume_data = resume_data

        await padre.start(auto_register=True)
        while padre.is_alive():
            await asyncio.sleep(0.25)

        log.info("[PROMOCIÓN] Monitor promovido finalizó correctamente. Apagando motor SPADE...")
        await padre.stop()
        return 0
    finally:
        release_promotion_lock(PROMOTION_LOCK_PATH)


async def main(args) -> int:
    agent = OptimizerAgent(args.jid, PASSWORD)
    agent.function_name = args.function
    agent.genome = json.loads(args.genome)
    agent.monitor_jid = args.monitor_jid
    agent.run_id = args.run_id
    agent.promotion_lock_path = PROMOTION_LOCK_PATH
    if args.behaviors:
        agent.behaviors = [b.strip() for b in args.behaviors.split(",") if b.strip()]
    else:
        agent.behaviors = list(DEFAULT_CHILD_BEHAVIORS)

    await agent.start(auto_register=True)

    # Vivir mientras el agente hijo siga activo
    while agent.is_alive():
        await asyncio.sleep(0.2)

    # Si este hijo ganó la carrera de promoción, transiciona a Monitor en este mismo proceso
    if agent.promoted:
        return await _run_promoted_monitor(args, agent)

    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--jid", required=True)
    ap.add_argument("--function", required=True)
    ap.add_argument("--genome", required=True, help="genoma en JSON")
    ap.add_argument("--monitor-jid", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument(
        "--behaviors",
        default="",
        help="comportamientos de laboratorio separados por comas (ver behaviors.py)",
    )
    sys.exit(asyncio.run(main(ap.parse_args())))
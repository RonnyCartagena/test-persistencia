"""Punto de entrada del sistema multi-agente.

Banderas CLI:
  --children N           Número máximo de hijos concurrentes (default: 1, o AGENTES_MAX_CHILDREN).
  --demo                 Activa el modo demo (permite/espera el uso del inyector de fallos).
  --behaviors            Lista separada por comas de comportamientos de laboratorio (ver behaviors.py).
  --resume               Reanuda la ejecución desde runtime/parent_checkpoint.json si existe.
  --kill-parent-after S  (Pruebas) Mata el proceso del Monitor abruptamente tras S segundos.
"""
import argparse
import asyncio
import os
import time

from config import (
    PASSWORD,
    MAX_CHILDREN,
    DEMO_MODE,
    DEFAULT_CHILD_BEHAVIORS,
    MONITOR_JID,
    CHECKPOINT_PATH,
    PROMOTION_LOCK_PATH,
)
from log_config import get_logger
from agents.checkpoint import load_checkpoint
from agents.promotion import clean_stale_lock, release_promotion_lock
from agents.parent_agent import ParentAgent

log = get_logger("main")


def parse_args():
    ap = argparse.ArgumentParser(
        description="Sistema multi-agente con algoritmos genéticos (DEAP) y supervisión de hijos."
    )
    ap.add_argument(
        "--children",
        type=int,
        default=None,
        metavar="N",
        help=f"Número máximo de hijos concurrentes (default: {MAX_CHILDREN}). "
             "Con N>1 el monitor puede tener varios procesos hijo activos a la vez.",
    )
    ap.add_argument(
        "--demo",
        action="store_true",
        default=None,
        help="Modo demo: se asume el uso del inyector de fallos (tools/fault_injector.py). "
             "Sin esta bandera se trabaja contra el entorno real (EDR u otro).",
    )
    ap.add_argument(
        "--behaviors",
        type=str,
        default=None,
        help="Comportamientos de laboratorio para los hijos, separados por comas "
             "(ej: low_profile,lab_artifact,heartbeat). Ver behaviors.py.",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Reanuda el estado del Monitor desde el último checkpoint guardado.",
    )
    ap.add_argument(
        "--kill-parent-after",
        type=float,
        default=None,
        metavar="SEG",
        help="Solo pruebas: simula caída abrupta del Monitor tras SEG segundos (os._exit).",
    )
    return ap.parse_args()


async def main():
    args = parse_args()
    clean_stale_lock(PROMOTION_LOCK_PATH)

    resume_data = None
    if args.resume:
        resume_data = load_checkpoint(CHECKPOINT_PATH)
        if resume_data:
            log.info(f"Checkpoint encontrado en {CHECKPOINT_PATH}. Se reanudará la ejecución.")
        else:
            log.warning(f"No se encontró checkpoint válido en {CHECKPOINT_PATH}. Iniciando desde cero.")

    # Resolver configuración efectiva (CLI > checkpoint > env/default de config)
    if args.children is not None:
        max_children = args.children
    elif resume_data and "max_children" in resume_data:
        max_children = int(resume_data["max_children"])
    else:
        max_children = MAX_CHILDREN

    if args.demo is not None:
        demo = args.demo
    elif resume_data and "demo_mode" in resume_data:
        demo = bool(resume_data["demo_mode"])
    else:
        demo = DEMO_MODE

    if args.behaviors is not None:
        behaviors = [b.strip() for b in args.behaviors.split(",") if b.strip()]
    elif resume_data and "child_behaviors" in resume_data:
        behaviors = list(resume_data["child_behaviors"])
    else:
        behaviors = list(DEFAULT_CHILD_BEHAVIORS)

    # Propagar a variables de entorno para que los subprocesos hijo las lean
    os.environ["AGENTES_MAX_CHILDREN"] = str(max_children)
    os.environ["AGENTES_DEMO"] = "1" if demo else "0"
    os.environ["AGENTES_BEHAVIORS"] = ",".join(behaviors)

    log.info("Iniciando Sistema Multi-Agente v2 (DEAP)...")
    log.info(f"  monitor_jid  = {MONITOR_JID}")
    log.info(f"  max_children = {max_children}")
    log.info(f"  demo_mode    = {demo}  ({'inyector de fallos permitido' if demo else 'entorno real / EDR'})")
    log.info(f"  behaviors    = {behaviors or '(ninguno)'}")
    log.info(f"  checkpoint   = {CHECKPOINT_PATH}")

    if demo:
        log.info("  [demo] Recuerda lanzar el inyector en otra terminal si quieres simular muertes/cuelgues:")
        log.info("         python tools/fault_injector.py --kill sphere:1 --duration 90")
    else:
        log.info("  [real] No se usará el inyector. La supervivencia depende del entorno real (EDR, etc.).")

    padre = ParentAgent(MONITOR_JID, PASSWORD)
    padre.max_children = max_children
    padre.demo_mode = demo
    padre.child_behaviors = behaviors
    padre.checkpoint_path = CHECKPOINT_PATH
    padre.promotion_lock_path = PROMOTION_LOCK_PATH
    padre.resume_data = resume_data

    await padre.start(auto_register=True)

    t_start = time.time()
    # Mantener el script vivo mientras el padre siga activo
    while padre.is_alive():
        if args.kill_parent_after is not None and (time.time() - t_start) >= args.kill_parent_after:
            log.warning(f"[TEST] Simulando caída abrupta del Monitor a los {args.kill_parent_after} s (os._exit)...")
            os._exit(1)
        try:
            await asyncio.sleep(0.25)
        except KeyboardInterrupt:
            break

    log.info("Apagando motor SPADE...")
    await padre.stop()
    release_promotion_lock(PROMOTION_LOCK_PATH)


if __name__ == "__main__":
    # SPADE requiere que se ejecute el loop asíncrono
    asyncio.run(main())
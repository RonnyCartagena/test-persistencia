import asyncio
import json
import time
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, FSMBehaviour
from spade.message import Message
from spade.template import Template

from config import (
    STATE_IDLE,
    STATE_MONITORING,
    FUNCTIONS_TO_OPTIMIZE,
    STATE_SPAWNING,
    METRICS_ENABLED,
    CHECKPOINT_PATH,
    PROMOTION_LOCK_PATH,
)
from agents.checkpoint import save_checkpoint
from agents.states import IdleState, MonitoringState, SpawningState
from log_config import get_logger
from monitoring import ResourceMonitorBehaviour

log = get_logger("monitor")


class ParentHealthBehaviour(CyclicBehaviour):
    """Responde pings de salud de los hijos en paralelo al FSM."""

    async def run(self):
        msg = await self.receive(timeout=1.0)
        if not msg:
            return
        try:
            body = json.loads(msg.body)
        except (json.JSONDecodeError, TypeError):
            return
        if body.get("type") == "parent_ping":
            reply = Message(to=str(msg.sender).split("/")[0])
            reply.set_metadata("performative", "inform")
            reply.set_metadata("protocol", "health")
            reply.body = json.dumps({"type": "parent_alive", "ts": time.time()})
            await self.send(reply)


# ==========================================
# AGENTE MONITOR (Orquestador FSM)
# ==========================================
class ParentAgent(Agent):
    def checkpoint_state(self) -> dict:
        """Construye una instantánea serializable de la memoria del Monitor."""
        return {
            "saved_at": time.time(),
            "run_started_at": self.run_started_at,
            "funciones_pendientes": list(self.funciones_pendientes),
            "reintentos_pendientes": [list(item) for item in self.reintentos_pendientes],
            "active_children": self.active_children,
            "resultados": list(self.resultados),
            "intentos": list(self.intentos),
            "spawners_creados": self.spawners_creados,
            "max_children": self.max_children,
            "demo_mode": self.demo_mode,
            "child_behaviors": list(self.child_behaviors),
        }

    def save_state(self) -> None:
        """Persiste el estado actual en disco de forma atómica."""
        save_checkpoint(self.checkpoint_state(), self.checkpoint_path)

    async def setup(self):
        # Valores por defecto (main.py o child_main.py pueden sobrescribirlos antes de start)
        if not hasattr(self, "max_children"):
            self.max_children = 1
        if not hasattr(self, "demo_mode"):
            self.demo_mode = False
        if not hasattr(self, "child_behaviors"):
            self.child_behaviors = []
        if not hasattr(self, "checkpoint_path"):
            self.checkpoint_path = CHECKPOINT_PATH
        if not hasattr(self, "promotion_lock_path"):
            self.promotion_lock_path = PROMOTION_LOCK_PATH

        resume_data = getattr(self, "resume_data", None)
        if resume_data:
            self.run_started_at = float(resume_data.get("run_started_at", time.time()))
            self.funciones_pendientes = list(resume_data.get("funciones_pendientes", []))
            self.reintentos_pendientes = [
                (fn, int(attempt)) for fn, attempt in resume_data.get("reintentos_pendientes", [])
            ]
            self.active_children = dict(resume_data.get("active_children", {}))
            self.resultados = list(resume_data.get("resultados", []))
            self.intentos = list(resume_data.get("intentos", []))
            self.spawners_creados = int(resume_data.get("spawners_creados", 0))
            log.info(
                f"[RESUME] Estado restaurado desde {self.checkpoint_path}: "
                f"{len(self.resultados)} resultado(s), {len(self.active_children)} hijo(s) activo(s), "
                f"{len(self.reintentos_pendientes)} reintento(s), {len(self.funciones_pendientes)} pendiente(s)."
            )
        else:
            # Variables internas de la "memoria" del agente
            self.run_started_at = time.time()
            self.funciones_pendientes = list(FUNCTIONS_TO_OPTIMIZE)
            self.resultados = []
            self.spawners_creados = 0
            self.active_children = {}  # run_id -> info del hijo (soporte multi-hijo)
            self.reintentos_pendientes = []
            self.intentos = []  # historial de intentos: función, pid, veredicto y duración

        self.fase = ""  # fase actual del FSM, la lee el monitoreo de recursos
        self.recorder = None
        # Se activa cuando el monitoreo de contadores ya está muestreando
        self.metrics_ready = asyncio.Event()
        if not METRICS_ENABLED:
            self.metrics_ready.set()

        # Guardar checkpoint inicial para reflejar el arranque o la reanudación
        self.save_state()

        # Máquina de Estados
        fsm = FSMBehaviour()

        # Registrar los estados
        fsm.add_state(name=STATE_IDLE, state=IdleState(), initial=True)
        fsm.add_state(name=STATE_MONITORING, state=MonitoringState())
        fsm.add_state(name=STATE_SPAWNING, state=SpawningState())

        # Registrar las transiciones válidas
        fsm.add_transition(source=STATE_IDLE, dest=STATE_SPAWNING)
        fsm.add_transition(source=STATE_SPAWNING, dest=STATE_MONITORING)
        fsm.add_transition(source=STATE_MONITORING, dest=STATE_IDLE)
        fsm.add_transition(source=STATE_MONITORING, dest=STATE_SPAWNING)  # reintento o más trabajo
        fsm.add_transition(source=STATE_SPAWNING, dest=STATE_IDLE)       # sin más trabajo

        self.add_behaviour(fsm)

        # Respuesta a pings de salud de los hijos (solo mensajes con protocol="health")
        health_tpl = Template()
        health_tpl.set_metadata("protocol", "health")
        self.add_behaviour(ParentHealthBehaviour(), health_tpl)

        # Monitoreo de recursos en paralelo al FSM
        if METRICS_ENABLED:
            self.add_behaviour(ResourceMonitorBehaviour())
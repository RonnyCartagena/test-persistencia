import asyncio
import json
import os
import random
import time

import psutil
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, OneShotBehaviour
from spade.message import Message
from spade.template import Template

from config import (
    PROMOTION_ENABLED,
    PROMOTION_LOCK_PATH,
    PARENT_PING_INTERVAL,
    PARENT_TIMEOUT,
    PROMOTION_JITTER_MAX,
)
from agents.promotion import acquire_promotion_lock
from functions import FUNCTIONS
from behaviors import run_behaviors
from log_config import get_logger

log = get_logger("hijo")


# ==========================================
# AGENTE HIJO (corre en su propio proceso: avisa su PID, valida su genoma,
# reporta y vigila al Monitor por si necesita promoverse)
# ==========================================
class OptimizerAgent(Agent):
    class ValidateBehaviour(OneShotBehaviour):
        async def _inform(self, body: dict):
            msg = Message(to=self.agent.monitor_jid)
            msg.set_metadata("performative", "inform")
            msg.body = json.dumps({"run_id": self.agent.run_id, **body})
            await self.send(msg)

        async def run(self):
            fn = FUNCTIONS[self.agent.function_name]
            genome = self.agent.genome
            behaviors = getattr(self.agent, "behaviors", []) or []

            # 1. Avisar al monitor de este proceso: el monitor lo vigilará por PID.
            proc = psutil.Process(os.getpid())
            await self._inform({
                "type": "started",
                "pid": proc.pid,
                "create_time": proc.create_time(),
                "function": fn.name,
            })
            log.info(
                f"[{self.agent.name}] Proceso {proc.pid} iniciado. Validando genoma "
                f"{[round(g, 4) for g in genome]} en '{fn.name}'..."
            )

            # 2. Capa de comportamientos en hilo separado para no bloquear el watchdog asyncio
            ctx = {
                "run_id": self.agent.run_id,
                "function": fn.name,
                "genome": genome,
                "pid": proc.pid,
            }
            ok = await asyncio.to_thread(run_behaviors, behaviors, ctx)
            if self.agent.promoted:
                return
            if not ok:
                log.warning(f"[{self.agent.name}] Un comportamiento abortó; no se envía resultado.")
                await self.agent.stop()
                return

            # 3. Validar y guardar resultado local (útil si este mismo hijo llega a promoverse)
            valor = fn.func(genome)
            result_payload = {
                "type": "result",
                "function": fn.name,
                "goal": fn.goal,
                "best_solution": genome,
                "best_value": valor,
                "known_optimum": fn.known_optimum,
            }
            self.agent.local_result = {
                "run_id": self.agent.run_id,
                "pid": proc.pid,
                **result_payload,
            }
            log.info(
                f"[{self.agent.name}] f(genoma) = {valor:.6f} (óptimo conocido {fn.known_optimum}). "
                f"Enviando resultado al monitor y esperando ACK..."
            )

            # 4. Reintentar entrega hasta recibir result_ack o asumir promoción
            while not self.agent.promoted and not self.agent.result_acked.is_set():
                await self._inform(result_payload)
                try:
                    await asyncio.wait_for(self.agent.result_acked.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    if not self.agent.promoted:
                        log.warning(f"[{self.agent.name}] Sin result_ack del Monitor; reintentando envío...")

            # 5. Si recibimos confirmación del Monitor, terminamos normalmente
            if not self.agent.promoted:
                await self.agent.stop()

    class ParentWatchdogBehaviour(CyclicBehaviour):
        async def on_start(self):
            self._last_ping_sent = 0.0

        async def _send_ping(self):
            ping = Message(to=self.agent.monitor_jid)
            ping.set_metadata("performative", "query-if")
            ping.set_metadata("protocol", "health")
            ping.body = json.dumps({"type": "parent_ping", "run_id": self.agent.run_id})
            await self.send(ping)

        async def _drain_health_messages(self, timeout: float = 0.5) -> bool:
            """Lee mensajes del canal health. Devuelve True si llegó result_ack."""
            msg = await self.receive(timeout=timeout)
            while msg is not None:
                try:
                    body = json.loads(msg.body)
                except (json.JSONDecodeError, TypeError):
                    body = {}
                t = body.get("type")
                if t == "parent_alive":
                    self.agent.last_parent_seen = time.time()
                elif t == "result_ack" and body.get("run_id") == self.agent.run_id:
                    self.agent.last_parent_seen = time.time()
                    self.agent.result_acked.set()
                    return True
                msg = await self.receive(timeout=0.02)
            return False

        async def run(self):
            if self.agent.promoted or self.agent.result_acked.is_set():
                self.kill()
                return

            now = time.time()
            if (now - self._last_ping_sent) >= PARENT_PING_INTERVAL:
                await self._send_ping()
                self._last_ping_sent = now

            if await self._drain_health_messages(timeout=0.5):
                self.kill()
                return

            if not PROMOTION_ENABLED:
                return

            silence = time.time() - self.agent.last_parent_seen
            if silence >= PARENT_TIMEOUT:
                log.warning(
                    f"[{self.agent.name}] Monitor sin respuesta durante {silence:.1f}s. "
                    f"Iniciando protocolo de promoción..."
                )
                # Jitter aleatorio para desempatar si varios hijos detectan la caída a la vez
                jitter = random.uniform(0.0, PROMOTION_JITTER_MAX)
                await asyncio.sleep(jitter)

                # Comprobar si otro hijo ya promovió y respondió durante el jitter
                if await self._drain_health_messages(timeout=0.1):
                    self.kill()
                    return
                if (time.time() - self.agent.last_parent_seen) < PARENT_TIMEOUT:
                    log.info(f"[{self.agent.name}] El Monitor volvió a responder durante el jitter; se cancela promoción.")
                    return

                if acquire_promotion_lock(self.agent.promotion_lock_path):
                    log.warning(f"[{self.agent.name}] [PROMOCIÓN] Lock adquirido. ¡Este hijo asumirá como nuevo Monitor!")
                    self.agent.promoted = True
                    self.kill()
                    await self.agent.stop()
                    return
                else:
                    log.info(f"[{self.agent.name}] [PROMOCIÓN] Otro hijo ganó el lock. Esperando al nuevo Monitor...")
                    # Reiniciar ventana para dar tiempo al nuevo Monitor a conectarse
                    self.agent.last_parent_seen = time.time()

    async def setup(self):
        self.last_parent_seen = time.time()
        self.result_acked = asyncio.Event()
        self.promoted = False
        self.local_result = None
        if not hasattr(self, "promotion_lock_path"):
            self.promotion_lock_path = PROMOTION_LOCK_PATH

        self.add_behaviour(self.ValidateBehaviour())

        health_tpl = Template()
        health_tpl.set_metadata("protocol", "health")
        self.add_behaviour(self.ParentWatchdogBehaviour(), health_tpl)
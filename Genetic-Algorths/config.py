# Nombres de los estados del FSM del agente monitor
STATE_IDLE = "IDLE"
STATE_MONITORING = "MONITORING"
STATE_SPAWNING = "SPAWNING"

# Configuración del servidor XMPP local
XMPP_SERVER = "localhost"
PASSWORD = "password_segura_123"

# Funciones (functions.py) que el monitor mandará optimizar
FUNCTIONS_TO_OPTIMIZE = ["sphere", "rastrigin", "peaks"]

import os


def _env_float(name, default):
    """Permite sobrescribir un valor por variable de entorno (útil para pruebas de fallos)."""
    return float(os.environ.get(name, default))


def _env_int(name, default):
    return int(os.environ.get(name, default))


def _env_bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


# --- Supervisión de hijos (cada hijo es un proceso del sistema operativo independiente) ---
# Segundos que espera el monitor a que el hijo avise de su arranque (PID) antes de darlo por perdido
START_TIMEOUT = _env_float("AGENTES_START_TIMEOUT", 30)
# Segundos máximos que puede vivir un hijo sin entregar resultado antes de considerarlo colgado
CHILD_TIMEOUT = _env_float("AGENTES_CHILD_TIMEOUT", 60)
# Segundos de gracia tras detectar que el proceso del hijo ya no existe (el resultado podría ir en camino)
DEATH_GRACE = 2.0
# Cada cuántos segundos revisa el monitor el estado del proceso del hijo
POLL_INTERVAL = 0.5
# Intentos máximos por función (el primero cuenta; un hijo muerto o colgado se reintenta)
MAX_ATTEMPTS = _env_int("AGENTES_MAX_ATTEMPTS", 2)

# Número máximo de hijos concurrentes (se puede sobrescribir con --children en main.py)
MAX_CHILDREN = _env_int("AGENTES_MAX_CHILDREN", 1)

# Modo demo: cuando True se espera/permite el uso del inyector de fallos.
# En modo real (False) se asume un EDR u otro entorno externo real.
DEMO_MODE = _env_bool("AGENTES_DEMO", False)

# Comportamientos por defecto que ejecutarán los hijos (ver behaviors.py)
# Lista separada por comas en la variable de entorno, o lista vacía.
_DEFAULT_BEHAVIORS = os.environ.get("AGENTES_BEHAVIORS", "low_profile")
DEFAULT_CHILD_BEHAVIORS = [b.strip() for b in _DEFAULT_BEHAVIORS.split(",") if b.strip()]

# Segundos que espera el spawner la orden del monitor antes de apagarse
SPAWNER_TIMEOUT = 20

# Monitoreo de recursos
from pathlib import Path
METRICS_ENABLED = True
METRICS_INTERVAL = 0.5  # segundos entre muestras (0.2) POC
# AGENTES_METRICS_CSV permite guardar el CSV de una corrida en otra ruta
METRICS_CSV_PATH = Path(os.environ.get("AGENTES_METRICS_CSV", Path(__file__).parent / "logs" / "metricas.csv"))
DOCKER_CONTAINER = "xmpp-prosody"  # contenedor del servidor XMPP a incluir en el monitoreo

# --- Persistencia del Monitor (Fase 1) ---
# JID fijo para que un Monitor reanudado reciba mensajes de hijos ya lanzados
MONITOR_JID = os.environ.get("AGENTES_MONITOR_JID", f"padre_orquestador@{XMPP_SERVER}")
# Ruta del checkpoint atómico del estado del Monitor
CHECKPOINT_PATH = Path(
    os.environ.get("AGENTES_CHECKPOINT_PATH", Path(__file__).parent / "runtime" / "parent_checkpoint.json")
)

# --- Promoción automática de hijos a Monitor (Fase 2) ---
PROMOTION_ENABLED = _env_bool("AGENTES_PROMOTION_ENABLED", True)
PROMOTION_LOCK_PATH = Path(
    os.environ.get("AGENTES_PROMOTION_LOCK_PATH", Path(__file__).parent / "runtime" / "promotion.lock")
)
# Cada cuántos segundos pregunta el hijo si el Monitor sigue vivo
PARENT_PING_INTERVAL = _env_float("AGENTES_PARENT_PING_INTERVAL", 1.5)
# Segundos sin respuesta del Monitor antes de iniciar el protocolo de promoción
PARENT_TIMEOUT = _env_float("AGENTES_PARENT_TIMEOUT", 6.0)
# Retardo aleatorio máximo (s) para desempatar la carrera entre varios hijos vivos
PROMOTION_JITTER_MAX = _env_float("AGENTES_PROMOTION_JITTER_MAX", 1.5)
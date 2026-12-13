import csv
import time
from collections import defaultdict
from pathlib import Path

_TEXT_COLS = {"timestamp", "fase", "funciones_activas", "intentos_activos", "pids_activos"}


class CsvRecorder:
    """Guarda cada muestra como una fila de CSV (con flush para no perder datos)
    y calcula un resumen por función al final."""

    def __init__(self, path: Path, append: bool = False, t0: float | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._t0 = t0 if t0 is not None else time.time()
        self.rows = []
        self._writer = None

        existing_fieldnames = None
        if append and self.path.exists() and self.path.stat().st_size > 0:
            existing_fieldnames = self._load_existing()

        if existing_fieldnames:
            self._file = open(self.path, "a", newline="", encoding="utf-8")
            self._writer = csv.DictWriter(
                self._file, fieldnames=existing_fieldnames, extrasaction="ignore"
            )
        else:
            self._file = open(self.path, "w", newline="", encoding="utf-8")

    def _load_existing(self) -> list[str] | None:
        """Carga las filas previas del CSV para mantener un resumen continuo tras failover."""
        try:
            with open(self.path, "r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    return None
                for raw in reader:
                    parsed = {}
                    for k, v in raw.items():
                        if k in _TEXT_COLS:
                            parsed[k] = v or ""
                        elif v is None or v == "":
                            parsed[k] = None
                        else:
                            try:
                                parsed[k] = float(v)
                            except ValueError:
                                parsed[k] = v
                    self.rows.append(parsed)
                return list(reader.fieldnames)
        except Exception:
            self.rows = []
            return None

    def write(self, sample: dict) -> None:
        row = {"timestamp": time.strftime("%H:%M:%S"), "t_seg": round(time.time() - self._t0, 2), **sample}
        if self._writer is None:
            self._writer = csv.DictWriter(self._file, fieldnames=list(row))
            self._writer.writeheader()
        self._writer.writerow(row)
        self._file.flush()
        self.rows.append(row)

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()

    def summary(self) -> str:
        """Promedio y pico de los principales recursos, agrupados por función.

        Una muestra con varios hijos activos cuenta para cada una de sus funciones (por eso la suma
        de las filas por función puede superar al TOTAL, que cuenta cada muestra una sola vez)."""
        cols = [("sys_cpu_pct", "CPU sis %"), ("sys_ram_used_mb", "RAM sis MB"),
                ("proc_cpu_pct", "CPU py %"), ("proc_ram_mb", "RAM py MB"),
                ("hijos_proc", "procs hijo"), ("hijos_ram_mb", "RAM hijos MB"),
                ("docker_cpu_pct", "CPU docker %"), ("docker_ram_mb", "RAM docker MB")]
        groups = defaultdict(list)
        for r in self.rows:
            activas = [f for f in str(r.get("funciones_activas") or "").split("+") if f]
            for f in activas or ["(sin hijos)"]:
                groups[f].append(r)

        def stats(rows, key):
            vals = [r[key] for r in rows if r.get(key) is not None]
            return f"{sum(vals) / len(vals):7.1f}/{max(vals):7.1f}" if vals else "      n/d      "

        lines = [f"Muestras: {len(self.rows)} | CSV: {self.path}",
                 "(cada celda: promedio/pico)",
                 f"{'grupo':<14}{'n':>4} " + " ".join(f"{label:>15}" for _, label in cols)]
        for name, rows in [("TOTAL", self.rows)] + sorted(groups.items()):
            lines.append(f"{name:<14}{len(rows):>4} " + " ".join(f"{stats(rows, k):>15}" for k, _ in cols))
        return "\n".join(lines)
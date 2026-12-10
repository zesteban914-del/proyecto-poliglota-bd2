"""Clase base de los agentes: solo saben emitir eventos, nunca tocan la interfaz."""
from __future__ import annotations

from typing import Any, Callable

Emitter = Callable[[dict[str, Any]], None]


class Agent:
    name = "Agente"

    def __init__(self, emit: Emitter | None = None):
        self._emit = emit or (lambda event: None)

    def log(self, msg: str, level: str = "info") -> None:
        self._emit({"type": "log", "agent": self.name, "level": level, "msg": msg})

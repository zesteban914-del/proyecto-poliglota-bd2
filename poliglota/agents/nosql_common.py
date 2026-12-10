"""Elementos comunes a los tres agentes de migración NoSQL."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..models import ForeignKey, Schema, Table
from .llm import GeminiClient, LLMUnavailable


@dataclass
class MigrationResult:
    engine: str
    justification: list[str] = field(default_factory=list)
    llm_comment: str = ""
    summary: list[dict[str, Any]] = field(default_factory=list)   # {nombre, tipo, registros, detalle}
    sample: str = ""
    artifact: str = ""          # JSON del modelo, script CQL o script Cypher
    artifact_name: str = ""
    verified: bool = False
    mode: str = ""

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("engine", "justification", "llm_comment", "summary",
                                              "sample", "artifact_name", "verified", "mode")}


def own_fks(table: Table) -> list[ForeignKey]:
    return [fk for fk in table.foreign_keys if not fk.is_self_reference]


def attributes(table: Table) -> list[str]:
    """Columnas que no son FK ni una PK sustituta autoincremental."""
    fk_cols = table.fk_columns
    return [c.name for c in table.columns
            if c.name not in fk_cols and not (c.name in table.primary_key and c.auto_increment)]


def is_bridge(schema: Schema, table: Table) -> bool:
    """Tabla puente: exactamente 2 FK, PK formada por ellas (o sustituta) y nadie la referencia."""
    fks = own_fks(table)
    if len(fks) != 2 or schema.referencing(table.name):
        return False
    fk_cols = {c for fk in fks for c in fk.columns}
    pk = set(table.primary_key)
    surrogate = bool(pk) and all(table.column(c).auto_increment for c in pk)
    return pk <= fk_cols or surrogate or not pk


def is_pure_bridge(schema: Schema, table: Table) -> bool:
    return is_bridge(schema, table) and not attributes(table)


def key_of(row: dict, cols: list[str]):
    values = tuple(row.get(c) for c in cols)
    return values[0] if len(values) == 1 else values


def llm_justification(llm: GeminiClient | None, engine: str, plan: list[str], log) -> str:
    if llm is None or not llm.available:
        return ""
    prompt = (f"Eres un arquitecto de datos. Un agente migró un esquema relacional a {engine} con estas "
              "decisiones:\n" + "\n".join(f"- {p}" for p in plan) +
              "\n\nRedacta en español una justificación técnica breve (máximo 6 viñetas) de por qué el "
              f"modelo es adecuado para {engine}, mencionando patrones de acceso y riesgos. Sin preámbulo.")
    try:
        log(f"Solicitando a Gemini la justificación del modelo {engine}...")
        return llm.generate(prompt, temperature=0.3, retries=1).strip()
    except LLMUnavailable as exc:
        log(f"No se obtuvo justificación de Gemini: {exc}", "warning")
        return ""

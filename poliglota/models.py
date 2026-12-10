"""Modelos de dominio compartidos por todas las capas (sin dependencias externas)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


class PipelineError(Exception):
    """Error que detiene el flujo multi-agente con un mensaje legible para el usuario."""


class EngineUnavailable(PipelineError):
    """El contenedor del motor no responde."""


@dataclass
class Column:
    name: str
    data_type: str            # tipo normalizado: int, varchar, decimal, enum, timestamp...
    column_type: str          # tipo completo tal como lo reporta el catálogo
    nullable: bool = True
    default: str | None = None
    max_length: int | None = None
    precision: int | None = None
    scale: int | None = None
    auto_increment: bool = False
    generated: bool = False
    unsigned: bool = False
    enum_values: list[str] = field(default_factory=list)
    array_of: str | None = None   # tipo base si es un arreglo de PostgreSQL
    position: int = 0

    @property
    def is_boolean(self) -> bool:
        return self.data_type == "boolean" or self.column_type.lower().startswith("tinyint(1)")


@dataclass
class ForeignKey:
    name: str
    table: str
    columns: list[str]
    ref_table: str
    ref_columns: list[str]
    on_delete: str = "NO ACTION"

    @property
    def is_self_reference(self) -> bool:
        return self.table == self.ref_table


@dataclass
class UniqueConstraint:
    name: str
    columns: list[str]


@dataclass
class CheckConstraint:
    name: str
    clause: str
    columns: list[str] = field(default_factory=list)


@dataclass
class Table:
    name: str
    columns: list[Column] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    pk_name: str | None = None
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    uniques: list[UniqueConstraint] = field(default_factory=list)
    checks: list[CheckConstraint] = field(default_factory=list)

    def column(self, name: str) -> Column | None:
        for col in self.columns:
            if col.name == name:
                return col
        lowered = name.lower()
        for col in self.columns:
            if col.name.lower() == lowered:
                return col
        return None

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]

    @property
    def fk_columns(self) -> set[str]:
        return {c for fk in self.foreign_keys for c in fk.columns}

    def unique_groups(self) -> list[list[str]]:
        """PK + restricciones UNIQUE: conjuntos de columnas que no pueden repetirse."""
        groups = [list(u.columns) for u in self.uniques]
        if self.primary_key:
            groups.insert(0, list(self.primary_key))
        return groups

    def constraint_columns(self, constraint_name: str | None) -> list[str]:
        if not constraint_name:
            return []
        if constraint_name in (self.pk_name, "PRIMARY"):
            return list(self.primary_key)
        for u in self.uniques:
            if u.name == constraint_name:
                return list(u.columns)
        for fk in self.foreign_keys:
            if fk.name == constraint_name:
                return list(fk.columns)
        for ck in self.checks:
            if ck.name == constraint_name:
                return list(ck.columns)
        return []

    def descriptive_columns(self, limit: int = 3) -> list[str]:
        """Columnas de texto no clave útiles para desnormalizar (nombre, título...)."""
        keys = set(self.primary_key) | self.fk_columns
        preferred = ("nombre", "name", "titulo", "title", "descripcion", "apellido", "email", "correo")
        texty = [c for c in self.columns
                 if c.name not in keys and c.data_type in ("varchar", "char", "text", "enum")]
        texty.sort(key=lambda c: (not any(p in c.name.lower() for p in preferred), c.position))
        return [c.name for c in texty[:limit]]


@dataclass
class Schema:
    dialect: str
    database: str
    tables: dict[str, Table] = field(default_factory=dict)

    def referencing(self, table: str) -> list[ForeignKey]:
        """FK de OTRAS tablas que apuntan a `table`."""
        return [fk for t in self.tables.values() for fk in t.foreign_keys
                if fk.ref_table == table and fk.table != table]

    def topological_order(self) -> list[str]:
        """Orden padre -> hijo (Kahn). Los ciclos se rompen al final en orden alfabético."""
        deps = {name: {fk.ref_table for fk in t.foreign_keys
                       if fk.ref_table != name and fk.ref_table in self.tables}
                for name, t in self.tables.items()}
        order: list[str] = []
        pending = dict(deps)
        while pending:
            ready = sorted(n for n, d in pending.items() if not (d - set(order)))
            if not ready:  # ciclo: se toma el que tenga menos dependencias pendientes
                ready = [min(pending, key=lambda n: (len(pending[n] - set(order)), n))]
            for name in ready:
                order.append(name)
                pending.pop(name)
        return order

    def to_dict(self) -> dict[str, Any]:
        return {"dialect": self.dialect, "database": self.database,
                "tables": {k: asdict(v) for k, v in self.tables.items()}}


@dataclass
class ExecError:
    index: int
    statement: str
    message: str
    code: str = ""

    def short(self) -> str:
        head = " ".join(self.statement.split())[:90]
        code = f"[{self.code}] " if self.code else ""
        return f"Sentencia #{self.index} ({head}...): {code}{self.message}"


@dataclass
class RowError:
    kind: str                       # not_null|unique|check|fk|too_long|out_of_range|invalid|other
    message: str
    column: str | None = None
    constraint: str | None = None

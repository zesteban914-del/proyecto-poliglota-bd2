"""Agente 2 - Materialización del DDL e inspección de relaciones en el catálogo real."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..db.relational import RelationalGateway
from ..models import PipelineError, Schema
from ..sqlutils import head_words, is_dml
from .base import Agent


@dataclass
class InspectionResult:
    schema: Schema
    applied: int
    skipped_dml: list[str] = field(default_factory=list)

    def summary_rows(self) -> list[dict]:
        rows = []
        for name in self.schema.topological_order():
            t = self.schema.tables[name]
            rows.append({
                "tabla": name,
                "columnas": len(t.columns),
                "pk": ", ".join(t.primary_key) or "(sin PK)",
                "fk": "; ".join(f"{', '.join(fk.columns)} -> {fk.ref_table}({', '.join(fk.ref_columns)})"
                                for fk in t.foreign_keys) or "-",
                "unique": "; ".join(", ".join(u.columns) for u in t.uniques) or "-",
                "check": "; ".join(c.clause for c in t.checks) or "-",
            })
        return rows


class SchemaInspectorAgent(Agent):
    name = "Agente Inspector"

    def __init__(self, gateway: RelationalGateway, emit=None):
        super().__init__(emit)
        self.gateway = gateway

    def run(self, statements: list[str]) -> InspectionResult:
        ddl = [s for s in statements if not is_dml(s, self.gateway.dialect)]
        skipped = [" ".join(s.split())[:80] for s in statements if is_dml(s, self.gateway.dialect)]
        if skipped:
            self.log(f"Se omiten {len(skipped)} sentencias DML del script para que el poblado "
                     "deje exactamente la cantidad de registros solicitada", "warning")
        self.log(f"Aplicando {len(ddl)} sentencias DDL en la base sandbox de {self.gateway.label}...")
        errors = self.gateway.materialize(ddl)
        if errors:
            raise PipelineError("El DDL validado falló al materializarse: " + errors[0].short())

        self.log("Consultando information_schema (TABLES, COLUMNS, TABLE_CONSTRAINTS, "
                 "KEY_COLUMN_USAGE, REFERENTIAL_CONSTRAINTS, CHECK_CONSTRAINTS)...")
        schema = self.gateway.inspect()
        if not schema.tables:
            raise PipelineError("El catálogo no reporta tablas tras aplicar el DDL")
        n_fk = sum(len(t.foreign_keys) for t in schema.tables.values())
        self.log(f"Verificadas {len(schema.tables)} tablas y {n_fk} llaves foráneas en el motor real", "success")
        for name in schema.topological_order():
            t = schema.tables[name]
            fks = ", ".join(f"{'/'.join(fk.columns)}->{fk.ref_table}" for fk in t.foreign_keys) or "sin FK"
            self.log(f"  {name}: {len(t.columns)} columnas | PK({', '.join(t.primary_key) or '-'}) | {fks}")
            if not t.primary_key:
                self.log(f"  La tabla {name} no tiene llave primaria", "warning")
        kinds = {head_words(s, self.gateway.dialect, 2) for s in ddl}
        self.log("Tipos de sentencia aplicadas: " + ", ".join(sorted(kinds)), "debug")
        return InspectionResult(schema, len(ddl), skipped)

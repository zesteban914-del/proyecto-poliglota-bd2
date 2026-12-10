"""Agente 5 - Migración columnar a Apache Cassandra (modelo orientado a consultas).

Cassandra no tiene JOIN ni FK, así que se diseña una tabla por patrón de consulta:
  * <tabla>_por_id        : buscar una fila por su llave. Partición = 1ª columna de la PK,
                            agrupamiento = resto de la PK.
  * <hija>_por_<padre>    : listar las filas hijas de un padre (lo que antes era un JOIN).
                            Partición = columnas de la FK, agrupamiento = PK de la hija.
                            Las columnas descriptivas del padre se copian (desnormalización) como
                            columnas STATIC: se guardan una sola vez por partición.
  * En tablas puente N:M se generan ambas direcciones (p. ej. inscripcion_por_estudiante y
    inscripcion_por_curso) con datos desnormalizados del otro extremo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..db.nosql import CassandraGateway
from ..models import ForeignKey, Schema, Table
from .base import Agent
from .convert import cql_literal, cql_type, for_cassandra, safe_identifier
from .llm import GeminiClient
from .nosql_common import MigrationResult, key_of, llm_justification


@dataclass
class CqlColumn:
    name: str
    ctype: str
    source_table: str
    source_col: str
    via_fk: ForeignKey | None = None    # None = columna propia de la fila
    static: bool = False


@dataclass
class CqlTable:
    name: str
    source: str
    columns: list[CqlColumn] = field(default_factory=list)
    partition: list[str] = field(default_factory=list)
    clustering: list[str] = field(default_factory=list)
    query: str = ""
    reason: str = ""
    synthetic_id: bool = False

    def ddl(self, keyspace: str) -> str:
        cols = [f'    "{c.name}" {c.ctype}{" STATIC" if c.static else ""}' for c in self.columns]
        part = ", ".join(f'"{p}"' for p in self.partition)
        pk = f"({part})" + "".join(f', "{c}"' for c in self.clustering)
        return (f"CREATE TABLE {keyspace}.{self.name} (\n" + ",\n".join(cols) +
                f",\n    PRIMARY KEY ({pk})\n);")


def _q(name: str) -> str:
    return f'"{name}"'


def plan_cassandra(schema: Schema) -> list[CqlTable]:
    tables: list[CqlTable] = []
    used_names: set[str] = set()

    def unique_name(base: str) -> str:
        name = safe_identifier(base)
        i = 2
        while name in used_names:
            name = safe_identifier(base)[:45] + f"_{i}"
            i += 1
        used_names.add(name)
        return name

    def own_columns(t: Table) -> list[CqlColumn]:
        return [CqlColumn(safe_identifier(c.name), cql_type(c), t.name, c.name) for c in t.columns]

    for tname in schema.topological_order():
        t = schema.tables[tname]
        pk = [safe_identifier(c) for c in t.primary_key]
        synthetic = not pk
        # ---------------------------------------------------- tabla por id
        base = CqlTable(unique_name(f"{tname}_por_id"), tname, own_columns(t), synthetic_id=synthetic)
        if synthetic:
            base.columns.insert(0, CqlColumn("fila_id", "uuid", tname, ""))
            base.partition = ["fila_id"]
        else:
            base.partition, base.clustering = pk[:1], pk[1:]
        base.query = (f"SELECT * FROM {base.name} WHERE " +
                      " AND ".join(f"{c} = ?" for c in base.partition + base.clustering))
        base.reason = (f"Consulta por llave: partición ({', '.join(base.partition)})"
                       + (f", agrupamiento ({', '.join(base.clustering)})" if base.clustering else ""))
        tables.append(base)

        # ------------------------------------------------ tablas por padre
        same_parent = {}
        for fk in t.foreign_keys:
            same_parent[fk.ref_table] = same_parent.get(fk.ref_table, 0) + 1
        for fk in t.foreign_keys:
            parent = schema.tables.get(fk.ref_table)
            if parent is None:
                continue
            part = [safe_identifier(c) for c in fk.columns]
            clust = [c for c in pk if c not in part]
            if synthetic:
                clust = ["fila_id"]
            if part == base.partition and clust == base.clustering:
                continue
            suffix = fk.ref_table if same_parent[fk.ref_table] == 1 and not fk.is_self_reference \
                else "_".join(fk.columns)
            ct = CqlTable(unique_name(f"{tname}_por_{suffix}"), tname, own_columns(t), synthetic_id=synthetic)
            if synthetic:
                ct.columns.insert(0, CqlColumn("fila_id", "uuid", tname, ""))
            ct.partition, ct.clustering = part, clust
            existing = {c.name for c in ct.columns}
            denorm_parts = []
            for pcol in parent.descriptive_columns(3):
                alias = safe_identifier(f"{fk.ref_table}_{pcol}")
                if alias in existing:
                    continue
                existing.add(alias)
                ct.columns.append(CqlColumn(alias, cql_type(parent.column(pcol)), parent.name, pcol, fk,
                                            static=bool(clust)))
                denorm_parts.append(alias)
            for other in t.foreign_keys:
                if other is fk or other.ref_table not in schema.tables:
                    continue
                optable = schema.tables[other.ref_table]
                for pcol in optable.descriptive_columns(1):
                    alias = safe_identifier(f"{other.ref_table}_{pcol}")
                    if alias in existing:
                        alias = safe_identifier(f"{other.columns[0]}_{pcol}")
                    if alias in existing:
                        continue
                    existing.add(alias)
                    ct.columns.append(CqlColumn(alias, cql_type(optable.column(pcol)), optable.name, pcol, other))
                    denorm_parts.append(alias)
            ct.query = f"SELECT * FROM {ct.name} WHERE " + " AND ".join(f"{c} = ?" for c in part)
            ct.reason = (f"Reemplaza el JOIN {tname}->{fk.ref_table}: partición ({', '.join(part)})"
                         + (f", agrupamiento ({', '.join(clust)})" if clust else "")
                         + (f"; desnormaliza {', '.join(denorm_parts)}" if denorm_parts else "")
                         + ("; columnas del padre como STATIC" if clust and denorm_parts else ""))
            tables.append(ct)
    return tables


def build_rows(schema: Schema, data: dict[str, list[dict]], ct: CqlTable) -> tuple[list[tuple], int]:
    """Filas listas para insertar (en el orden de ct.columns) y cantidad omitidas por partición nula."""
    import uuid

    parent_index: dict[str, dict[Any, dict]] = {}
    for c in ct.columns:
        if c.via_fk is not None and c.via_fk.name not in parent_index:
            fk = c.via_fk
            parent_index[fk.name] = {key_of(r, fk.ref_columns): r for r in data.get(fk.ref_table, [])}
    rows, skipped = [], 0
    for r in data.get(ct.source, []):
        values = []
        for c in ct.columns:
            if c.name == "fila_id" and ct.synthetic_id:
                v = uuid.uuid4()
            elif c.via_fk is None:
                v = r.get(c.source_col)
            else:
                parent = parent_index[c.via_fk.name].get(key_of(r, c.via_fk.columns))
                v = parent.get(c.source_col) if parent else None
            values.append(for_cassandra(v, c.ctype))
        key_positions = [i for i, c in enumerate(ct.columns) if c.name in ct.partition + ct.clustering]
        if any(values[i] is None for i in key_positions):
            skipped += 1
            continue
        rows.append(tuple(values))
    return rows, skipped


class CassandraMigrationAgent(Agent):
    name = "Agente Cassandra"

    def __init__(self, gateway: CassandraGateway, llm: GeminiClient | None = None, use_llm: bool = True,
                 emit=None):
        super().__init__(emit)
        self.gateway = gateway
        self.llm = llm if use_llm else None

    def run(self, schema: Schema, data: dict[str, list[dict]]) -> MigrationResult:
        ks = safe_identifier(self.gateway.settings.cassandra_keyspace)
        plan = plan_cassandra(schema)
        reasons = ["Modelo query-driven: sin JOIN ni FK; una tabla por patrón de consulta",
                   f"KEYSPACE {ks} con SimpleStrategy y replication_factor 1 (un solo nodo Docker)"]
        reasons += [f"{ct.name}: {ct.reason}" for ct in plan]
        for r in reasons:
            self.log(r)

        self.gateway.connect()
        self.log(f"Conectado a Cassandra ({self.gateway.mode}) en {self.gateway.location}")
        ddl = [f"DROP KEYSPACE IF EXISTS {ks};",
               f"CREATE KEYSPACE {ks} WITH replication = {{'class': 'SimpleStrategy', 'replication_factor': 1}};"]
        ddl += [ct.ddl(ks) for ct in plan]
        for stmt in ddl:
            self.gateway.execute(stmt)
        self.log(f"KEYSPACE y {len(plan)} tablas CQL creadas", "success")

        result = MigrationResult("Apache Cassandra", justification=reasons, artifact_name="cassandra_modelo.cql",
                                 mode=self.gateway.mode)
        script = ["-- Modelo generado por el Agente Cassandra", *ddl, ""]
        verified = True
        for ct in plan:
            rows, skipped = build_rows(schema, data, ct)
            col_list = ", ".join(_q(c.name) for c in ct.columns)
            insert = f"INSERT INTO {ks}.{ct.name} ({col_list}) VALUES ({', '.join('?' * len(ct.columns))})"
            literal = "\n".join(
                f"INSERT INTO {ks}.{ct.name} ({col_list}) VALUES "
                f"({', '.join(cql_literal(v, c.ctype) for v, c in zip(row, ct.columns))});" for row in rows)
            self.gateway.insert_rows(insert, rows, literal)
            script.append(literal)
            count = self.gateway.count(ks, ct.name)
            verified &= count == len(rows)
            note = f" ({skipped} filas con FK nula no aplican)" if skipped else ""
            self.log(f"{ct.name}: {len(rows)} filas cargadas, COUNT(*) = {count}{note}",
                     "success" if count == len(rows) else "warning")
            result.summary.append({
                "nombre": ct.name, "tipo": "tabla CQL", "registros": count,
                "detalle": f"PK(({', '.join(ct.partition)}){''.join(', ' + c for c in ct.clustering)}) | {ct.query}"})
        result.artifact = "\n".join(script)
        result.sample = "\n\n".join(ct.ddl(ks) for ct in plan[:3])
        result.llm_comment = llm_justification(self.llm, "Apache Cassandra", reasons, self.log)
        result.verified = verified
        return result

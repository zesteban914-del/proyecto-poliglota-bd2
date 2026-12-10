"""Agente 6 - Migración a grafos en Neo4j.

* Cada entidad (tabla) se convierte en nodos con etiqueta PascalCase (cliente -> :Cliente).
* Cada FK de una entidad se convierte en una relación dirigida hijo -> padre
  (pedido.cliente_id -> (:Pedido)-[:PERTENECE_A_CLIENTE]->(:Cliente)).
* Las tablas puente (dos FK, sin ser referenciadas) NO son nodos: se vuelven una relación
  directa entre ambos extremos y sus columnas extra pasan a ser propiedades de la relación
  (inscripcion(nota) -> (:Estudiante)-[:INSCRIPCION {nota}]->(:Curso)).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..db.nosql import Neo4jGateway
from ..models import ForeignKey, Schema, Table
from .base import Agent
from .convert import cypher_literal, for_neo4j, pascal, safe_identifier
from .llm import GeminiClient
from .nosql_common import MigrationResult, attributes, is_bridge, key_of, llm_justification, own_fks


@dataclass
class NodeSpec:
    table: str
    label: str
    key: list[str]
    properties: list[str]


@dataclass
class RelSpec:
    rel_type: str
    source_table: str           # tabla de donde salen las filas (hija o puente)
    from_label: str
    from_fk: ForeignKey | None  # None: el origen es la propia fila (FK de entidad)
    to_label: str
    to_fk: ForeignKey
    properties: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass
class GraphPlan:
    nodes: dict[str, NodeSpec] = field(default_factory=dict)
    rels: list[RelSpec] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def _bt(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _rel_type_for(fk: ForeignKey) -> str:
    col = fk.columns[0].lower()
    base = col
    for pre in ("id_", "cod_", "fk_"):
        if base.startswith(pre):
            base = base[len(pre):]
    for suf in ("_id", "_cod", "_codigo", "_fk"):
        if base.endswith(suf):
            base = base[: -len(suf)]
    parent = fk.ref_table.lower()
    if not base or parent.startswith(base) or base.startswith(parent.rstrip("s")):
        return safe_identifier(f"pertenece_a_{parent}").upper()
    return safe_identifier(base).upper()


def plan_graph(schema: Schema) -> GraphPlan:
    plan = GraphPlan()
    bridges = {n for n, t in schema.tables.items() if is_bridge(schema, t)}
    for name in schema.topological_order():
        t = schema.tables[name]
        if name in bridges:
            continue
        key = list(t.primary_key) or ["_fila"]
        props = [c.name for c in t.columns if c.name not in t.fk_columns or c.name in t.primary_key]
        plan.nodes[name] = NodeSpec(name, pascal(name), key, props)
        plan.reasons.append(f"Tabla '{name}' -> nodos :{pascal(name)} (clave {', '.join(key)}; "
                            f"{len(props)} propiedades)")
    for name in schema.topological_order():
        t = schema.tables[name]
        if name in bridges:
            fa, fb = sorted(own_fks(t), key=lambda fk: fk.on_delete.upper() != "CASCADE")  # dueña primero
            if fa.ref_table not in plan.nodes or fb.ref_table not in plan.nodes:
                continue
            rtype = safe_identifier(name).upper()
            attrs = attributes(t)
            plan.rels.append(RelSpec(rtype, name, plan.nodes[fa.ref_table].label, fa,
                                     plan.nodes[fb.ref_table].label, fb, attrs))
            plan.reasons.append(
                f"Tabla puente '{name}' -> relación (:{plan.nodes[fa.ref_table].label})-[:{rtype}]->"
                f"(:{plan.nodes[fb.ref_table].label})" + (f" con propiedades {', '.join(attrs)}" if attrs else ""))
            continue
        for fk in t.foreign_keys:
            if fk.ref_table not in plan.nodes or name not in plan.nodes:
                continue
            rtype = _rel_type_for(fk)
            plan.rels.append(RelSpec(rtype, name, plan.nodes[name].label, None,
                                     plan.nodes[fk.ref_table].label, fk))
            plan.reasons.append(f"FK {name}.{'/'.join(fk.columns)} -> relación dirigida "
                                f"(:{plan.nodes[name].label})-[:{rtype}]->(:{plan.nodes[fk.ref_table].label})")
    return plan


class Neo4jMigrationAgent(Agent):
    name = "Agente Neo4j"

    def __init__(self, gateway: Neo4jGateway, llm: GeminiClient | None = None, use_llm: bool = True, emit=None):
        super().__init__(emit)
        self.gateway = gateway
        self.llm = llm if use_llm else None

    def run(self, schema: Schema, data: dict[str, list[dict]]) -> MigrationResult:
        plan = plan_graph(schema)
        for r in plan.reasons:
            self.log(r)
        self.log(f"Limpiando el grafo en {self.gateway.location}...")
        self.gateway.run("MATCH (n) DETACH DELETE n")
        script = ["// Grafo generado por el Agente Neo4j", "MATCH (n) DETACH DELETE n;"]
        result = MigrationResult("Neo4j", justification=plan.reasons, artifact_name="neo4j_modelo.cypher",
                                 mode="neo4j-driver (Bolt)")

        expected_nodes: dict[str, int] = {}
        for spec in plan.nodes.values():
            table = schema.tables[spec.table]
            if spec.key == ["_fila"]:
                cypher = f"CREATE INDEX {safe_identifier(spec.label + '_fila')} IF NOT EXISTS FOR (n:{_bt(spec.label)}) ON (n._fila)"
            elif len(spec.key) == 1:
                cypher = (f"CREATE CONSTRAINT {safe_identifier(spec.label + '_pk')} IF NOT EXISTS "
                          f"FOR (n:{_bt(spec.label)}) REQUIRE n.{_bt(spec.key[0])} IS UNIQUE")
            else:
                cypher = (f"CREATE INDEX {safe_identifier(spec.label + '_pk')} IF NOT EXISTS FOR (n:{_bt(spec.label)}) "
                          f"ON ({', '.join('n.' + _bt(k) for k in spec.key)})")
            self.gateway.run(cypher)
            script.append(cypher + ";")
            rows = []
            for i, r in enumerate(data.get(spec.table, []), 1):
                props = {p: for_neo4j(r.get(p), table.column(p).data_type) for p in spec.properties}
                if spec.key == ["_fila"]:
                    props["_fila"] = i
                rows.append({k: v for k, v in props.items() if v is not None})
            for start in range(0, len(rows), 500):
                self.gateway.run(f"UNWIND $rows AS row CREATE (n:{_bt(spec.label)}) SET n = row",
                                 rows=rows[start:start + 500])
            script += [f"CREATE (:{_bt(spec.label)} {{{', '.join(f'{_bt(k)}: {cypher_literal(v)}' for k, v in row.items())}}});"
                       for row in rows]
            expected_nodes[spec.label] = len(rows)
            self.log(f"Nodos :{spec.label}: {len(rows)} creados", "success")

        expected_rels: dict[str, int] = {}
        for rel in plan.rels:
            table = schema.tables[rel.source_table]
            src_spec = next(s for s in plan.nodes.values() if s.label == rel.from_label)
            dst_spec = next(s for s in plan.nodes.values() if s.label == rel.to_label)
            payload = []
            for r in data.get(rel.source_table, []):
                if rel.from_fk is None:
                    a = {k: for_neo4j(r.get(k)) for k in src_spec.key}
                else:
                    a = dict(zip(rel.from_fk.ref_columns, (for_neo4j(r.get(c)) for c in rel.from_fk.columns)))
                b = dict(zip(rel.to_fk.ref_columns, (for_neo4j(r.get(c)) for c in rel.to_fk.columns)))
                if any(v is None for v in list(a.values()) + list(b.values())):
                    continue
                if set(a) != set(src_spec.key) or set(b) != set(dst_spec.key):
                    continue   # la FK no apunta a la PK del nodo destino
                props = {p: for_neo4j(r.get(p), table.column(p).data_type) for p in rel.properties}
                payload.append({"a": a, "b": b, "props": {k: v for k, v in props.items() if v is not None}})
            match_a = ", ".join(f"{_bt(k)}: r.a.{_bt(k)}" for k in src_spec.key)
            match_b = ", ".join(f"{_bt(k)}: r.b.{_bt(k)}" for k in dst_spec.key)
            cypher = (f"UNWIND $rels AS r MATCH (a:{_bt(rel.from_label)} {{{match_a}}}) "
                      f"MATCH (b:{_bt(rel.to_label)} {{{match_b}}}) "
                      f"CREATE (a)-[x:{_bt(rel.rel_type)}]->(b) SET x = r.props")
            for start in range(0, len(payload), 500):
                self.gateway.run(cypher, rels=payload[start:start + 500])
            for p in payload:
                ma = ", ".join(f"{_bt(k)}: {cypher_literal(v)}" for k, v in p["a"].items())
                mb = ", ".join(f"{_bt(k)}: {cypher_literal(v)}" for k, v in p["b"].items())
                pr = ", ".join(f"{_bt(k)}: {cypher_literal(v)}" for k, v in p["props"].items())
                script.append(f"MATCH (a:{_bt(rel.from_label)} {{{ma}}}), (b:{_bt(rel.to_label)} {{{mb}}}) "
                              f"CREATE (a)-[:{_bt(rel.rel_type)}{' {' + pr + '}' if pr else ''}]->(b);")
            expected_rels[rel.rel_type] = expected_rels.get(rel.rel_type, 0) + len(payload)
            self.log(f"Relaciones [:{rel.rel_type}] {rel.from_label}->{rel.to_label}: {len(payload)}", "success")

        verified = True
        labels = {r["label"]: r["n"] for r in self.gateway.run(
            "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n")}
        for label, expected in expected_nodes.items():
            got = labels.get(label, 0)
            verified &= got == expected
            result.summary.append({"nombre": f":{label}", "tipo": "nodo", "registros": got,
                                   "detalle": f"clave {', '.join(plan.nodes[next(t for t, s in plan.nodes.items() if s.label == label)].key)}"})
        types = {r["t"]: r["n"] for r in self.gateway.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n")}
        for rtype, expected in expected_rels.items():
            got = types.get(rtype, 0)
            verified &= got == expected
            rel = next(r for r in plan.rels if r.rel_type == rtype)
            result.summary.append({"nombre": f"[:{rtype}]", "tipo": "relación", "registros": got,
                                   "detalle": f"(:{rel.from_label})->(:{rel.to_label})"
                                              + (f" props: {', '.join(rel.properties)}" if rel.properties else "")})
        self.log(f"Verificación: {sum(labels.values())} nodos y {sum(types.values())} relaciones en Neo4j",
                 "success" if verified else "warning")
        result.sample = ("// Consultas sugeridas en Neo4j Browser (http://localhost:7474)\n"
                         "MATCH (n) RETURN n LIMIT 150;\n"
                         "CALL db.schema.visualization();\n" +
                         "\n".join(f"MATCH p=(:{_bt(r.from_label)})-[:{_bt(r.rel_type)}]->(:{_bt(r.to_label)}) "
                                   f"RETURN p LIMIT 25;" for r in plan.rels[:4]))
        result.artifact = "\n".join(script)
        result.llm_comment = llm_justification(self.llm, "Neo4j", plan.reasons, self.log)
        result.verified = verified
        return result

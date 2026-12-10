"""Agente 4 - Migración documental a MongoDB (embebido vs. referencia).

Reglas de decisión (en orden):
  1. Tabla puente pura (solo dos FK)                  -> N:M: arreglos de ids en ambos padres.
  2. Tabla referenciada por otras tablas              -> colección propia (se referencia por _id).
  3. Tabla sin FK                                     -> colección propia (entidad independiente).
  4. Tabla hoja con una FK "dueña" NOT NULL (FK parte de la PK, ON DELETE CASCADE o única FK)
                                                      -> 1:N fuerte: se EMBEBE en el documento padre
                                                         (objeto si la FK es única = 1:1).
  5. Resto                                            -> colección propia con referencias.
Se embebe un solo nivel para que los documentos no crezcan sin límite (tope de 16 MB).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..db.nosql import MongoGateway
from ..models import ForeignKey, Schema, Table
from .base import Agent
from .convert import for_mongo, json_default
from .llm import GeminiClient
from .nosql_common import MigrationResult, is_pure_bridge, key_of, llm_justification, own_fks


@dataclass
class Embed:
    child: str
    fk: ForeignKey
    kind: str        # array | object


@dataclass
class NMRelation:
    bridge: str
    fk_a: ForeignKey
    fk_b: ForeignKey
    field_a: str = ""   # campo en documentos de A con ids de B
    field_b: str = ""


@dataclass
class MongoPlan:
    collections: list[str] = field(default_factory=list)
    embeds: dict[str, list[Embed]] = field(default_factory=dict)   # padre -> hijos embebidos
    embedded_in: dict[str, str] = field(default_factory=dict)
    nm: list[NMRelation] = field(default_factory=list)
    references: dict[str, list[ForeignKey]] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "colecciones": self.collections,
            "embebidos": {p: [{"tabla": e.child, "via": e.fk.columns, "tipo": e.kind} for e in es]
                          for p, es in self.embeds.items()},
            "n_a_m": [{"puente": r.bridge, "campo_en_" + r.fk_a.ref_table: r.field_a,
                       "campo_en_" + r.fk_b.ref_table: r.field_b} for r in self.nm],
            "referencias": {c: [{"campo": fk.columns, "coleccion": fk.ref_table} for fk in fks]
                            for c, fks in self.references.items() if fks},
            "decisiones": self.reasons,
        }


def plan_mongo(schema: Schema) -> MongoPlan:
    plan = MongoPlan()
    for name in schema.topological_order():
        t = schema.tables[name]
        fks = own_fks(t)
        referenced = schema.referencing(name)
        if is_pure_bridge(schema, t):
            fa, fb = fks
            rel = NMRelation(name, fa, fb)
            plan.nm.append(rel)
            plan.reasons.append(f"'{name}' es tabla puente pura entre {fa.ref_table} y {fb.ref_table} "
                                "(N:M): no se crea colección, se guardan arreglos de ids en ambos lados")
            continue
        if referenced or not fks:
            plan.collections.append(name)
            plan.references[name] = list(t.foreign_keys)
            why = (f"es referenciada por {', '.join(sorted({fk.table for fk in referenced}))}"
                   if referenced else "no depende de otra tabla (entidad independiente)")
            plan.reasons.append(f"'{name}' -> colección propia porque {why}")
            continue
        not_null = [fk for fk in fks if all(not t.column(c).nullable for c in fk.columns)]
        identifying = [fk for fk in not_null if set(fk.columns) <= set(t.primary_key)]
        identifying.sort(key=lambda fk: fk.on_delete.upper() != "CASCADE")
        owner = identifying[0] if identifying else None
        reason = "su FK forma parte de la PK (relación identificante)"
        if owner is None:
            owner = next((fk for fk in not_null if fk.on_delete.upper() == "CASCADE"), None)
            reason = "su FK tiene ON DELETE CASCADE (ciclo de vida dependiente)"
        if owner is None and len(fks) == 1 and not_null:
            owner = not_null[0]
            reason = "es una hoja con una única FK obligatoria (1:N fuerte)"
        if owner is None:
            plan.collections.append(name)
            plan.references[name] = list(t.foreign_keys)
            plan.reasons.append(f"'{name}' -> colección propia con referencias: tiene FK opcionales o "
                                "varias FK sin una dueña clara")
            continue
        unique = any(set(g) <= set(owner.columns) for g in t.unique_groups())
        kind = "object" if unique else "array"
        plan.embeds.setdefault(owner.ref_table, []).append(Embed(name, owner, kind))
        plan.embedded_in[name] = owner.ref_table
        others = [fk for fk in t.foreign_keys if fk is not owner]
        if others:
            plan.references[name] = others
        extra = (f"; conserva referencias a {', '.join(fk.ref_table for fk in others)}" if others else "")
        plan.reasons.append(f"'{name}' se EMBEBE en '{owner.ref_table}' como "
                            f"{'subdocumento (1:1)' if unique else 'arreglo de subdocumentos (1:N)'} porque "
                            f"{reason}{extra}")
    for rel in plan.nm:
        rel.field_a = f"{rel.fk_b.ref_table}_ids" if rel.fk_a.ref_table != rel.fk_b.ref_table \
            else f"{rel.bridge}_{rel.fk_b.columns[0]}"
        rel.field_b = f"{rel.fk_a.ref_table}_ids" if rel.fk_a.ref_table != rel.fk_b.ref_table \
            else f"{rel.bridge}_{rel.fk_a.columns[0]}"
    return plan


class MongoMigrationAgent(Agent):
    name = "Agente MongoDB"

    def __init__(self, gateway: MongoGateway, llm: GeminiClient | None = None, use_llm: bool = True, emit=None):
        super().__init__(emit)
        self.gateway = gateway
        self.llm = llm if use_llm else None

    def run(self, schema: Schema, data: dict[str, list[dict]]) -> MigrationResult:
        plan = plan_mongo(schema)
        for r in plan.reasons:
            self.log(r)
        docs_by_collection = build_documents(schema, data, plan)

        self.log(f"Recreando la base '{self.gateway.settings.mongo_db}' en {self.gateway.location}...")
        self.gateway.reset_database()
        result = MigrationResult("MongoDB", justification=plan.reasons, artifact_name="mongodb_modelo.json")
        verified = True
        for coll, docs in docs_by_collection.items():
            inserted = self.gateway.insert_many(coll, docs)
            for fk in plan.references.get(coll, []):
                self.gateway.create_index(coll, fk.columns[0])
            count = self.gateway.count(coll)
            verified &= count == len(docs)
            embedded = [f"{e.child} ({e.kind})" for e in plan.embeds.get(coll, [])]
            nm_fields = [r.field_a for r in plan.nm if r.fk_a.ref_table == coll] + \
                        [r.field_b for r in plan.nm if r.fk_b.ref_table == coll]
            refs = [f"{fk.columns[0]}->{fk.ref_table}" for fk in plan.references.get(coll, [])]
            detail = "; ".join(filter(None, [
                "embebe: " + ", ".join(embedded) if embedded else "",
                "N:M: " + ", ".join(nm_fields) if nm_fields else "",
                "referencias: " + ", ".join(refs) if refs else ""]))
            result.summary.append({"nombre": coll, "tipo": "colección", "registros": count,
                                   "detalle": detail or "-"})
            self.log(f"Colección {coll}: {inserted} documentos insertados (verificados {count})", "success")
        first = next((c for c in plan.collections if plan.embeds.get(c)), plan.collections[0] if plan.collections else None)
        if first:
            fields = [e.child for e in plan.embeds.get(first, []) if e.kind == "array"]
            result.sample = json.dumps(self.gateway.sample(first, fields or None), indent=2,
                                       ensure_ascii=False, default=json_default)
        result.artifact = json.dumps(plan.to_dict(), indent=2, ensure_ascii=False)
        result.llm_comment = llm_justification(self.llm, "MongoDB", plan.reasons, self.log)
        result.verified = verified
        result.mode = "pymongo"
        return result


def build_documents(schema: Schema, data: dict[str, list[dict]], plan: MongoPlan) -> dict[str, list[dict]]:
    def convert(table: Table, row: dict, skip: set[str], top: bool) -> dict[str, Any]:
        doc: dict[str, Any] = {}
        pk = table.primary_key
        if top and pk:
            doc["_id"] = for_mongo(row[pk[0]]) if len(pk) == 1 else {c: for_mongo(row[c]) for c in pk}
        for col in table.columns:
            if col.name in skip or (top and len(pk) == 1 and col.name == pk[0]):
                continue
            doc[col.name] = for_mongo(row.get(col.name), col.data_type)
        return doc

    # índice hijo -> {clave del padre: [filas]}
    child_index: dict[str, dict[Any, list[dict]]] = {}
    for parent, embeds in plan.embeds.items():
        for e in embeds:
            idx: dict[Any, list[dict]] = {}
            for r in data.get(e.child, []):
                idx.setdefault(key_of(r, e.fk.columns), []).append(r)
            child_index[e.child] = idx

    nm_index: list[tuple[NMRelation, dict, dict]] = []
    for rel in plan.nm:
        a_to_b: dict[Any, list] = {}
        b_to_a: dict[Any, list] = {}
        for r in data.get(rel.bridge, []):
            ka, kb = key_of(r, rel.fk_a.columns), key_of(r, rel.fk_b.columns)
            a_to_b.setdefault(ka, []).append(kb)
            b_to_a.setdefault(kb, []).append(ka)
        nm_index.append((rel, a_to_b, b_to_a))

    out: dict[str, list[dict]] = {}
    for coll in plan.collections:
        table = schema.tables[coll]
        docs = []
        for row in data.get(coll, []):
            doc = convert(table, row, set(), True)
            for e in plan.embeds.get(coll, []):
                child = schema.tables[e.child]
                pkey = key_of(row, e.fk.ref_columns)
                subs = [convert(child, c, set(e.fk.columns), False) for c in child_index[e.child].get(pkey, [])]
                doc[e.child] = (subs[0] if subs else None) if e.kind == "object" else subs
            for rel, a_to_b, b_to_a in nm_index:
                if rel.fk_a.ref_table == coll:
                    doc[rel.field_a] = [for_mongo(v) if not isinstance(v, tuple) else list(map(for_mongo, v))
                                        for v in a_to_b.get(key_of(row, rel.fk_a.ref_columns), [])]
                if rel.fk_b.ref_table == coll:
                    doc[rel.field_b] = [for_mongo(v) if not isinstance(v, tuple) else list(map(for_mongo, v))
                                        for v in b_to_a.get(key_of(row, rel.fk_b.ref_columns), [])]
            docs.append(doc)
        out[coll] = docs
    return out

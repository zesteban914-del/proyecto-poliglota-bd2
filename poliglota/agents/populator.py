"""Agente 3 - Poblado sintético con integridad referencial.

* Inserta EXACTAMENTE n filas por tabla en orden topológico (padres antes que hijos).
* Las FK toman valores reales leídos de la tabla padre ya poblada.
* Si el motor rechaza una fila (NOT NULL, UNIQUE, CHECK, FK, longitud, rango) el agente
  interpreta el error, repara solo las columnas implicadas y reintenta.
* FK auto-referenciadas o en ciclo (si son anulables) se completan en una segunda pasada.
* Al final verifica con SELECT COUNT(*) que cada tabla tenga la cantidad pedida.
"""
from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from typing import Any

from ..db.relational import RelationalGateway
from ..models import Column, ForeignKey, RowError, Schema, Table
from .base import Agent
from .datagen import ColumnRule, CrossRule, ValueFactory, parse_checks
from .llm import GeminiClient, LLMUnavailable, extract_json

KIND_ES = {"not_null": "NOT NULL", "unique": "UNIQUE/PK", "check": "CHECK", "fk": "FOREIGN KEY",
           "too_long": "longitud", "out_of_range": "rango numérico", "invalid": "valor inválido",
           "other": "otro"}


@dataclass
class TablePopulation:
    table: str
    requested: int
    inserted: int = 0
    verified: int = 0
    repairs: int = 0
    repairs_by_kind: dict[str, int] = field(default_factory=dict)
    llm_rows: int = 0
    deferred_updates: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.verified == self.requested


@dataclass
class PopulationResult:
    requested_per_table: int
    tables: list[TablePopulation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(t.ok for t in self.tables)

    @property
    def total(self) -> int:
        return sum(t.verified for t in self.tables)

    def to_dict(self) -> dict:
        return {"requested_per_table": self.requested_per_table, "ok": self.ok, "total": self.total,
                "tables": [asdict(t) | {"ok": t.ok} for t in self.tables]}


class PopulatorAgent(Agent):
    name = "Agente Poblador"

    def __init__(self, gateway: RelationalGateway, llm: GeminiClient | None = None, emit=None,
                 max_attempts: int = 12, seed: int | None = None):
        super().__init__(emit)
        self.gateway = gateway
        self.llm = llm
        self.max_attempts = max_attempts
        self.rng = random.Random(seed)
        self.factory = ValueFactory(seed)
        self.rows: dict[str, list[dict[str, Any]]] = {}

    # ================================================================ flujo
    def run(self, schema: Schema, n: int) -> PopulationResult:
        self.schema = schema
        self.rows = {}
        order = schema.topological_order()
        self.log(f"Orden topológico de inserción: {' -> '.join(order)}")
        result = PopulationResult(n)
        populated: set[str] = set()
        deferred: list[tuple[str, ForeignKey]] = []
        by_name: dict[str, TablePopulation] = {}
        for name in order:
            table = schema.tables[name]
            res = self._populate_table(table, n, populated, deferred)
            populated.add(name)
            self.rows[name] = self.gateway.fetch_rows(table)
            result.tables.append(res)
            by_name[name] = res
        for tname, fk in deferred:
            by_name[tname].deferred_updates += self._resolve_deferred(schema.tables[tname], fk)
        for res in result.tables:
            res.verified = self.gateway.count(res.table)
            level = "success" if res.ok else "error"
            self.log(f"Verificación COUNT(*) {res.table}: {res.verified}/{res.requested}", level)
        self.log(f"Poblado {'completo' if result.ok else 'INCOMPLETO'}: {result.total} filas en "
                 f"{len(result.tables)} tablas", "success" if result.ok else "error")
        return result

    # ======================================================= por tabla
    def _populate_table(self, table: Table, n: int, populated: set[str],
                        deferred: list[tuple[str, ForeignKey]]) -> TablePopulation:
        res = TablePopulation(table.name, n)
        rules, cross = parse_checks(table)
        if rules or cross:
            self.log(f"{table.name}: reglas CHECK interpretadas -> "
                     + ", ".join(sorted(set(rules) | {c.left for c in cross})), "debug")
        ctx = _TableContext(table, rules, cross)
        for fk in table.foreign_keys:
            parent_ready = fk.ref_table in populated and self.rows.get(fk.ref_table)
            if parent_ready and not fk.is_self_reference:
                ctx.active_fks.append(fk)
                continue
            cols = [table.column(c) for c in fk.columns]
            if all(c is not None and c.nullable for c in cols):
                ctx.null_now.update(fk.columns)
                deferred.append((table.name, fk))
                why = "auto-referencia" if fk.is_self_reference else "ciclo entre tablas"
                self.log(f"{table.name}.{'/'.join(fk.columns)}: {why}; se inserta NULL y se completa "
                         "en una segunda pasada")
            elif fk.is_self_reference and set(fk.ref_columns) <= set(ctx.insertable_names):
                ctx.self_fks.append(fk)
            else:
                self.log(f"{table.name}: la FK {fk.name} es NOT NULL y su padre no está poblado "
                         "(ciclo); las filas podrían fallar", "warning")
                ctx.active_fks.append(fk)
        for fk in ctx.active_fks:
            if any(set(g) <= set(fk.columns) for g in ctx.groups):  # relación 1:1
                pool = self._parent_tuples(fk)
                self.rng.shuffle(pool)
                ctx.pools[fk.name] = pool

        self.log(f"Poblando {table.name} con {n} filas...")
        for i in range(n):
            row = self._new_row(ctx, i)
            ok = False
            last_err: RowError | None = None
            for attempt in range(self.max_attempts):
                err = self.gateway.insert(table.name, row)
                if err is None:
                    ok = True
                    break
                last_err = err
                res.repairs += 1
                res.repairs_by_kind[err.kind] = res.repairs_by_kind.get(err.kind, 0) + 1
                if res.repairs <= 4:
                    self.log(f"  fila {i + 1}: violación {KIND_ES.get(err.kind, err.kind)} "
                             f"({err.column or err.constraint or '-'}) -> reparando", "warning")
                row = self._repair(ctx, row, err, i, attempt)
            if not ok and last_err is not None:
                row2 = self._llm_row(ctx, row, last_err)
                if row2 is not None and self.gateway.insert(table.name, row2) is None:
                    ok, row = True, row2
                    res.llm_rows += 1
                    self.log(f"  fila {i + 1}: reparada con ayuda de Gemini", "success")
            if ok:
                res.inserted += 1
                ctx.register(row)
            else:
                msg = f"fila {i + 1}: {last_err.message if last_err else 'error desconocido'}"
                res.failures.append(msg)
                self.log(f"  {msg}", "error")
        extra = f", {res.repairs} reparaciones automáticas" if res.repairs else ""
        self.log(f"{table.name}: {res.inserted}/{n} filas insertadas{extra}",
                 "success" if res.inserted == n else "error")
        return res

    # ================================================= construcción de filas
    def _new_row(self, ctx: "_TableContext", i: int, attempt: int = 0) -> dict[str, Any]:
        row: dict[str, Any] = {}
        for col in ctx.insertable:
            if col.name in ctx.null_now:
                row[col.name] = None
            elif col.name not in ctx.fk_cols:
                row[col.name] = self._value(ctx, col, i, attempt)
        for fk in ctx.active_fks:
            self._assign_fk(ctx, row, fk)
        for fk in ctx.self_fks:
            for c, rc in zip(fk.columns, fk.ref_columns):
                row[c] = row.get(rc)
        self._apply_cross(ctx, row)
        for tries in range(60):
            group = ctx.conflict(row)
            if group is None:
                break
            for c in group:
                fk = ctx.fk_of.get(c)
                if fk is not None and fk in ctx.active_fks:
                    self._assign_fk(ctx, row, fk, random_pick=True)
                elif c in ctx.insertable_names and c not in ctx.null_now:
                    row[c] = self._value(ctx, ctx.table.column(c), i, attempt + tries + 1)
            if tries == 59:
                self._exhaustive_unique(ctx, row, group)
        return row

    def _value(self, ctx: "_TableContext", col: Column, i: int, attempt: int, shrink: int = 0) -> Any:
        unique = col.name in ctx.single_unique
        return self.factory.value(ctx.table, col, i, ctx.rules.get(col.name), unique, attempt, shrink)

    def _parent_tuples(self, fk: ForeignKey) -> list[tuple]:
        out = []
        for p in self.rows.get(fk.ref_table, []):
            tup = tuple(p.get(rc) for rc in fk.ref_columns)
            if all(v is not None for v in tup):
                out.append(tup)
        return out

    def _assign_fk(self, ctx: "_TableContext", row: dict, fk: ForeignKey, random_pick: bool = False) -> None:
        pool = ctx.pools.get(fk.name)
        if pool and not random_pick:
            tup = pool.pop()
        else:
            options = self._parent_tuples(fk)
            if not options:
                return
            tup = self.rng.choice(options)
        for c, v in zip(fk.columns, tup):
            row[c] = v

    def _exhaustive_unique(self, ctx: "_TableContext", row: dict, group: tuple[str, ...]) -> None:
        """Busca sistemáticamente una combinación libre de FKs para una llave compuesta."""
        fks = [fk for fk in ctx.active_fks if set(fk.columns) & set(group)]
        if not fks:
            return
        import itertools

        options = [self._parent_tuples(fk) for fk in fks]
        for count, combo in enumerate(itertools.product(*options)):
            if count > 200_000:
                break
            trial = dict(row)
            for fk, tup in zip(fks, combo):
                trial.update(zip(fk.columns, tup))
            if ctx.conflict(trial) is None:
                row.update(trial)
                return

    @staticmethod
    def _apply_cross(ctx: "_TableContext", row: dict) -> None:
        for rule in ctx.cross:
            a, b = row.get(rule.left), row.get(rule.right)
            if a is None or b is None:
                continue
            try:
                ok = {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b,
                      "<>": a != b, "!=": a != b}[rule.op]
            except TypeError:
                continue
            if ok:
                continue
            if rule.op in ("<>", "!="):
                continue
            if a != b:
                row[rule.left], row[rule.right] = b, a
            if rule.op in (">", "<") and row[rule.left] == row[rule.right]:
                from datetime import date, timedelta
                from decimal import Decimal

                bump = timedelta(days=1) if isinstance(b, date) else (Decimal(1) if isinstance(b, Decimal) else 1)
                if rule.op == ">":
                    row[rule.left] = row[rule.left] + bump
                else:
                    row[rule.right] = row[rule.right] + bump

    # ================================================================ reparación
    def _repair(self, ctx: "_TableContext", row: dict, err: RowError, i: int, attempt: int) -> dict:
        row = dict(row)
        table = ctx.table
        cols: list[str] = []
        if err.column and table.column(err.column):
            cols = [table.column(err.column).name]
        elif err.constraint:
            cols = table.constraint_columns(err.constraint)
        if err.kind == "fk":
            fks = [fk for fk in ctx.active_fks if fk.name == err.constraint or set(cols) & set(fk.columns)]
            fk_list = fks or ctx.active_fks
            if fk_list and fk_list[0].ref_table in self.rows:
                parent = self.schema.tables[fk_list[0].ref_table]
                self.rows[parent.name] = self.gateway.fetch_rows(parent)
            for fk in fk_list:
                self._assign_fk(ctx, row, fk, random_pick=True)
            return row
        if not cols:
            if err.kind == "too_long":
                cols = [c.name for c in ctx.insertable if c.data_type in ("varchar", "char", "text")]
            else:
                cols = [c.name for c in ctx.insertable if c.name not in ctx.fk_cols]
        shrink = attempt + 1 if err.kind == "too_long" else 0
        for c in cols:
            if c in ctx.null_now or c not in ctx.insertable_names:
                continue
            fk = ctx.fk_of.get(c)
            if fk is not None and fk in ctx.active_fks:
                self._assign_fk(ctx, row, fk, random_pick=True)
                continue
            col = table.column(c)
            if err.kind == "check" and attempt >= 6 and col.nullable:
                row[c] = None   # NULL satisface un CHECK
            else:
                row[c] = self._value(ctx, col, i, attempt + 1, shrink)
        if err.kind == "check":
            self._apply_cross(ctx, row)
        return row

    def _llm_row(self, ctx: "_TableContext", row: dict, err: RowError) -> dict | None:
        if self.llm is None or not self.llm.available:
            return None
        table = ctx.table
        cols = "\n".join(
            f"- {c.name} {c.column_type} {'NULL' if c.nullable else 'NOT NULL'}"
            f"{' AUTO (no enviar)' if c.auto_increment or c.generated else ''}" for c in table.columns)
        fk_opts = "\n".join(
            f"- {', '.join(fk.columns)} debe ser uno de: {self._parent_tuples(fk)[:15]}" for fk in ctx.active_fks)
        checks = "\n".join(f"- {ck.clause}" for ck in table.checks) or "(ninguna)"
        prompt = f"""Genera UNA fila válida para la tabla `{table.name}` ({self.gateway.label}).
Columnas:
{cols}
PK: {table.primary_key} | UNIQUE: {[u.columns for u in table.uniques]}
CHECK:
{checks}
Valores permitidos para FK:
{fk_opts or '(sin FK)'}
La fila {json.dumps(row, default=str, ensure_ascii=False)} falló con: {err.message}
Responde SOLO un objeto JSON {{"columna": valor}} sin columnas AUTO; fechas como 'YYYY-MM-DD'."""
        try:
            data = extract_json(self.llm.generate(prompt, temperature=0.4, retries=1))
        except (LLMUnavailable, ValueError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        fixed = dict(row)
        for k, v in data.items():
            if k in ctx.insertable_names:
                fixed[k] = v
        return fixed

    # =========================================================== segunda pasada
    def _resolve_deferred(self, table: Table, fk: ForeignKey) -> int:
        if not table.primary_key:
            self.log(f"{table.name}: sin PK, no se puede completar la FK diferida {fk.name}", "warning")
            return 0
        parents = self._parent_tuples(fk) if not fk.is_self_reference else None
        rows = self.gateway.fetch_rows(table)
        if fk.is_self_reference:
            parents = [tuple(r.get(rc) for rc in fk.ref_columns) for r in rows]
        if not parents:
            return 0
        exclusive = any(set(g) <= set(fk.columns) for g in table.unique_groups())
        pool = list(parents)
        self.rng.shuffle(pool)
        updated = 0
        for idx, r in enumerate(rows):
            own = tuple(r.get(rc) for rc in fk.ref_columns)
            if fk.is_self_reference and (idx == 0 or self.rng.random() < 0.25):
                continue  # algunas filas quedan como raíz de la jerarquía
            if exclusive:
                if not pool:
                    break
                choice = pool.pop()
            else:
                candidates = [p for p in parents if p != own] or parents
                choice = self.rng.choice(candidates)
            if fk.is_self_reference and choice == own:
                continue
            err = self.gateway.update(table.name, dict(zip(fk.columns, choice)),
                                      {c: r[c] for c in table.primary_key})
            if err is None:
                updated += 1
        self.log(f"{table.name}.{'/'.join(fk.columns)}: {updated} filas enlazadas en la segunda pasada")
        return updated


class _TableContext:
    """Estado del poblado de una tabla (unicidad ya usada, pools de FK, reglas)."""

    def __init__(self, table: Table, rules: dict[str, ColumnRule], cross: list[CrossRule]):
        self.table = table
        self.rules = rules
        self.cross = cross
        self.insertable = [c for c in table.columns if not c.auto_increment and not c.generated]
        self.insertable_names = {c.name for c in self.insertable}
        self.fk_cols = table.fk_columns
        self.fk_of = {c: fk for fk in table.foreign_keys for c in fk.columns}
        self.active_fks: list[ForeignKey] = []
        self.self_fks: list[ForeignKey] = []
        self.null_now: set[str] = set()
        self.pools: dict[str, list[tuple]] = {}
        self.groups = [tuple(g) for g in table.unique_groups()
                       if all(c in self.insertable_names for c in g)]
        self.single_unique = {g[0] for g in self.groups if len(g) == 1}
        self.used: dict[tuple[str, ...], set] = {g: set() for g in self.groups}

    def _key(self, row: dict, group: tuple[str, ...]):
        values = tuple(row.get(c) for c in group)
        if any(v is None for v in values):
            return None
        return tuple(str(v).lower() if isinstance(v, str) else v for v in values)

    def conflict(self, row: dict) -> tuple[str, ...] | None:
        for g in self.groups:
            k = self._key(row, g)
            if k is not None and k in self.used[g]:
                return g
        return None

    def register(self, row: dict) -> None:
        for g in self.groups:
            k = self._key(row, g)
            if k is not None:
                self.used[g].add(k)

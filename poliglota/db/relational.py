"""Capa de acceso a los motores relacionales (MySQL y PostgreSQL en Docker).

Responsabilidades:
  * validar un script dentro de una transacción con ROLLBACK (sandbox efímero),
  * materializar el DDL en la base sandbox,
  * leer el catálogo del sistema (information_schema) para reconstruir el esquema,
  * insertar / actualizar / leer filas para el poblado sintético.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any

from ..config import Settings
from ..models import (CheckConstraint, Column, EngineUnavailable, ExecError, ForeignKey,
                      RowError, Schema, Table, UniqueConstraint)


class RelationalGateway(ABC):
    dialect: str = ""
    label: str = ""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._data_conn = None

    # ------------------------------------------------------------------ utilidades
    @abstractmethod
    def quote(self, name: str) -> str: ...

    @abstractmethod
    def ping(self) -> str: ...

    @abstractmethod
    def validate(self, statements: list[str]) -> list[ExecError]:
        """Ejecuta el script en un sandbox efímero y revierte todo con ROLLBACK."""

    @abstractmethod
    def materialize(self, statements: list[str]) -> list[ExecError]:
        """Recrea la base sandbox y aplica las sentencias de forma persistente."""

    @abstractmethod
    def inspect(self) -> Schema: ...

    @abstractmethod
    def _data_connection(self): ...

    @abstractmethod
    def _classify(self, exc: Exception) -> RowError: ...

    @property
    @abstractmethod
    def location(self) -> str: ...

    def _adapt(self, value: Any) -> Any:
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False, default=str)
        return value

    # ------------------------------------------------------------------ datos
    def insert(self, table: str, row: dict[str, Any]) -> RowError | None:
        conn = self._data_connection()
        cols = list(row)
        if cols:
            sql = (f"INSERT INTO {self.quote(table)} ({', '.join(self.quote(c) for c in cols)}) "
                   f"VALUES ({', '.join(['%s'] * len(cols))})")
        else:
            sql = self._empty_insert(table)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, [self._adapt(row[c]) for c in cols] if cols else None)
            return None
        except Exception as exc:  # noqa: BLE001 - se normaliza por motor
            return self._classify(exc)

    def _empty_insert(self, table: str) -> str:
        return f"INSERT INTO {self.quote(table)} DEFAULT VALUES"

    def update(self, table: str, values: dict[str, Any], where: dict[str, Any]) -> RowError | None:
        conn = self._data_connection()
        sets = ", ".join(f"{self.quote(c)} = %s" for c in values)
        cond = " AND ".join(f"{self.quote(c)} = %s" for c in where)
        try:
            with conn.cursor() as cur:
                cur.execute(f"UPDATE {self.quote(table)} SET {sets} WHERE {cond}",
                            [self._adapt(v) for v in values.values()] + list(where.values()))
            return None
        except Exception as exc:  # noqa: BLE001
            return self._classify(exc)

    def fetch_rows(self, table: Table) -> list[dict[str, Any]]:
        conn = self._data_connection()
        order = ""
        if table.primary_key:
            order = " ORDER BY " + ", ".join(self.quote(c) for c in table.primary_key)
        with conn.cursor() as cur:
            cur.execute(f"SELECT * FROM {self.quote(table.name)}{order}")
            rows = cur.fetchall()
            names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) if not isinstance(r, dict) else dict(r) for r in rows]

    def count(self, table: str) -> int:
        conn = self._data_connection()
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {self.quote(table)}")
            row = cur.fetchone()
        return int(list(row.values())[0] if isinstance(row, dict) else row[0])

    def close(self) -> None:
        if self._data_conn is not None:
            try:
                self._data_conn.close()
            finally:
                self._data_conn = None


# ============================================================================ MySQL
_MYSQL_TYPE_MAP = {"integer": "int", "numeric": "decimal", "real": "double", "bool": "boolean"}


class MySQLGateway(RelationalGateway):
    dialect = "mysql"
    label = "MySQL"

    @property
    def location(self) -> str:
        return f"{self.settings.mysql_host}:{self.settings.mysql_port}"

    @property
    def database(self) -> str:
        return self.settings.mysql_sandbox_db

    def quote(self, name: str) -> str:
        return "`" + name.replace("`", "``") + "`"

    def _connect(self, database: str | None = None, autocommit: bool = True):
        import pymysql

        s = self.settings
        last: Exception | None = None
        for attempt in range(4):   # reintentos: Docker con poca RAM puede tardar en aceptar conexiones
            try:
                return pymysql.connect(host=s.mysql_host, port=s.mysql_port, user=s.mysql_user,
                                       password=s.mysql_password, database=database,
                                       autocommit=autocommit, charset="utf8mb4", connect_timeout=15,
                                       read_timeout=300, write_timeout=300)
            except pymysql.err.OperationalError as exc:
                last = exc
                time.sleep(2 * (attempt + 1))
        msg = last.args[1] if last is not None and len(last.args) > 1 else str(last)
        raise EngineUnavailable(
            f"No hay conexión con MySQL en {self.location}: {msg}. "
            "Verifique que los contenedores estén arriba (docker compose up -d --wait).") from last

    def ping(self) -> str:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION()")
                return f"MySQL {cur.fetchone()[0]}"
        finally:
            conn.close()

    @staticmethod
    def _err(exc: Exception) -> tuple[str, str]:
        args = getattr(exc, "args", ())
        if len(args) >= 2:
            return str(args[0]), str(args[1])
        return "", str(exc)

    def validate(self, statements: list[str]) -> list[ExecError]:
        import pymysql

        temp_db = f"poliglota_val_{uuid.uuid4().hex[:8]}"
        conn = self._connect(autocommit=False)
        errors: list[ExecError] = []
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE {self.quote(temp_db)} CHARACTER SET utf8mb4")
                cur.execute(f"USE {self.quote(temp_db)}")
                cur.execute("START TRANSACTION")
                for i, stmt in enumerate(statements, 1):
                    try:
                        cur.execute(stmt)
                        if cur.description:
                            cur.fetchall()
                    except pymysql.err.MySQLError as exc:
                        code, msg = self._err(exc)
                        errors.append(ExecError(i, stmt, msg, code))
            conn.rollback()
        finally:
            try:
                with conn.cursor() as cur:
                    cur.execute(f"DROP DATABASE IF EXISTS {self.quote(temp_db)}")
            finally:
                conn.close()
        return errors

    def materialize(self, statements: list[str]) -> list[ExecError]:
        import pymysql

        self.close()
        conn = self._connect(autocommit=True)
        errors: list[ExecError] = []
        try:
            with conn.cursor() as cur:
                cur.execute(f"DROP DATABASE IF EXISTS {self.quote(self.database)}")
                cur.execute(f"CREATE DATABASE {self.quote(self.database)} CHARACTER SET utf8mb4")
                cur.execute(f"USE {self.quote(self.database)}")
                for i, stmt in enumerate(statements, 1):
                    try:
                        cur.execute(stmt)
                        if cur.description:
                            cur.fetchall()
                    except pymysql.err.MySQLError as exc:
                        code, msg = self._err(exc)
                        errors.append(ExecError(i, stmt, msg, code))
        finally:
            conn.close()
        return errors

    def _data_connection(self):
        if self._data_conn is None:
            self._data_conn = self._connect(self.database, autocommit=True)
        return self._data_conn

    def _empty_insert(self, table: str) -> str:
        return f"INSERT INTO {self.quote(table)} () VALUES ()"

    def _adapt(self, value: Any) -> Any:
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return value

    def inspect(self) -> Schema:
        import pymysql.cursors

        conn = self._connect(autocommit=True)
        db = self.database
        schema = Schema(dialect="mysql", database=db)
        try:
            with conn.cursor(pymysql.cursors.DictCursor) as cur:
                cur.execute("SELECT TABLE_NAME AS t FROM information_schema.TABLES "
                            "WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (db,))
                for r in cur.fetchall():
                    schema.tables[r["t"]] = Table(name=r["t"])

                cur.execute(
                    "SELECT TABLE_NAME AS t, COLUMN_NAME AS c, DATA_TYPE AS dt, COLUMN_TYPE AS ct, "
                    "IS_NULLABLE AS nul, COLUMN_DEFAULT AS def, CHARACTER_MAXIMUM_LENGTH AS ml, "
                    "NUMERIC_PRECISION AS np, NUMERIC_SCALE AS ns, EXTRA AS extra, ORDINAL_POSITION AS pos "
                    "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME, ORDINAL_POSITION",
                    (db,))
                for r in cur.fetchall():
                    table = schema.tables.get(r["t"])
                    if table is None:
                        continue
                    ctype = str(r["ct"])
                    dtype = str(r["dt"]).lower()
                    dtype = _MYSQL_TYPE_MAP.get(dtype, dtype)
                    if ctype.lower().startswith("tinyint(1)"):
                        dtype = "boolean"
                    extra = str(r["extra"] or "").lower()
                    enum_values = []
                    if dtype in ("enum", "set"):
                        enum_values = [v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", ctype)]
                    table.columns.append(Column(
                        name=r["c"], data_type=dtype, column_type=ctype,
                        nullable=r["nul"] == "YES", default=r["def"],
                        max_length=int(r["ml"]) if r["ml"] is not None else None,
                        precision=int(r["np"]) if r["np"] is not None else None,
                        scale=int(r["ns"]) if r["ns"] is not None else None,
                        auto_increment="auto_increment" in extra,
                        generated="generated" in extra and "default_generated" not in extra,
                        unsigned="unsigned" in ctype.lower(),
                        enum_values=enum_values, position=int(r["pos"])))

                cur.execute(
                    "SELECT tc.TABLE_NAME AS t, tc.CONSTRAINT_NAME AS n, tc.CONSTRAINT_TYPE AS ty, "
                    "k.COLUMN_NAME AS c, k.REFERENCED_TABLE_NAME AS rt, k.REFERENCED_COLUMN_NAME AS rc "
                    "FROM information_schema.TABLE_CONSTRAINTS tc "
                    "JOIN information_schema.KEY_COLUMN_USAGE k ON k.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA "
                    " AND k.TABLE_NAME=tc.TABLE_NAME AND k.CONSTRAINT_NAME=tc.CONSTRAINT_NAME "
                    "WHERE tc.TABLE_SCHEMA=%s AND tc.CONSTRAINT_TYPE IN ('PRIMARY KEY','UNIQUE','FOREIGN KEY') "
                    "ORDER BY tc.TABLE_NAME, tc.CONSTRAINT_NAME, k.ORDINAL_POSITION", (db,))
                constraints: dict[tuple[str, str], dict] = {}
                for r in cur.fetchall():
                    key = (r["t"], r["n"])
                    entry = constraints.setdefault(key, {"type": r["ty"], "cols": [], "rt": r["rt"], "rcols": []})
                    entry["cols"].append(r["c"])
                    if r["rc"]:
                        entry["rcols"].append(r["rc"])

                cur.execute("SELECT CONSTRAINT_NAME AS n, TABLE_NAME AS t, DELETE_RULE AS d "
                            "FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=%s", (db,))
                delete_rules = {(r["t"], r["n"]): r["d"] for r in cur.fetchall()}

                for (tname, cname), entry in constraints.items():
                    table = schema.tables.get(tname)
                    if table is None:
                        continue
                    if entry["type"] == "PRIMARY KEY":
                        table.primary_key = entry["cols"]
                        table.pk_name = cname
                    elif entry["type"] == "UNIQUE":
                        table.uniques.append(UniqueConstraint(cname, entry["cols"]))
                    else:
                        table.foreign_keys.append(ForeignKey(
                            name=cname, table=tname, columns=entry["cols"], ref_table=entry["rt"],
                            ref_columns=entry["rcols"], on_delete=delete_rules.get((tname, cname), "NO ACTION")))

                try:
                    cur.execute(
                        "SELECT tc.TABLE_NAME AS t, cc.CONSTRAINT_NAME AS n, cc.CHECK_CLAUSE AS cl "
                        "FROM information_schema.CHECK_CONSTRAINTS cc "
                        "JOIN information_schema.TABLE_CONSTRAINTS tc ON tc.CONSTRAINT_SCHEMA=cc.CONSTRAINT_SCHEMA "
                        " AND tc.CONSTRAINT_NAME=cc.CONSTRAINT_NAME AND tc.CONSTRAINT_TYPE='CHECK' "
                        "WHERE cc.CONSTRAINT_SCHEMA=%s", (db,))
                    for r in cur.fetchall():
                        table = schema.tables.get(r["t"])
                        if table is not None:
                            table.checks.append(CheckConstraint(r["n"], str(r["cl"]),
                                                                _columns_in(str(r["cl"]), table)))
                except pymysql.err.MySQLError:
                    pass  # MySQL < 8.0.16 no expone CHECK_CONSTRAINTS
        finally:
            conn.close()
        return schema

    def _classify(self, exc: Exception) -> RowError:
        code, msg = self._err(exc)
        col = None
        m = re.search(r"(?:column|Field) '([^']+)'", msg)
        if m:
            col = m.group(1)
        kind = {"1048": "not_null", "1364": "not_null", "1062": "unique", "3819": "check",
                "1452": "fk", "1406": "too_long", "1264": "out_of_range", "1265": "invalid",
                "1366": "invalid", "1292": "invalid", "3140": "invalid"}.get(code, "other")
        constraint = None
        if kind == "unique":
            m = re.search(r"for key '([^']+)'", msg)
            if m:
                constraint = m.group(1).split(".")[-1]
        elif kind == "check":
            m = re.search(r"constraint '([^']+)'", msg, re.I)
            constraint = m.group(1) if m else None
        elif kind == "fk":
            m = re.search(r"CONSTRAINT `([^`]+)` FOREIGN KEY \(`([^`]+)`", msg)
            if m:
                constraint, col = m.group(1), m.group(2)
        return RowError(kind, f"[{code}] {msg}", col, constraint)


# ======================================================================= PostgreSQL
_PG_TYPE_MAP = {
    "character varying": "varchar", "character": "char", "integer": "int", "smallint": "smallint",
    "bigint": "bigint", "numeric": "decimal", "real": "float", "double precision": "double",
    "timestamp without time zone": "timestamp", "timestamp with time zone": "timestamptz",
    "time without time zone": "time", "time with time zone": "time", "boolean": "boolean",
    "text": "text", "date": "date", "bytea": "bytea", "uuid": "uuid", "json": "json",
    "jsonb": "jsonb", "interval": "interval", "inet": "inet", "money": "money", "xml": "xml",
}
_PG_UDT_BASE = {"int2": "smallint", "int4": "int", "int8": "bigint", "numeric": "decimal",
                "float4": "float", "float8": "double", "varchar": "varchar", "text": "text",
                "bpchar": "char", "bool": "boolean", "date": "date", "timestamp": "timestamp",
                "timestamptz": "timestamptz", "uuid": "uuid"}


class PostgresGateway(RelationalGateway):
    dialect = "postgres"
    label = "PostgreSQL"

    @property
    def location(self) -> str:
        return f"{self.settings.pg_host}:{self.settings.pg_port}"

    @property
    def schema_name(self) -> str:
        return self.settings.pg_schema

    def quote(self, name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def _connect(self, autocommit: bool = True, search_path: str | None = None):
        import psycopg2

        s = self.settings
        options = f"-c search_path={search_path},public" if search_path else None
        conn = None
        for attempt in range(4):   # reintentos ante arranque lento del contenedor
            try:
                conn = psycopg2.connect(host=s.pg_host, port=s.pg_port, user=s.pg_user, password=s.pg_password,
                                        dbname=s.pg_database, connect_timeout=15, options=options)
                break
            except psycopg2.OperationalError as exc:
                last = exc
                time.sleep(2 * (attempt + 1))
        if conn is None:
            exc = last
            raise EngineUnavailable(
                f"No hay conexión con PostgreSQL en {self.location}: {str(exc).strip()}. "
                "Verifique que los contenedores estén arriba (docker compose up -d --wait).") from exc
        conn.autocommit = autocommit
        return conn

    def ping(self) -> str:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW server_version")
                return f"PostgreSQL {cur.fetchone()[0]}"
        finally:
            conn.close()

    @staticmethod
    def _msg(exc: Exception) -> str:
        msg = getattr(exc, "pgerror", None) or str(exc)
        return " ".join(msg.split())

    def _run_with_savepoints(self, cur, statements: list[str]) -> list[ExecError]:
        import psycopg2

        errors: list[ExecError] = []
        for i, stmt in enumerate(statements, 1):
            cur.execute("SAVEPOINT poliglota_sp")
            try:
                cur.execute(stmt)
                cur.execute("RELEASE SAVEPOINT poliglota_sp")
            except psycopg2.Error as exc:
                errors.append(ExecError(i, stmt, self._msg(exc), exc.pgcode or ""))
                cur.execute("ROLLBACK TO SAVEPOINT poliglota_sp")
        return errors

    def validate(self, statements: list[str]) -> list[ExecError]:
        temp_schema = f"poliglota_val_{uuid.uuid4().hex[:8]}"
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE SCHEMA {self.quote(temp_schema)}")
                cur.execute(f"SET LOCAL search_path TO {self.quote(temp_schema)}, public")
                errors = self._run_with_savepoints(cur, statements)
            conn.rollback()  # PostgreSQL tiene DDL transaccional: no queda rastro
        finally:
            conn.close()
        return errors

    def materialize(self, statements: list[str]) -> list[ExecError]:
        self.close()
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(f"DROP SCHEMA IF EXISTS {self.quote(self.schema_name)} CASCADE")
                cur.execute(f"CREATE SCHEMA {self.quote(self.schema_name)}")
                cur.execute(f"SET search_path TO {self.quote(self.schema_name)}, public")
                errors = self._run_with_savepoints(cur, statements)
            conn.commit()
        finally:
            conn.close()
        return errors

    def _data_connection(self):
        if self._data_conn is None:
            self._data_conn = self._connect(autocommit=True, search_path=self.schema_name)
        return self._data_conn

    def inspect(self) -> Schema:
        conn = self._connect(autocommit=True)
        sch = self.schema_name
        schema = Schema(dialect="postgres", database=f"{self.settings.pg_database}.{sch}")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name", (sch,))
                for (t,) in cur.fetchall():
                    schema.tables[t] = Table(name=t)

                cur.execute("SELECT t.typname, e.enumlabel FROM pg_type t "
                            "JOIN pg_enum e ON e.enumtypid=t.oid "
                            "JOIN pg_namespace n ON n.oid=t.typnamespace "
                            "WHERE n.nspname IN (%s, 'public') ORDER BY t.typname, e.enumsortorder", (sch,))
                enums: dict[str, list[str]] = {}
                for typname, label in cur.fetchall():
                    enums.setdefault(typname, []).append(label)

                cur.execute(
                    "SELECT table_name, column_name, data_type, udt_name, is_nullable, column_default, "
                    "character_maximum_length, numeric_precision, numeric_scale, is_identity, is_generated, "
                    "ordinal_position FROM information_schema.columns WHERE table_schema=%s "
                    "ORDER BY table_name, ordinal_position", (sch,))
                for (t, c, dt, udt, nul, default, ml, np_, ns, ident, gen, pos) in cur.fetchall():
                    table = schema.tables.get(t)
                    if table is None:
                        continue
                    dtype = _PG_TYPE_MAP.get(dt, dt.lower())
                    enum_values: list[str] = []
                    array_of = None
                    if dt == "USER-DEFINED" and udt in enums:
                        dtype, enum_values = "enum", enums[udt]
                    elif dt == "USER-DEFINED":
                        dtype = "text"
                    elif dt == "ARRAY":
                        dtype, array_of = "array", _PG_UDT_BASE.get(udt.lstrip("_"), "text")
                    default_s = str(default) if default is not None else None
                    table.columns.append(Column(
                        name=c, data_type=dtype, column_type=udt if dt in ("USER-DEFINED", "ARRAY") else dt,
                        nullable=nul == "YES", default=default_s,
                        max_length=ml, precision=np_, scale=ns,
                        auto_increment=ident == "YES" or bool(default_s and default_s.startswith("nextval(")),
                        generated=gen == "ALWAYS", enum_values=enum_values, array_of=array_of,
                        position=pos))

                cur.execute(
                    "SELECT tc.table_name, tc.constraint_name, tc.constraint_type, k.column_name "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage k ON k.constraint_schema=tc.constraint_schema "
                    " AND k.constraint_name=tc.constraint_name AND k.table_name=tc.table_name "
                    "WHERE tc.table_schema=%s AND tc.constraint_type IN ('PRIMARY KEY','UNIQUE') "
                    "ORDER BY tc.table_name, tc.constraint_name, k.ordinal_position", (sch,))
                keys: dict[tuple[str, str], dict] = {}
                for t, name, ctype, col in cur.fetchall():
                    keys.setdefault((t, name), {"type": ctype, "cols": []})["cols"].append(col)
                for (t, name), entry in keys.items():
                    table = schema.tables.get(t)
                    if table is None:
                        continue
                    if entry["type"] == "PRIMARY KEY":
                        table.primary_key, table.pk_name = entry["cols"], name
                    else:
                        table.uniques.append(UniqueConstraint(name, entry["cols"]))

                cur.execute(
                    "SELECT rc.constraint_name, k.table_name, k.column_name, k2.table_name, k2.column_name, "
                    "rc.delete_rule FROM information_schema.referential_constraints rc "
                    "JOIN information_schema.key_column_usage k ON k.constraint_schema=rc.constraint_schema "
                    " AND k.constraint_name=rc.constraint_name "
                    "JOIN information_schema.key_column_usage k2 ON k2.constraint_schema=rc.unique_constraint_schema "
                    " AND k2.constraint_name=rc.unique_constraint_name "
                    " AND k2.ordinal_position=k.position_in_unique_constraint "
                    "WHERE rc.constraint_schema=%s ORDER BY k.table_name, rc.constraint_name, k.ordinal_position",
                    (sch,))
                fks: dict[tuple[str, str], ForeignKey] = {}
                for name, t, col, rt, rcol, rule in cur.fetchall():
                    fk = fks.get((t, name))
                    if fk is None:
                        fk = fks[(t, name)] = ForeignKey(name, t, [], rt, [], rule)
                    fk.columns.append(col)
                    fk.ref_columns.append(rcol)
                for (t, _), fk in fks.items():
                    if t in schema.tables:
                        schema.tables[t].foreign_keys.append(fk)

                cur.execute(
                    "SELECT tc.table_name, tc.constraint_name, cc.check_clause "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.check_constraints cc ON cc.constraint_schema=tc.constraint_schema "
                    " AND cc.constraint_name=tc.constraint_name "
                    "WHERE tc.table_schema=%s AND tc.constraint_type='CHECK'", (sch,))
                for t, name, clause in cur.fetchall():
                    table = schema.tables.get(t)
                    if table is None or re.fullmatch(r"\s*\w+\s+IS\s+NOT\s+NULL\s*", clause, re.I):
                        continue
                    table.checks.append(CheckConstraint(name, clause, _columns_in(clause, table)))
        finally:
            conn.close()
        return schema

    def _classify(self, exc: Exception) -> RowError:
        code = getattr(exc, "pgcode", "") or ""
        diag = getattr(exc, "diag", None)
        col = getattr(diag, "column_name", None) if diag else None
        constraint = getattr(diag, "constraint_name", None) if diag else None
        kind = {"23502": "not_null", "23505": "unique", "23514": "check", "23503": "fk",
                "22001": "too_long", "22003": "out_of_range", "22P02": "invalid", "22007": "invalid",
                "22008": "invalid", "22023": "invalid", "22P05": "invalid"}.get(code, "other")
        if kind == "fk" and not col and diag is not None:
            m = re.search(r"\(([^)]+)\)=", getattr(diag, "message_detail", "") or "")
            col = m.group(1).split(",")[0].strip() if m else None
        return RowError(kind, f"[{code}] {self._msg(exc)}", col, constraint)


def _columns_in(clause: str, table: Table) -> list[str]:
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", clause))
    return [c.name for c in table.columns if c.name in words]


def make_gateway(dialect: str, settings: Settings) -> RelationalGateway:
    return MySQLGateway(settings) if dialect == "mysql" else PostgresGateway(settings)


def to_plain(value: Any) -> Any:
    """Convierte tipos devueltos por los drivers a algo serializable para mostrar."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return value

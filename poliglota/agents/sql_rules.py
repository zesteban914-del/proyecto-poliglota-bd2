"""Validación estática (sqlglot + reglas semánticas) y correcciones deterministas de respaldo.

Las correcciones por reglas solo se usan si Gemini no está disponible o falla; el agente
principal de corrección es Gemini.
"""
from __future__ import annotations

import re

from ..sqlutils import (apply_outside_literals, created_table, head_words, referenced_tables,
                        split_statements, strip_ansi, tokenize)


# --------------------------------------------------------------------------- estática
# Sentencias que sqlglot sabe analizar: si terminan como exp.Command, tienen un error.
_ANALYZABLE = ("SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "CREATE TABLE", "ALTER TABLE",
               "DROP TABLE", "CREATE INDEX", "CREATE VIEW")

def static_validate(statements: list[str], dialect: str) -> list[str]:
    issues: list[str] = []
    try:
        import sqlglot
        from sqlglot.errors import ParseError, TokenError
    except ImportError:
        return ["sqlglot no está instalado: se omite la validación sintáctica estática"]

    import logging

    logging.getLogger("sqlglot").setLevel(logging.ERROR)
    from sqlglot import exp

    for i, stmt in enumerate(statements, 1):
        try:
            parsed = sqlglot.parse(stmt, read=dialect)
        except (ParseError, TokenError) as exc:
            first = strip_ansi(str(exc)).splitlines()[0]
            issues.append(f"Sentencia #{i} [sqlglot]: {first[:220]}")
            continue
        # Heredado del Taller de agentes (sql_reviewer.py): cuando sqlglot no entiende una
        # sentencia que sí sabe analizar (SELECT, CREATE TABLE...), la deja como "Command"
        # sin validarla. Eso indica un error de sintaxis que de otro modo pasaría inadvertido.
        for node in parsed:
            if isinstance(node, exp.Command):
                text = re.sub(r"\s+", " ", stmt).strip()
                if text.upper().startswith(_ANALYZABLE):
                    issues.append(f"Sentencia #{i} [sqlglot]: sintaxis no reconocida para "
                                  f"{dialect.upper()} en: {text[:90]}")

    defined_all = {t for t in (created_table(s, dialect) for s in statements) if t}
    defined: set[str] = set()
    for i, stmt in enumerate(statements, 1):
        name = created_table(stmt, dialect)
        for ref in referenced_tables(stmt, dialect):
            if ref == name or ref in defined:
                continue
            if ref in defined_all:
                issues.append(f"Sentencia #{i} [semántica]: referencia a la tabla '{ref}' antes de crearla")
            else:
                issues.append(f"Sentencia #{i} [semántica]: referencia a la tabla inexistente '{ref}'")
        if name:
            if name in defined:
                issues.append(f"Sentencia #{i} [semántica]: la tabla '{name}' se crea dos veces")
            defined.add(name)
    if not defined_all:
        issues.append("El script no contiene ninguna sentencia CREATE TABLE")
    return issues


# ---------------------------------------------------------------------- reglas
TYPO_FIXES: list[tuple[str, str]] = [
    (r"\b(?:VARCHR|VARCAHR|VARHCAR|VACHAR|VARCHARR|VRACHAR|VARCAR)\b", "VARCHAR"),
    (r"\b(?:INTERGER|INTEGR|INTEGET|INTEGRE|INETGER|INTERGE|INTGER)\b", "INTEGER"),
    (r"\b(?:PRIMARI|PRIMERY|PRIMAY|PRIMRY|PRIMARIY|PRIAMRY)\s+KEY\b", "PRIMARY KEY"),
    (r"\b(?:FOREING|FORIEGN|FOREGIN|FOREIGH|FORIGN|FOREIN)\s+KEY\b", "FOREIGN KEY"),
    (r"\b(?:REFERENCE|REFERNCES|REFERENCS|REFRENCES|REFERECES)\b", "REFERENCES"),
    (r"\bNOT\s+(?:NUL|NULLL|NUUL)\b", "NOT NULL"),
    (r"\b(?:DEFUALT|DEFALT|DEAFULT|DEFAUL)\b", "DEFAULT"),
    (r"\b(?:CREAT|CRATE|CRAETE)\s+TABLE\b", "CREATE TABLE"),
    (r"\b(?:TABEL|TALBE|TABL)\b", "TABLE"),
    (r"\bDECIMA\s*\(", "DECIMAL("),
    (r"\b(?:NUMERCI|NUMRIC)\b", "NUMERIC"),
    (r"\b(?:DATETIM|DATTIME)\b", "DATETIME"),
    (r"\b(?:TIMESTMP|TIMESTAPM|TIMESTAMPT)\b", "TIMESTAMP"),
    (r"\b(?:BOOLEN|BOLEAN|BOOLEANO)\b", "BOOLEAN"),
    (r"\b(?:UNIQE|UNIQUIE|UNIQEU)\b", "UNIQUE"),
    (r"\b(?:CHEK|CHECKK)\s*\(", "CHECK ("),
    (r"\bTEXTT\b", "TEXT"),
    (r"\b(?:DOUBEL)\b", "DOUBLE"),
    (r"\b(?:INSER\s+INTO|INSERT\s+INOT)\b", "INSERT INTO"),
    (r"\bVALUSE\b", "VALUES"),
]
MYSQL_ONLY_TYPOS = [(r"\b(?:AUTO_INCREMNT|AUTOINCREMENT|AUTO_INCREMET|AUTO_INCRIMENT|AUTOINCREMENTO)\b",
                     "AUTO_INCREMENT")]


def _code_fix(sql: str, dialect: str, fn) -> str:
    return apply_outside_literals(sql, fn, dialect)


def fix_typos(sql: str, dialect: str) -> str:
    rules = TYPO_FIXES + (MYSQL_ONLY_TYPOS if dialect == "mysql" else [])

    def apply(text: str) -> str:
        for pattern, repl in rules:
            text = re.sub(pattern, repl, text, flags=re.I)
        # VARCHAR(80,  -> VARCHAR(80),   (paréntesis sin cerrar)
        text = re.sub(r"\b(VARCHAR|CHAR)\s*\(\s*(\d+)\s*(?=,|\n)", r"\1(\2)", text, flags=re.I)
        # coma colgante antes de ')'
        text = re.sub(r",(\s*)\)", r"\1)", text)
        # ';' faltante entre sentencias
        text = re.sub(r"(\)[^;()\n]*)\n(\s*)(CREATE\s+(?:TABLE|TYPE|INDEX|UNIQUE)|INSERT\s+INTO|ALTER\s+TABLE)\b",
                      r"\1;\n\2\3", text, flags=re.I)
        return text

    return _code_fix(sql, dialect, apply)


def to_postgres(sql: str) -> str:
    """Convierte construcciones de MySQL que PostgreSQL no acepta."""
    sql = re.sub(r"\b(\w+)\s+ENUM\s*\(([^)]*)\)",
                 lambda m: f"{m.group(1)} VARCHAR(50) CHECK ({m.group(1)} IN ({m.group(2)}))"
                 if m.group(1).upper() != "AS" else m.group(0), sql, flags=re.I)
    sql = re.sub(r"\s+COMMENT\s*=?\s*'(?:[^']|'')*'", "", sql, flags=re.I)

    def apply(t: str) -> str:
        t = re.sub(r"\b(BIG)?INT(?:EGER)?(?:\s*\(\s*\d+\s*\))?(?:\s+UNSIGNED)?([^,\n]*?)\s+AUTO_INCREMENT\b",
                   lambda m: ("BIGSERIAL" if m.group(1) else "SERIAL") + m.group(2), t, flags=re.I)
        t = re.sub(r"\s+AUTO_INCREMENT\b(\s*=\s*\d+)?", "", t, flags=re.I)
        t = re.sub(r"\)\s*(?:ENGINE\s*=|(?:DEFAULT\s+)?CHARSET\s*=?|COLLATE\s*=|AUTO_INCREMENT\s*=)[^;]*", ")",
                   t, flags=re.I)
        t = re.sub(r"\s+UNSIGNED\b", "", t, flags=re.I)
        t = re.sub(r"\bTINYINT\s*\(\s*1\s*\)", "BOOLEAN", t, flags=re.I)
        t = re.sub(r"\b(INT|INTEGER|BIGINT|SMALLINT)\s*\(\s*\d+\s*\)", r"\1", t, flags=re.I)
        t = re.sub(r"\bTINYINT\b", "SMALLINT", t, flags=re.I)
        t = re.sub(r"\bMEDIUMINT\b", "INTEGER", t, flags=re.I)
        t = re.sub(r"\bDATETIME\b", "TIMESTAMP", t, flags=re.I)
        t = re.sub(r"\b(?:TINY|MEDIUM|LONG)TEXT\b", "TEXT", t, flags=re.I)
        t = re.sub(r"\b(?:TINY|MEDIUM|LONG)?BLOB\b", "BYTEA", t, flags=re.I)
        t = re.sub(r"\bDOUBLE\b(?!\s+PRECISION)", "DOUBLE PRECISION", t, flags=re.I)
        t = re.sub(r"\s+ON\s+UPDATE\s+CURRENT_TIMESTAMP(?:\(\))?", "", t, flags=re.I)
        t = re.sub(r",\s*(?:KEY|INDEX)\s+\w+\s*\([^)]*\)", "", t, flags=re.I)
        t = re.sub(r",(\s*)UNIQUE\s+(?:KEY|INDEX)\s+\w+\s*\(", r",\1UNIQUE (", t, flags=re.I)
        t = re.sub(r"\bIFNULL\s*\(", "COALESCE(", t, flags=re.I)
        return t

    sql = apply_outside_literals(sql, apply, "postgres")
    return _swap_ident_quotes(sql, "mysql", "`", '"')


def to_mysql(sql: str) -> str:
    """Convierte construcciones de PostgreSQL que MySQL no acepta."""
    enum_types = {m.group(1): m.group(2) for m in
                  re.finditer(r"CREATE\s+TYPE\s+(\w+)\s+AS\s+ENUM\s*\(([^)]*)\)\s*;?", sql, re.I)}
    sql = re.sub(r"CREATE\s+TYPE\s+\w+\s+AS\s+ENUM\s*\([^)]*\)\s*;?", "", sql, flags=re.I)
    for name, values in enum_types.items():
        sql = re.sub(r"(\w+\s+)%s\b" % re.escape(name), r"\1ENUM(%s)" % values.replace("\\", "\\\\"), sql)

    def apply(t: str) -> str:
        t = re.sub(r"\bBIGSERIAL\b", "BIGINT AUTO_INCREMENT", t, flags=re.I)
        t = re.sub(r"\bSMALLSERIAL\b", "SMALLINT AUTO_INCREMENT", t, flags=re.I)
        t = re.sub(r"\bSERIAL\b", "INT AUTO_INCREMENT", t, flags=re.I)
        t = re.sub(r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY(?:\s*\([^)]*\))?", "AUTO_INCREMENT",
                   t, flags=re.I)
        t = re.sub(r"::\s*[A-Za-z_]\w*(?:\s+varying)?(?:\[\])?", "", t, flags=re.I)
        t = re.sub(r"\bTIMESTAMPTZ\b|\bTIMESTAMP\s+WITH(?:OUT)?\s+TIME\s+ZONE\b", "TIMESTAMP", t, flags=re.I)
        t = re.sub(r"\bBYTEA\b", "BLOB", t, flags=re.I)
        t = re.sub(r"\bJSONB\b", "JSON", t, flags=re.I)
        t = re.sub(r"\bUUID\b(?!\s*\()", "CHAR(36)", t, flags=re.I)
        t = re.sub(r"\b\w+\s*\[\s*\]", "JSON", t)
        t = re.sub(r"\bCHARACTER\s+VARYING\b", "VARCHAR", t, flags=re.I)
        t = re.sub(r"\bgen_random_uuid\s*\(\s*\)", "(UUID())", t, flags=re.I)
        return t

    sql = apply_outside_literals(sql, apply, "mysql")
    return _swap_ident_quotes(sql, "postgres", '"', "`")


def _swap_ident_quotes(sql: str, read_dialect: str, old: str, new: str) -> str:
    out = []
    for kind, text in tokenize(sql, read_dialect):
        if kind == "ident" and text.startswith(old) and text.endswith(old) and len(text) >= 2:
            text = new + text[1:-1].replace(old * 2, old) + new
        out.append(text)
    return "".join(out)


def reorder_tables(sql: str, dialect: str) -> str:
    """Reordena los CREATE TABLE para que los padres se creen antes que los hijos."""
    stmts = split_statements(sql, dialect)
    slots = [i for i, s in enumerate(stmts) if created_table(s, dialect)]
    tables = {created_table(stmts[i], dialect): i for i in slots}
    deps = {t: {r for r in referenced_tables(stmts[i], dialect) if r in tables and r != t}
            for t, i in tables.items()}
    ordered: list[str] = []
    pending = list(tables)
    while pending:
        ready = [t for t in pending if deps[t] <= set(ordered)] or [pending[0]]
        for t in ready:
            ordered.append(t)
            pending.remove(t)
    new = list(stmts)
    for slot, table in zip(slots, ordered):
        new[slot] = stmts[tables[table]]
    if new == stmts:
        return sql
    from ..sqlutils import join_statements

    return join_statements(new, dialect)


def rule_based_fix(sql: str, dialect: str, errors: list[str]) -> tuple[str, list[str]]:
    """Aplica todas las reglas y devuelve (script, lista de reglas que cambiaron algo)."""
    applied = []
    steps = [("errores tipográficos y comas/; faltantes", lambda s: fix_typos(s, dialect)),
             ("construcciones de otro motor",
              (lambda s: to_postgres(s)) if dialect == "postgres" else (lambda s: to_mysql(s))),
             ("orden de creación padre -> hijo", lambda s: reorder_tables(s, dialect))]
    for label, fn in steps:
        try:
            new = fn(sql)
        except Exception:  # noqa: BLE001 - una regla fallida no debe detener el resto
            continue
        if new != sql:
            applied.append(label)
            sql = new
    joined = "\n".join(errors).lower()
    if dialect == "mysql" and "incompatible" in joined:
        new = re.sub(r"\bBIGINT\s+UNSIGNED\b", "INT", sql, flags=re.I)
        if new != sql:
            applied.append("tipos de FK compatibles")
            sql = new
    return sql, applied


def statement_kinds(statements: list[str], dialect: str) -> dict[str, int]:
    kinds: dict[str, int] = {}
    for s in statements:
        k = head_words(s, dialect, 2)
        kinds[k] = kinds.get(k, 0) + 1
    return kinds

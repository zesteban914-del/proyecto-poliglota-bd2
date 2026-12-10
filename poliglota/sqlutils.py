"""Utilidades léxicas para scripts SQL: tokenizar, partir sentencias, limpiar y sanear.

Se usan en varias capas (detección, validación, corrección), por eso no dependen
de ningún motor ni de la interfaz.
"""
from __future__ import annotations

import re
from typing import Callable

_DOLLAR_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
_DELIMITER_LINE = re.compile(r"^\s*DELIMITER\s+(\S+)\s*$", re.I)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def tokenize(sql: str, dialect: str | None = None) -> list[tuple[str, str]]:
    """Divide el texto en segmentos (tipo, texto).

    Tipos: code, comment, string, ident (identificador entre comillas), dollar.
    """
    out: list[tuple[str, str]] = []
    n = len(sql)
    i = 0
    code_start = 0
    hash_comments = dialect != "postgres"
    backslash = dialect != "postgres"

    def flush(upto: int) -> None:
        if upto > code_start:
            out.append(("code", sql[code_start:upto]))

    while i < n:
        c = sql[i]
        if (c == "-" and sql.startswith("--", i)) or (c == "#" and hash_comments):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            flush(i)
            out.append(("comment", sql[i:j]))
            i = code_start = j
            continue
        if c == "/" and sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            flush(i)
            out.append(("comment", sql[i:j]))
            i = code_start = j
            continue
        if c in "'\"`":
            j = i + 1
            while j < n:
                d = sql[j]
                if backslash and d == "\\" and c != "`":
                    j += 2
                    continue
                if d == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            j = min(j, n)
            if c == "'" or (c == '"' and dialect == "mysql"):
                kind = "string"
            else:
                kind = "ident"
            flush(i)
            out.append((kind, sql[i:j]))
            i = code_start = j
            continue
        if c == "$" and dialect != "mysql":
            m = _DOLLAR_RE.match(sql, i)
            if m and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_")):
                tag = m.group(0)
                j = sql.find(tag, m.end())
                j = n if j < 0 else j + len(tag)
                flush(i)
                out.append(("dollar", sql[i:j]))
                i = code_start = j
                continue
        i += 1
    flush(n)
    return out


def strip_comments(sql: str, dialect: str | None = None) -> str:
    return "".join(t for k, t in tokenize(sql, dialect) if k != "comment")


def clean_for_detection(sql: str) -> str:
    """Elimina comentarios y vacía literales de texto para que no sesguen la detección."""
    parts = []
    for kind, text in tokenize(sql, None):
        if kind == "comment":
            parts.append(" ")
        elif kind == "string":
            parts.append("''")
        elif kind == "dollar":
            parts.append(" $$ $$ ")
        else:
            parts.append(text)
    return "".join(parts)


def apply_outside_literals(sql: str, fn: Callable[[str], str], dialect: str | None = None) -> str:
    """Aplica `fn` solo a los segmentos de código (no toca textos ni comentarios)."""
    return "".join(fn(t) if k == "code" else t for k, t in tokenize(sql, dialect))


def _split_block(text: str, delimiter: str, dialect: str | None) -> list[str]:
    stmts: list[str] = []
    cur: list[str] = []
    for kind, seg in tokenize(text, dialect):
        if kind != "code":
            cur.append(seg)
            continue
        parts = seg.split(delimiter)
        for k, part in enumerate(parts):
            cur.append(part)
            if k < len(parts) - 1:
                stmt = "".join(cur).strip()
                if stmt:
                    stmts.append(stmt)
                cur = []
    stmt = "".join(cur).strip()
    if stmt:
        stmts.append(stmt)
    return stmts


def split_statements(sql: str, dialect: str | None = None) -> list[str]:
    """Parte el script en sentencias respetando comillas, comentarios, $$ y DELIMITER."""
    blocks: list[tuple[str, str]] = []
    delimiter = ";"
    buf: list[str] = []
    for line in sql.splitlines(keepends=True):
        m = _DELIMITER_LINE.match(line)
        if m and dialect != "postgres":
            blocks.append(("".join(buf), delimiter))
            buf = []
            delimiter = m.group(1)
            continue
        buf.append(line)
    blocks.append(("".join(buf), delimiter))
    stmts: list[str] = []
    for text, delim in blocks:
        stmts.extend(_split_block(text, delim, dialect))
    return [s for s in stmts if strip_comments(s, dialect).strip()]


def head_words(stmt: str, dialect: str | None = None, count: int = 4) -> str:
    body = strip_comments(stmt, dialect).strip()
    return " ".join(body.upper().split()[:count])


def join_statements(stmts: list[str], dialect: str | None = None) -> str:
    """Reconstruye un script; en MySQL usa DELIMITER para cuerpos con ';' internos."""
    out = []
    for s in stmts:
        s = s.strip().rstrip(";").rstrip()
        inner_semicolon = any(";" in t for k, t in tokenize(s, dialect) if k == "code")
        if dialect == "mysql" and inner_semicolon:
            out.append(f"DELIMITER $$\n{s}$$\nDELIMITER ;")
        else:
            out.append(s + ";")
    return "\n\n".join(out) + "\n"


_TABLE_NAME = r"((?:[`\"]?\w+[`\"]?\.)?[`\"]?\w+[`\"]?)"
CREATE_TABLE_RE = re.compile(r"\bCREATE\s+(?:TEMPORARY\s+|UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                             + _TABLE_NAME, re.I)
REFERENCES_RE = re.compile(r"\bREFERENCES\s+" + _TABLE_NAME, re.I)


def bare_name(name: str) -> str:
    name = name.split(".")[-1]
    return name.strip('`"').lower()


def created_table(stmt: str, dialect: str | None = None) -> str | None:
    body = strip_comments(stmt, dialect)
    m = CREATE_TABLE_RE.search(body)
    if m and head_words(stmt, dialect, 2).startswith("CREATE"):
        return bare_name(m.group(1))
    return None


def referenced_tables(stmt: str, dialect: str | None = None) -> list[str]:
    body = strip_comments(stmt, dialect)
    return [bare_name(m.group(1)) for m in REFERENCES_RE.finditer(body)]


DML_PREFIXES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "SELECT", "MERGE", "COPY", "WITH")


def is_dml(stmt: str, dialect: str | None = None) -> bool:
    return head_words(stmt, dialect, 1).startswith(DML_PREFIXES)


def sanitize_statements(sql: str, dialect: str) -> tuple[list[str], list[str]]:
    """Quita lo que no debe ejecutarse en el sandbox (CREATE DATABASE, USE, \\c, BEGIN...).

    Devuelve (sentencias, notas) donde notas describe cada cambio aplicado.
    """
    notes: list[str] = []
    kept_lines = []
    for line in sql.splitlines():
        if re.match(r"^\s*\\[a-zA-Z]+", line):
            notes.append(f"Se omitió el meta-comando de psql: {line.strip()}")
            continue
        kept_lines.append(line)
    stmts = split_statements("\n".join(kept_lines), dialect)

    removable = re.compile(
        r"^(CREATE\s+DATABASE|DROP\s+DATABASE|USE\s+\S+|BEGIN|START\s+TRANSACTION|COMMIT|ROLLBACK|END"
        r"|SET\s+SEARCH_PATH|SET\s+SCHEMA|ALTER\s+DATABASE)\b", re.I)
    schemas: set[str] = set()
    kept: list[str] = []
    for stmt in stmts:
        body = " ".join(strip_comments(stmt, dialect).split())
        if removable.match(body):
            notes.append(f"Se omitió (el sandbox lo gestiona la aplicación): {body[:70]}")
            continue
        m = re.match(r"^(CREATE|DROP)\s+SCHEMA\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?[`\"]?(\w+)", body, re.I)
        if m:
            schemas.add(m.group(2))
            notes.append(f"Se omitió {m.group(1).upper()} SCHEMA {m.group(2)}: las tablas se crean en el esquema sandbox")
            continue
        if re.match(r"^DROP\s+TABLE\s+(?!IF\s+EXISTS)", body, re.I):
            stmt = re.sub(r"\bDROP\s+TABLE\s+", "DROP TABLE IF EXISTS ", stmt, count=1, flags=re.I)
            notes.append("Se agregó IF EXISTS a un DROP TABLE para que sea re-ejecutable")
        kept.append(stmt)

    if dialect == "mysql":
        schemas.update(re.findall(r"^\s*USE\s+`?(\w+)`?", sql, re.I | re.M))
    schemas.add("public")
    for schema in schemas:
        pattern = re.compile(r"(?<![\w.])[`\"]?%s[`\"]?\.(?=[`\"]?\w)" % re.escape(schema), re.I)
        new_kept = [apply_outside_literals(s, lambda t: pattern.sub("", t), dialect) for s in kept]
        if new_kept != kept and schema != "public":
            notes.append(f"Se quitó el prefijo de esquema '{schema}.' de los nombres de tabla")
        kept = new_kept
    return kept, notes

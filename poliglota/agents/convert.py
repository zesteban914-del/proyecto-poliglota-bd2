"""Conversión de valores relacionales a los tipos que acepta cada motor NoSQL."""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any


def timedelta_to_time(value: timedelta) -> time:
    secs = int(value.total_seconds()) % 86400
    return time(secs // 3600, (secs % 3600) // 60, secs % 60)


def maybe_json(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def for_mongo(value: Any, data_type: str = "") -> Any:
    from bson.decimal128 import Decimal128

    if isinstance(value, Decimal):
        return Decimal128(str(value))
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, timedelta):
        return timedelta_to_time(value).isoformat()
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if data_type in ("json", "jsonb"):
        return maybe_json(value)
    if data_type == "boolean" and isinstance(value, int):
        return bool(value)
    return value


def for_neo4j(value: Any, data_type: str = "") -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, timedelta):
        return timedelta_to_time(value)
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (dict, list)) and not (isinstance(value, list) and _homogeneous(value)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if data_type == "boolean" and isinstance(value, int):
        return bool(value)
    return value


def _homogeneous(values: list) -> bool:
    return all(isinstance(v, (int, float, str, bool)) for v in values) and len({type(v) for v in values}) <= 1


CQL_TYPES = {
    "tinyint": "int", "smallint": "int", "mediumint": "int", "int": "int", "bigint": "bigint", "year": "int",
    "decimal": "decimal", "numeric": "decimal", "money": "decimal", "float": "float", "real": "float",
    "double": "double", "boolean": "boolean", "date": "date", "datetime": "timestamp", "timestamp": "timestamp",
    "timestamptz": "timestamp", "time": "time", "uuid": "uuid", "bytea": "blob", "blob": "blob",
    "tinyblob": "blob", "mediumblob": "blob", "longblob": "blob", "binary": "blob", "varbinary": "blob",
}


def cql_type(col) -> str:
    if col.is_boolean:
        return "boolean"
    if col.data_type == "int" and col.unsigned:
        return "bigint"
    if col.data_type == "bigint" and col.unsigned:
        return "varint"
    if col.data_type == "array":
        base = CQL_TYPES.get(col.array_of or "text", "text")
        return f"list<{base}>"
    return CQL_TYPES.get(col.data_type, "text")


def for_cassandra(value: Any, ctype: str) -> Any:
    if value is None:
        return None
    if ctype == "boolean":
        return bool(value)
    if ctype in ("int", "bigint", "varint"):
        return int(value)
    if ctype == "decimal":
        return value if isinstance(value, Decimal) else Decimal(str(value))
    if ctype in ("float", "double"):
        return float(value)
    if ctype == "date":
        return value.date() if isinstance(value, datetime) else value
    if ctype == "timestamp":
        if isinstance(value, datetime):
            return value.replace(tzinfo=None) if value.tzinfo else value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        return value
    if ctype == "time":
        return timedelta_to_time(value) if isinstance(value, timedelta) else value
    if ctype == "uuid":
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    if ctype == "blob":
        return bytes(value)
    if ctype.startswith("list<"):
        return list(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def cql_literal(value: Any, ctype: str) -> str:
    value = for_cassandra(value, ctype)
    if value is None:
        return "null"
    if ctype == "boolean":
        return "true" if value else "false"
    if ctype in ("int", "bigint", "varint", "decimal", "float", "double"):
        return str(value)
    if ctype == "uuid":
        return str(value)
    if ctype == "blob":
        return "0x" + value.hex()
    if ctype == "timestamp":
        return "'" + value.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if ctype in ("date", "time"):
        return "'" + value.isoformat() + "'"
    if ctype.startswith("list<"):
        inner = ctype[5:-1]
        return "[" + ", ".join(cql_literal(v, inner) for v in value) + "]"
    return "'" + str(value).replace("'", "''") + "'"


def cypher_literal(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, datetime):
        return f"datetime('{value.replace(tzinfo=None).isoformat()}')"
    if isinstance(value, date):
        return f"date('{value.isoformat()}')"
    if isinstance(value, time):
        return f"localtime('{value.isoformat()}')"
    if isinstance(value, bytes):
        return "'" + value.hex() + "'"
    if isinstance(value, list):
        return "[" + ", ".join(cypher_literal(v) for v in value) + "]"
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def safe_identifier(name: str, max_len: int = 48) -> str:
    out = re.sub(r"[^a-z0-9_]", "_", name.lower())
    if not out or out[0].isdigit():
        out = "t_" + out
    return out[:max_len]


def pascal(name: str) -> str:
    return "".join(p.capitalize() for p in re.split(r"[^A-Za-z0-9]+", name) if p) or "Nodo"


def json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return value.hex()
    try:
        from bson.decimal128 import Decimal128

        if isinstance(value, Decimal128):
            return float(value.to_decimal())
    except ImportError:
        pass
    return str(value)

"""Configuración centralizada.

Todas las credenciales se leen de variables de entorno o del archivo .env
(excluido del control de versiones). Ningún secreto vive en el código fuente.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "salidas"
EXAMPLES_DIR = BASE_DIR / "ejemplos_sql"


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # lector mínimo si python-dotenv no está instalado
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    else:
        load_dotenv(env_file, override=False)


_load_dotenv()


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    try:
        return int(_get(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    value = _get(name, "true" if default else "false").lower()
    return value in {"1", "true", "si", "sí", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    max_corrections: int
    llm_justification: bool
    min_rows: int
    max_rows: int

    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_sandbox_db: str

    pg_host: str
    pg_port: int
    pg_user: str
    pg_password: str
    pg_database: str
    pg_schema: str

    mongo_host: str
    mongo_port: int
    mongo_user: str
    mongo_password: str
    mongo_db: str

    cassandra_host: str
    cassandra_port: int
    cassandra_keyspace: str
    cassandra_container: str

    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str

    @property
    def has_gemini(self) -> bool:
        key = self.gemini_api_key
        return bool(key) and not key.lower().startswith(("pega_aqui", "tu_clave"))

    @property
    def mongo_uri(self) -> str:
        from urllib.parse import quote_plus

        if self.mongo_user:
            return (
                f"mongodb://{quote_plus(self.mongo_user)}:{quote_plus(self.mongo_password)}"
                f"@{self.mongo_host}:{self.mongo_port}/?authSource=admin&directConnection=true"
            )
        return f"mongodb://{self.mongo_host}:{self.mongo_port}/?directConnection=true"


def load_settings() -> Settings:
    min_rows = max(1, _int("MIN_REGISTROS", 1))
    max_rows = max(min_rows, _int("MAX_REGISTROS", 100))
    return Settings(
        gemini_api_key=_get("GEMINI_API_KEY"),
        gemini_model=_get("GEMINI_MODEL", "gemini-3.5-flash"),
        max_corrections=max(1, _int("MAX_CORRECCIONES", 5)),
        llm_justification=_bool("JUSTIFICACION_CON_IA", True),
        min_rows=min_rows,
        max_rows=max_rows,
        mysql_host=_get("MYSQL_HOST", "127.0.0.1"),
        mysql_port=_int("MYSQL_PORT", 3307),
        mysql_user=_get("MYSQL_USER", "root"),
        mysql_password=_get("MYSQL_ROOT_PASSWORD", _get("MYSQL_PASSWORD")),
        mysql_sandbox_db=_get("MYSQL_SANDBOX_DB", "poliglota_sandbox"),
        pg_host=_get("POSTGRES_HOST", "127.0.0.1"),
        pg_port=_int("POSTGRES_PORT", 5433),
        pg_user=_get("POSTGRES_USER", "poliglota"),
        pg_password=_get("POSTGRES_PASSWORD"),
        pg_database=_get("POSTGRES_DB", "poliglota"),
        pg_schema=_get("POSTGRES_SANDBOX_SCHEMA", "poliglota_sandbox"),
        mongo_host=_get("MONGO_HOST", "127.0.0.1"),
        mongo_port=_int("MONGO_PORT", 27017),
        mongo_user=_get("MONGO_USER", "poliglota"),
        mongo_password=_get("MONGO_PASSWORD"),
        mongo_db=_get("MONGO_DB", "poliglota"),
        cassandra_host=_get("CASSANDRA_HOST", "127.0.0.1"),
        cassandra_port=_int("CASSANDRA_PORT", 9042),
        cassandra_keyspace=_get("CASSANDRA_KEYSPACE", "poliglota"),
        cassandra_container=_get("CASSANDRA_CONTAINER", "poliglota_cassandra"),
        neo4j_uri=_get("NEO4J_URI", "bolt://127.0.0.1:7687"),
        neo4j_user=_get("NEO4J_USER", "neo4j"),
        neo4j_password=_get("NEO4J_PASSWORD"),
    )

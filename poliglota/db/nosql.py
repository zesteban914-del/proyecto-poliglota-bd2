"""Capa de conexión a los motores NoSQL (MongoDB, Cassandra, Neo4j).

Los agentes deciden el modelo; estas clases solo saben hablar con cada motor.
"""
from __future__ import annotations

import subprocess
import time
from typing import Any, Iterable

from ..config import Settings
from ..models import EngineUnavailable


# =========================================================================== MongoDB
class MongoGateway:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = None

    @property
    def location(self) -> str:
        return f"{self.settings.mongo_host}:{self.settings.mongo_port}"

    def _db(self):
        if self._client is None:
            from pymongo import MongoClient
            from pymongo.errors import PyMongoError

            last: Exception | None = None
            for attempt in range(3):   # reintentos: con poca RAM el puerto puede tardar en responder
                try:
                    self._client = MongoClient(self.settings.mongo_uri, serverSelectionTimeoutMS=15000,
                                               connectTimeoutMS=15000, socketTimeoutMS=120000)
                    self._client.admin.command("ping")
                    break
                except PyMongoError as exc:
                    last = exc
                    if self._client is not None:
                        self._client.close()
                    self._client = None
                    time.sleep(3 * (attempt + 1))
            if self._client is None:
                raise EngineUnavailable(f"No hay conexión con MongoDB en {self.location}: {last}") from last
        return self._client[self.settings.mongo_db]

    def ping(self) -> str:
        info = self._db().client.server_info()
        return f"MongoDB {info.get('version', '?')}"

    def reset_database(self) -> None:
        self._db()
        self._client.drop_database(self.settings.mongo_db)

    def insert_many(self, collection: str, documents: list[dict[str, Any]]) -> int:
        if not documents:
            self._db().create_collection(collection)
            return 0
        result = self._db()[collection].insert_many(documents, ordered=True)
        return len(result.inserted_ids)

    def create_index(self, collection: str, field: str) -> None:
        self._db()[collection].create_index(field)

    def count(self, collection: str) -> int:
        return self._db()[collection].count_documents({})

    def sample(self, collection: str, non_empty: list[str] | None = None) -> dict[str, Any] | None:
        """Documento de ejemplo; si se indican campos, prefiere uno donde esos arreglos no estén vacíos."""
        coll = self._db()[collection]
        if non_empty:
            doc = coll.find_one({"$and": [{f"{f}.0": {"$exists": True}} for f in non_empty]}) \
                or coll.find_one({"$or": [{f"{f}.0": {"$exists": True}} for f in non_empty]})
            if doc:
                return doc
        return coll.find_one()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


# ========================================================================= Cassandra
class CassandraGateway:
    """Usa cassandra-driver; si el driver no está disponible usa cqlsh dentro del contenedor."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._cluster = None
        self._session = None
        self.mode = "driver"

    @property
    def location(self) -> str:
        return f"{self.settings.cassandra_host}:{self.settings.cassandra_port}"

    def connect(self) -> None:
        if self._session is not None or self.mode == "cqlsh":
            return
        try:
            from cassandra.cluster import Cluster  # type: ignore
        except Exception:  # noqa: BLE001 - driver ausente o sin reactor compatible
            self.mode = "cqlsh"
            self._check_cqlsh()
            return
        kwargs: dict[str, Any] = {}
        try:  # Python 3.12 ya no trae asyncore: se usa el reactor asyncio del driver
            from cassandra.io.asyncioreactor import AsyncioConnection  # type: ignore

            kwargs["connection_class"] = AsyncioConnection
        except Exception:  # noqa: BLE001
            pass
        try:
            self._cluster = Cluster([self.settings.cassandra_host], port=self.settings.cassandra_port,
                                    connect_timeout=10, protocol_version=5, **kwargs)
            self._session = self._cluster.connect()
            self._session.default_timeout = 60
        except Exception as exc:  # noqa: BLE001
            self._cluster = None
            if self._cqlsh_available():
                self.mode = "cqlsh"
                return
            raise EngineUnavailable(f"No hay conexión con Cassandra en {self.location}: {exc}") from exc

    def _cqlsh_available(self) -> bool:
        try:
            self._cqlsh("SELECT release_version FROM system.local;")
            return True
        except Exception:  # noqa: BLE001
            return False

    def _check_cqlsh(self) -> None:
        try:
            self._cqlsh("SELECT release_version FROM system.local;")
        except Exception as exc:  # noqa: BLE001
            raise EngineUnavailable(
                f"Cassandra no responde ni por driver ni por cqlsh en el contenedor "
                f"{self.settings.cassandra_container}: {exc}") from exc

    def _cqlsh(self, script: str) -> str:
        proc = subprocess.run(["docker", "exec", "-i", self.settings.cassandra_container, "cqlsh"],
                              input=script, capture_output=True, text=True, timeout=600,
                              encoding="utf-8")
        if proc.returncode != 0 or "Error" in proc.stderr:
            raise RuntimeError((proc.stderr or proc.stdout).strip()[:800])
        return proc.stdout

    def ping(self) -> str:
        self.connect()
        if self.mode == "cqlsh":
            out = self._cqlsh("SELECT release_version FROM system.local;")
            return "Cassandra (cqlsh) " + " ".join(out.split()[2:3])
        row = self._session.execute("SELECT release_version FROM system.local").one()
        return f"Cassandra {row.release_version}"

    def execute(self, cql: str) -> None:
        self.connect()
        if self.mode == "cqlsh":
            self._cqlsh(cql.rstrip().rstrip(";") + ";")
        else:
            self._session.execute(cql)

    def insert_rows(self, insert_cql: str, rows: Iterable[tuple], literal_script: str) -> None:
        """Inserta con sentencia preparada (driver) o ejecuta el script literal (cqlsh)."""
        self.connect()
        if self.mode == "cqlsh":
            if literal_script.strip():
                self._cqlsh(literal_script)
            return
        prepared = self._session.prepare(insert_cql)
        for row in rows:
            self._session.execute(prepared, row)

    def count(self, keyspace: str, table: str) -> int:
        self.connect()
        cql = f"SELECT COUNT(*) FROM {keyspace}.{table}"
        if self.mode == "cqlsh":
            out = self._cqlsh(cql + ";")
            nums = [ln.strip() for ln in out.splitlines() if ln.strip().isdigit()]
            return int(nums[0]) if nums else -1
        return int(self._session.execute(cql).one()[0])

    def close(self) -> None:
        if self._cluster is not None:
            self._cluster.shutdown()
        self._cluster = self._session = None


# ============================================================================= Neo4j
class Neo4jGateway:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._driver = None

    @property
    def location(self) -> str:
        return self.settings.neo4j_uri

    def _drv(self):
        if self._driver is None:
            from neo4j import GraphDatabase

            last: Exception | None = None
            for attempt in range(3):   # reintentos: el puerto Bolt puede tardar en responder
                try:
                    self._driver = GraphDatabase.driver(
                        self.settings.neo4j_uri, auth=(self.settings.neo4j_user, self.settings.neo4j_password),
                        connection_timeout=15)
                    self._driver.verify_connectivity()
                    break
                except Exception as exc:  # noqa: BLE001
                    last, self._driver = exc, None
                    time.sleep(3 * (attempt + 1))
            if self._driver is None:
                raise EngineUnavailable(f"No hay conexión con Neo4j en {self.location}: {last}") from last
        return self._driver

    def ping(self) -> str:
        info = self._drv().get_server_info()
        return f"Neo4j {info.agent}"

    def run(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        with self._drv().session() as session:
            return [r.data() for r in session.run(cypher, **params)]

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None

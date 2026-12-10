"""Orquestador del flujo multi-agente (capa de lógica de negocio / controlador).

No conoce la interfaz: comunica el avance emitiendo eventos (dict) por un callback.
Eventos: log, phase (inicio/fin de fase), progress, result, done, error.
"""
from __future__ import annotations

import json
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .agents import (CassandraMigrationAgent, DialectDetectorAgent, GeminiClient, MongoMigrationAgent,
                     Neo4jMigrationAgent, PopulatorAgent, SQLCorrectorAgent, SchemaInspectorAgent)
from .agents.convert import json_default
from .config import OUTPUT_DIR, Settings
from .db import CassandraGateway, MongoGateway, Neo4jGateway, make_gateway
from .db.relational import RelationalGateway, MySQLGateway, PostgresGateway
from .models import PipelineError

PHASES = [
    ("deteccion", "1. Detección y corrección SQL", "Agente Detector / Corrector"),
    ("inspeccion", "2. Materialización e inspección", "Agente Inspector"),
    ("poblado", "3. Poblado sintético", "Agente Poblador"),
    ("mongodb", "4. Migración a MongoDB", "Agente MongoDB"),
    ("cassandra", "5. Migración a Cassandra", "Agente Cassandra"),
    ("neo4j", "6. Migración a Neo4j", "Agente Neo4j"),
]


@dataclass
class PipelineState:
    sql: str = ""
    source_name: str = ""
    rows: int = 10
    detection: Any = None
    correction: Any = None
    inspection: Any = None
    population: Any = None
    data: dict[str, list[dict]] = field(default_factory=dict)
    mongo: Any = None
    cassandra: Any = None
    neo4j: Any = None
    completed: set[str] = field(default_factory=set)
    output_dir: Path | None = None


class Orchestrator:
    def __init__(self, settings: Settings, emit: Callable[[dict], None]):
        self.settings = settings
        self.emit = emit
        self.llm = GeminiClient(settings)
        self.state = PipelineState()
        self.gateway: RelationalGateway | None = None

    # ----------------------------------------------------------------- API
    def load(self, sql: str, source_name: str, rows: int) -> None:
        self.close()
        self.state = PipelineState(sql=sql, source_name=source_name, rows=rows)

    def set_rows(self, rows: int) -> None:
        if not (self.settings.min_rows <= rows <= self.settings.max_rows):
            raise PipelineError(f"La cantidad debe estar entre {self.settings.min_rows} y {self.settings.max_rows}")
        if rows != self.state.rows:
            self.state.rows = rows
            for key in ("poblado", "mongodb", "cassandra", "neo4j"):
                self.state.completed.discard(key)

    def run_all(self) -> bool:
        for index in range(len(PHASES)):
            if not self.run_phase(index):
                return False
        self._log("Orquestador", "Flujo completo terminado: los cuatro destinos fueron verificados", "success")
        return True

    def run_phase(self, index: int) -> bool:
        key, title, agent = PHASES[index]
        # las migraciones NoSQL (fases 4-6) solo dependen de las tres primeras
        missing = [PHASES[i][1] for i in range(min(index, 3)) if PHASES[i][0] not in self.state.completed]
        if missing:
            self._log("Orquestador", f"Antes de '{title}' debe ejecutar: {', '.join(missing)}", "error")
            return False
        self.emit({"type": "phase", "index": index, "key": key, "title": title, "agent": agent,
                   "status": "running"})
        try:
            getattr(self, f"_phase_{key}")()
        except PipelineError as exc:
            self._fail(index, str(exc))
            return False
        except Exception as exc:  # noqa: BLE001 - se muestra en la consola de la interfaz
            self._fail(index, f"{type(exc).__name__}: {exc}")
            self._log(agent, traceback.format_exc(limit=4), "debug")
            return False
        self.state.completed.add(key)
        self._save_outputs()
        self.emit({"type": "phase", "index": index, "key": key, "title": title, "agent": agent,
                   "status": "done"})
        return True

    def check_services(self) -> list[tuple[str, bool, str]]:
        checks = [("MySQL", MySQLGateway(self.settings)), ("PostgreSQL", PostgresGateway(self.settings)),
                  ("MongoDB", MongoGateway(self.settings)), ("Cassandra", CassandraGateway(self.settings)),
                  ("Neo4j", Neo4jGateway(self.settings))]
        out = []
        for name, gw in checks:
            try:
                out.append((name, True, gw.ping()))
            except Exception as exc:  # noqa: BLE001
                out.append((name, False, str(exc)[:160]))
            finally:
                try:
                    gw.close()
                except Exception:  # noqa: BLE001
                    pass
        gem = "configurada (" + self.settings.gemini_model + ")" if self.settings.has_gemini else \
            "NO configurada: se usará el corrector por reglas"
        out.append(("Gemini API", self.settings.has_gemini, gem))
        return out

    def close(self) -> None:
        if self.gateway is not None:
            self.gateway.close()
            self.gateway = None

    # -------------------------------------------------------------- fases
    def _phase_deteccion(self) -> None:
        st = self.state
        if not st.sql.strip():
            raise PipelineError("Cargue primero un script .sql")
        st.detection = DialectDetectorAgent(self.emit).run(st.sql)
        self._result("deteccion_dialecto", st.detection.to_dict())
        self.close()
        self.gateway = make_gateway(st.detection.dialect, self.settings)
        self._log("Orquestador", f"Motor de validación: {self.gateway.ping()} ({self.gateway.location})")
        corrector = SQLCorrectorAgent(self.gateway, self.llm, self.settings.max_corrections, self.emit)
        st.correction = corrector.run(st.sql, st.detection.dialect)
        self._result("deteccion", st.correction.to_dict())

    def _phase_inspeccion(self) -> None:
        st = self.state
        st.inspection = SchemaInspectorAgent(self.gateway, self.emit).run(st.correction.statements)
        self._result("inspeccion", {"summary": st.inspection.summary_rows(),
                                    "schema": st.inspection.schema.to_dict(),
                                    "skipped_dml": st.inspection.skipped_dml})

    def _phase_poblado(self) -> None:
        st = self.state
        # Re-materializa para empezar con tablas vacías (garantiza la cantidad exacta)
        if "poblado_previo" in st.completed:
            SchemaInspectorAgent(self.gateway, self.emit).run(st.correction.statements)
        populator = PopulatorAgent(self.gateway, self.llm, self.emit)
        st.population = populator.run(st.inspection.schema, st.rows)
        st.completed.add("poblado_previo")
        if not st.population.ok:
            self._result("poblado", st.population.to_dict())
            raise PipelineError("No se logró la cantidad exacta de registros en todas las tablas")
        st.data = {name: self.gateway.fetch_rows(t) for name, t in st.inspection.schema.tables.items()}
        self._result("poblado", st.population.to_dict())

    def _phase_mongodb(self) -> None:
        gw = MongoGateway(self.settings)
        try:
            agent = MongoMigrationAgent(gw, self.llm, self.settings.llm_justification, self.emit)
            self.state.mongo = agent.run(self.state.inspection.schema, self.state.data)
        finally:
            gw.close()
        self._result("mongodb", self.state.mongo)

    def _phase_cassandra(self) -> None:
        gw = CassandraGateway(self.settings)
        try:
            agent = CassandraMigrationAgent(gw, self.llm, self.settings.llm_justification, self.emit)
            self.state.cassandra = agent.run(self.state.inspection.schema, self.state.data)
        finally:
            gw.close()
        self._result("cassandra", self.state.cassandra)

    def _phase_neo4j(self) -> None:
        gw = Neo4jGateway(self.settings)
        try:
            agent = Neo4jMigrationAgent(gw, self.llm, self.settings.llm_justification, self.emit)
            self.state.neo4j = agent.run(self.state.inspection.schema, self.state.data)
        finally:
            gw.close()
        self._result("neo4j", self.state.neo4j)

    # ------------------------------------------------------------ apoyo
    def _log(self, agent: str, msg: str, level: str = "info") -> None:
        self.emit({"type": "log", "agent": agent, "level": level, "msg": msg})

    def _result(self, key: str, data: Any) -> None:
        self.emit({"type": "result", "key": key, "data": data})

    def _fail(self, index: int, message: str) -> None:
        key, title, agent = PHASES[index]
        self._log(agent, message, "error")
        self.emit({"type": "phase", "index": index, "key": key, "title": title, "agent": agent,
                   "status": "error", "message": message})

    def _save_outputs(self) -> None:
        st = self.state
        if st.output_dir is None:
            st.output_dir = OUTPUT_DIR / datetime.now().strftime("%Y%m%d_%H%M%S")
            st.output_dir.mkdir(parents=True, exist_ok=True)
        d = st.output_dir
        try:
            (d / "script_original.sql").write_text(st.sql, encoding="utf-8")
            if st.detection:
                (d / "deteccion.json").write_text(json.dumps(st.detection.to_dict(), indent=2, ensure_ascii=False),
                                                  encoding="utf-8")
            if st.correction:
                (d / "script_corregido.sql").write_text(st.correction.corrected, encoding="utf-8")
                (d / "correccion.json").write_text(json.dumps(st.correction.to_dict(), indent=2,
                                                              ensure_ascii=False), encoding="utf-8")
            if st.inspection:
                (d / "esquema.json").write_text(json.dumps(st.inspection.schema.to_dict(), indent=2,
                                                           ensure_ascii=False, default=json_default), encoding="utf-8")
            if st.population:
                (d / "poblado.json").write_text(json.dumps(st.population.to_dict(), indent=2, ensure_ascii=False),
                                                encoding="utf-8")
            for res in (st.mongo, st.cassandra, st.neo4j):
                if res is not None:
                    (d / res.artifact_name).write_text(res.artifact, encoding="utf-8")
                    (d / f"{res.artifact_name.split('_')[0]}_resumen.json").write_text(
                        json.dumps(res.to_dict(), indent=2, ensure_ascii=False, default=json_default),
                        encoding="utf-8")
        except OSError as exc:
            self._log("Orquestador", f"No se pudieron guardar las salidas: {exc}", "warning")

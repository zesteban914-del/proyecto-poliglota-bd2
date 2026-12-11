"""Agente 1a - Detección estricta del dialecto (MySQL vs PostgreSQL).

1. Se eliminan comentarios y se vacían los literales de texto, para que palabras como
   'SERIAL' dentro de un comentario o 'ENGINE' dentro de un string no cuenten.
2. Se evalúan patrones ponderados por motor; cada patrón suma peso * min(ocurrencias, 5).
3. Gana el mayor puntaje. En empate se desempata con el revisor del Taller de agentes
   (detectar_dialecto: sus patrones + qué motor acepta el script con sqlglot).
4. Siempre se informa también el resultado del revisor del taller como verificación cruzada.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from ..sqlutils import clean_for_detection, split_statements, strip_ansi
from . import revisor_taller as taller
from .base import Agent

F = re.I | re.M

# (motor, descripción, regex, peso)
PATTERNS: list[tuple[str, str, str, int]] = [
    # ---------------------------------------------------------------- MySQL
    ("mysql", "Identificadores entre backticks `x`", r"`[^`\n]+`", 3),
    ("mysql", "AUTO_INCREMENT", r"\bAUTO_INCREMENT\b", 4),
    ("mysql", "Opción de tabla ENGINE=", r"\bENGINE\s*=\s*\w+", 5),
    ("mysql", "CHARSET / CHARACTER SET de tabla", r"\b(?:DEFAULT\s+)?CHARSET\s*=?\s*\w+|\bCHARACTER\s+SET\s+\w+", 3),
    ("mysql", "COLLATE= de tabla", r"\bCOLLATE\s*=\s*\w+", 2),
    ("mysql", "Modificador UNSIGNED", r"\bUNSIGNED\b", 3),
    ("mysql", "Tipos TINYINT/MEDIUMINT/LONGTEXT/...",
     r"\b(?:TINYINT|MEDIUMINT|TINYTEXT|MEDIUMTEXT|LONGTEXT|TINYBLOB|MEDIUMBLOB|LONGBLOB)\b", 3),
    ("mysql", "Tipo DATETIME", r"\bDATETIME\b", 2),
    ("mysql", "ENUM(...) en línea en la columna", r"\b(?!AS\b)\w+\s+ENUM\s*\(", 3),
    ("mysql", "ON UPDATE CURRENT_TIMESTAMP", r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP", 4),
    ("mysql", "Ancho de despliegue INT(n)", r"\b(?:INT|INTEGER|BIGINT|SMALLINT)\s*\(\s*\d+\s*\)", 2),
    ("mysql", "LIMIT desplazamiento, cantidad", r"\bLIMIT\s+\d+\s*,\s*\d+", 3),
    ("mysql", "Funciones IFNULL/GROUP_CONCAT/DATE_FORMAT",
     r"\b(?:IFNULL|GROUP_CONCAT|DATE_FORMAT|STR_TO_DATE|UNIX_TIMESTAMP)\s*\(", 2),
    ("mysql", "USE base_de_datos;", r"^\s*USE\s+\w+\s*;", 2),
    ("mysql", "DELIMITER", r"^\s*DELIMITER\b", 4),
    # Heredado del Taller de agentes (sql_reviewer.py).
    ("mysql", "SHOW TABLES / SHOW DATABASES", r"\bSHOW\s+(?:FULL\s+)?(?:TABLES|DATABASES|COLUMNS)\b", 3),
    ("mysql", "INSERT IGNORE / ON DUPLICATE KEY / REPLACE INTO",
     r"\bINSERT\s+IGNORE\b|\bON\s+DUPLICATE\s+KEY\b|\bREPLACE\s+INTO\b", 4),
    ("mysql", "COMMENT '...' en línea", r"\bCOMMENT\s*=?\s*''", 2),
    ("mysql", "Índice en línea KEY nombre (...)", r"(?:,|\()\s*(?:UNIQUE\s+)?KEY\s+`?\w+`?\s*\(", 2),
    ("mysql", "SET FOREIGN_KEY_CHECKS", r"\bFOREIGN_KEY_CHECKS\b", 4),
    # ----------------------------------------------------------- PostgreSQL
    ("postgres", "SERIAL / BIGSERIAL", r"\b(?:BIG|SMALL)?SERIAL\b", 5),
    ("postgres", "GENERATED ... AS IDENTITY", r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY", 5),
    ("postgres", "Casting con ::tipo", r"::\s*[A-Za-z_]\w*", 4),
    ("postgres", "Tipo JSONB", r"\bJSONB\b", 4),
    ("postgres", "Tipo BYTEA", r"\bBYTEA\b", 4),
    ("postgres", "TIMESTAMPTZ / WITH TIME ZONE", r"\bTIMESTAMPTZ\b|\bWITH(?:OUT)?\s+TIME\s+ZONE\b", 3),
    ("postgres", "CREATE TYPE ... AS ENUM", r"\bCREATE\s+TYPE\s+\w+\s+AS\s+ENUM\b", 5),
    ("postgres", "Arreglos tipo[]", r"\b(?:INT|INTEGER|TEXT|VARCHAR|BIGINT|NUMERIC|UUID)\s*\[\s*\]", 3),
    ("postgres", "LANGUAGE plpgsql", r"\bLANGUAGE\s+plpgsql\b", 5),
    ("postgres", "Cuerpos con $$", r"\$\$", 3),
    ("postgres", "RETURNING", r"\bRETURNING\b", 2),
    ("postgres", "ILIKE", r"\bILIKE\b", 3),
    ("postgres", "CREATE EXTENSION", r"\bCREATE\s+EXTENSION\b", 5),
    ("postgres", "OWNER TO", r"\bOWNER\s+TO\b", 3),
    ("postgres", "gen_random_uuid() / uuid_generate", r"\b(?:gen_random_uuid|uuid_generate_v4)\s*\(", 3),
    ("postgres", "DOUBLE PRECISION", r"\bDOUBLE\s+PRECISION\b", 1),
    ("postgres", "Tipo BOOLEAN", r"\bBOOLEAN\b", 1),
    ("postgres", "ON CONFLICT", r"\bON\s+CONFLICT\b", 4),
    ("postgres", "SET search_path", r"\bSET\s+search_path\b", 4),
    ("postgres", "COMMENT ON TABLE/COLUMN", r"\bCOMMENT\s+ON\s+(?:TABLE|COLUMN)\b", 3),
    ("postgres", "CHARACTER VARYING", r"\bCHARACTER\s+VARYING\b", 2),
    ("postgres", "nextval()", r"\bnextval\s*\(", 4),
    ("postgres", "Identificadores entre comillas dobles", r"\"\w+\"\s+(?:INT|INTEGER|VARCHAR|TEXT|SERIAL|NUMERIC)\b", 2),
    ("postgres", "INHERITS", r"\bINHERITS\b", 3),
]

RAW_PATTERNS: list[tuple[str, str, str, int]] = [
    # se evalúan sobre el texto original porque no sobreviven a la limpieza
    ("mysql", "Comentarios con #", r"^\s*#", 1),
    ("postgres", "Meta-comandos psql (\\c, \\connect)", r"^\s*\\(?:c|connect|i|set)\b", 4),
]

CAP = 5


@dataclass
class PatternHit:
    engine: str
    description: str
    count: int
    weight: int
    points: int


@dataclass
class DetectionResult:
    dialect: str
    confidence: float
    scores: dict[str, int]
    hits: list[PatternHit] = field(default_factory=list)
    method: str = "patrones ponderados"
    taller: dict = field(default_factory=dict)

    @property
    def engine_label(self) -> str:
        return "MySQL" if self.dialect == "mysql" else "PostgreSQL"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["engine_label"] = self.engine_label
        return d


class DialectDetectorAgent(Agent):
    name = "Agente Detector"

    def run(self, sql: str) -> DetectionResult:
        if not sql.strip():
            raise ValueError("El script está vacío")
        cleaned = clean_for_detection(sql)
        self.log("Comentarios eliminados y literales de texto vaciados antes de evaluar patrones")
        scores = {"mysql": 0, "postgres": 0}
        hits: list[PatternHit] = []
        for source, patterns in ((cleaned, PATTERNS), (sql, RAW_PATTERNS)):
            for engine, desc, regex, weight in patterns:
                count = len(re.findall(regex, source, F))
                if count:
                    points = weight * min(count, CAP)
                    scores[engine] += points
                    hits.append(PatternHit(engine, desc, count, weight, points))
        hits.sort(key=lambda h: (-h.points, h.engine))

        total = scores["mysql"] + scores["postgres"]
        method = "patrones ponderados"
        t_dialect, t_info = taller.detectar_dialecto(cleaned)   # revisor base del taller
        taller_info = {"dialecto": t_dialect, **t_info}
        if scores["mysql"] == scores["postgres"]:
            if t_info["puntos_mysql"] != t_info["puntos_postgres"]:
                dialect = t_dialect
                method = "empate de patrones; desempate con el revisor del Taller de agentes"
            else:
                by_parser = self._tiebreak(sql)
                dialect = by_parser or t_dialect
                method = ("empate de patrones; desempate con sqlglot por sentencia" if by_parser
                          else "empate total; regla del Taller de agentes (en empate, MySQL)")
            confidence = 0.5
        else:
            dialect = max(scores, key=scores.get)
            confidence = scores[dialect] / total if total else 0.5
        result = DetectionResult(dialect, round(confidence, 3), scores, hits, method, taller_info)
        self.log(f"Puntajes -> MySQL: {scores['mysql']} | PostgreSQL: {scores['postgres']}")
        self.log(f"Revisor base del Taller de agentes: {'MySQL' if t_dialect == 'mysql' else 'PostgreSQL'} "
                 f"({t_info['puntos_mysql']} contra {t_info['puntos_postgres']}; sqlglot acepta el script en "
                 f"MySQL: {'sí' if t_info['valido_mysql'] else 'no'}, PostgreSQL: "
                 f"{'sí' if t_info['valido_postgres'] else 'no'})"
                 + ("" if t_dialect == dialect else " - difiere del resultado ponderado"))
        for h in hits[:8]:
            self.log(f"  [{h.engine}] {h.description}: {h.count} ocurrencia(s) x{h.weight} = {h.points}")
        self.log(f"Dialecto detectado: {result.engine_label} (confianza {confidence:.0%}, {method})", "success")
        return result

    def _tiebreak(self, sql: str) -> str | None:
        try:
            import sqlglot
            from sqlglot.errors import ParseError, TokenError
        except ImportError:
            return None
        failures = {}
        for dialect in ("mysql", "postgres"):
            bad = 0
            for stmt in split_statements(sql, dialect):
                try:
                    sqlglot.parse(stmt, read=dialect)
                except (ParseError, TokenError) as exc:
                    bad += 1
                    self.log(f"sqlglot ({dialect}): {strip_ansi(str(exc)).splitlines()[0][:100]}", "debug")
            failures[dialect] = bad
        self.log(f"Desempate sqlglot (sentencias con error): {failures}")
        if failures["mysql"] == failures["postgres"]:
            return None
        return "mysql" if failures["mysql"] < failures["postgres"] else "postgres"

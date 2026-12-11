"""Agente 1b - Validación y autocorrección iterativa del script SQL.

Ciclo por iteración:
  1. Saneamiento (se quitan CREATE DATABASE, USE, BEGIN/COMMIT, \\c ...).
  2. Validación estática con sqlglot + reglas semánticas (FK hacia tablas inexistentes...).
  3. Ejecución REAL en el contenedor Docker dentro de una transacción con ROLLBACK.
  4. Si hay errores, Gemini corrige el script (respaldo: reglas deterministas) y se repite.

Parte del corrector del Taller de agentes (revisor_taller.corregir_con_ia): mismo rol en el
prompt ("Eres un DBA experto..."), mismas instrucciones base y la misma limpieza de la respuesta
(limpiar_bloques_markdown). Lo nuevo: el error real del motor en Docker y más iteraciones.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..db.relational import RelationalGateway
from ..models import PipelineError
from ..sqlutils import created_table, join_statements, sanitize_statements
from .base import Agent
from . import revisor_taller as taller
from .llm import GeminiClient, LLMUnavailable
from .sql_rules import rule_based_fix, static_validate

ENGINE_NAMES = {"mysql": "MySQL 8", "postgres": "PostgreSQL 16"}


@dataclass
class Iteration:
    number: int
    static_errors: list[str]
    engine_errors: list[str]
    action: str = ""


@dataclass
class CorrectionResult:
    dialect: str
    original: str
    corrected: str
    valid: bool
    statements: list[str] = field(default_factory=list)
    iterations: list[Iteration] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    corrected_by: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class SQLCorrectorAgent(Agent):
    name = "Agente Corrector SQL"

    def __init__(self, gateway: RelationalGateway, llm: GeminiClient, max_iterations: int = 5, emit=None):
        super().__init__(emit)
        self.gateway = gateway
        self.llm = llm
        self.max_iterations = max_iterations

    def run(self, sql: str, dialect: str) -> CorrectionResult:
        result = CorrectionResult(dialect=dialect, original=sql, corrected=sql, valid=False)
        stmts, notes = sanitize_statements(sql, dialect)
        result.notes.extend(notes)
        for n in notes:
            self.log(n)
        current = join_statements(stmts, dialect)
        self.log(f"Validando contra {self.gateway.label} en {self.gateway.location} "
                 f"(máximo {self.max_iterations} iteraciones)")

        for number in range(1, self.max_iterations + 1):
            stmts, extra_notes = sanitize_statements(current, dialect)
            for n in extra_notes:
                if n not in result.notes:
                    result.notes.append(n)
            current = join_statements(stmts, dialect)
            static = static_validate(stmts, dialect)
            engine = self.gateway.validate(stmts)   # transacción + ROLLBACK
            engine_msgs = [e.short() for e in engine]
            it = Iteration(number, static, engine_msgs)
            result.iterations.append(it)
            self.log(f"Iteración {number}: {len(stmts)} sentencias | sqlglot/semántica: {len(static)} "
                     f"| motor real: {len(engine)} error(es)",
                     "success" if not engine and not static else "warning")
            for msg in (static + engine_msgs)[:6]:
                self.log("   - " + msg, "debug")

            has_tables = any(created_table(s, dialect) for s in stmts)
            if not engine and has_tables:
                result.valid = True
                result.statements = stmts
                result.corrected = current
                if static:
                    result.warnings = [f"{s} (el motor real lo acepta; se considera falso positivo)"
                                       for s in static]
                it.action = "Validación completa: el motor ejecutó todo sin errores (y se hizo ROLLBACK)"
                self.log(it.action, "success")
                break
            if number == self.max_iterations:
                it.action = "Se alcanzó el máximo de iteraciones"
                break

            fixed, how = self._fix(current, dialect, static, engine_msgs)
            if fixed.strip() == current.strip():
                it.action = "Ningún corrector produjo cambios; se detiene el ciclo"
                self.log(it.action, "error")
                break
            it.action = f"Corregido por {how}"
            result.corrected_by.append(how)
            self.log(it.action)
            current = fixed

        result.corrected = current
        if not result.valid:
            last = result.iterations[-1] if result.iterations else None
            detail = "; ".join((last.engine_errors + last.static_errors)[:3]) if last else ""
            raise PipelineError(f"No fue posible validar el script tras {len(result.iterations)} "
                                f"iteraciones. Últimos errores: {detail}")
        return result

    # ------------------------------------------------------------------
    def _fix(self, sql: str, dialect: str, static: list[str], engine: list[str]) -> tuple[str, str]:
        errors = engine + static
        if self.llm.available:
            try:
                self.log(f"Solicitando corrección a Gemini ({self.llm.model})...")
                fixed = taller.limpiar_bloques_markdown(self.llm.generate(self._prompt(sql, dialect, errors)))
                if fixed.strip() and fixed.strip() != sql.strip():
                    return fixed + "\n", f"Gemini ({self.llm.model})"
                self.log("Gemini no propuso cambios; se intenta con reglas deterministas", "warning")
            except LLMUnavailable as exc:
                self.log(f"{exc}. Se usa el corrector por reglas.", "warning")
        else:
            self.log("GEMINI_API_KEY no configurada: se usa el corrector por reglas (respaldo)", "warning")
        fixed, applied = rule_based_fix(sql, dialect, errors)
        return fixed, "reglas deterministas (" + ", ".join(applied) + ")" if applied else "reglas"

    @staticmethod
    def _prompt(sql: str, dialect: str, errors: list[str]) -> str:
        engine = ENGINE_NAMES[dialect]
        listed = "\n".join(f"{i}. {e}" for i, e in enumerate(errors, 1)) or "(sin detalle)"
        # Prompt base del Taller de agentes, ampliado con los errores del motor real.
        return f"""Eres un DBA experto en {engine}.
Revisa y corrige el siguiente script SQL para que sea 100% válido en {engine}.
Mantén intacta la lógica original y corrige errores de sintaxis, tipos de datos incompatibles o palabras reservadas mal usadas.
Devuelve ÚNICAMENTE el código SQL corregido, sin explicaciones adicionales.

Reglas adicionales del proyecto final (el script se ejecuta de verdad en Docker):
- Mantén el dialecto {engine}; no lo conviertas a otro motor.
- Conserva todas las tablas, columnas, llaves primarias, llaves foráneas, restricciones UNIQUE/CHECK
  y sentencias INSERT; corrige solo lo necesario (errores de sintaxis, tipos mal escritos, comas,
  referencias a tablas o columnas inexistentes, tipos incompatibles entre FK y PK, valores inválidos).
- Crea las tablas padre antes que las tablas hijo.
- No incluyas CREATE DATABASE, USE, \\c, SET search_path ni BEGIN/COMMIT.
- Devuelve el script corregido completo dentro de un bloque ```sql```.

Errores detectados (validación estática con sqlglot y ejecución real en Docker con ROLLBACK):
{listed}

Script:
```sql
{sql}
```"""

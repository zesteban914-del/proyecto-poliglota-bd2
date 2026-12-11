"""
sql_reviewer.py - Taller sobre agentes (Python)

BASE DEL PROYECTO FINAL. Este es el revisor entregado en el Taller de agentes. El proyecto
final lo reutiliza: el detector, la validación estática y el corrector llaman a sus funciones
(detectar_dialecto, validar_sql, limpiar_bloques_markdown, formatear_sql). Sigue funcionando
solo, por consola:  python poliglota/agents/revisor_taller.py archivo.sql [mysql|postgres]

Revisa un script SQL en cuatro pasos:
  1. Detecta si es MySQL o PostgreSQL (patrones de texto + pruebas con el parser sqlglot).
  2. Valida la sintaxis con sqlglot.
  3. Si es valido: lo formatea y, si se pide, lo convierte al otro motor.
  4. Si tiene errores: un agente corrector (Gemini) lo repara y sqlglot
     revalida cada intento, hasta 3 veces.

Uso:
  python sql_reviewer.py                        -> captura el script por teclado
  python sql_reviewer.py archivo.sql            -> revisa un archivo
  python sql_reviewer.py archivo.sql postgres   -> revisa y convierte a PostgreSQL
"""
import getpass
import logging
import os
import re
import sys
from pathlib import Path
from typing import Literal, Optional, Tuple

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

try:
    from google import genai

    GENAI_DISPONIBLE = True
except ImportError:
    GENAI_DISPONIBLE = False

# Mejora: sqlglot imprime avisos como "Falling back to parsing as a 'Command'".
# Los silenciamos porque ese caso lo revisamos nosotros en validar_sql().
logging.getLogger("sqlglot").setLevel(logging.ERROR)

Dialecto = Literal["mysql", "postgres"]

# Mejora: la guia usa "gemini-2.5-flash", pero Google ya no lo ofrece a usuarios nuevos y
# desde el 1 de diciembre de 2026 lo redirige a "gemini-3.5-flash-lite"; por eso se usa este.
# El modelo se puede cambiar sin tocar el codigo con la variable de entorno GEMINI_MODEL.
MODELO_GEMINI = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

# Palabra que termina la captura del script por teclado.
FIN_CAPTURA = "FIN"

# Carpeta donde se guardan los scripts escritos por teclado.
# Proyecto final: los scripts por teclado se guardan en salidas/taller/ del proyecto.
CARPETA_SALIDAS = Path(__file__).resolve().parents[2] / "salidas" / "taller"

# Patrones característicos para distinguir MySQL de PostgreSQL incluso con errores de sintaxis
PATRONES_MYSQL = [
    r"`[^`]+`",                      # Identificadores con backticks
    r"\bAUTO_INCREMENT\b",           # Autoincremento MySQL
    r"\bENGINE\s*=\s*\w+",           # ENGINE=InnoDB / MyISAM
    r"\bDEFAULT\s+CHARSET\b",        # DEFAULT CHARSET=utf8mb4
    r"\bUNSIGNED\b",                 # Enteros sin signo
    r"\b(TINYINT|MEDIUMINT|LONGTEXT|DATETIME)\b",
    r"\bIFNULL\s*\(",                # Función IFNULL
    r"\bLIMIT\s+\d+\s*,\s*\d+",      # LIMIT offset, count
    r"\bSHOW\s+(TABLES|DATABASES)\b",
    r"\bUSE\s+[`'\"]?\w+[`'\"]?\s*;",
]

PATRONES_POSTGRES = [
    r"\b(SMALLSERIAL|SERIAL|BIGSERIAL)\b",
    r"::[a-zA-Z_]\w*",               # Operador de cast ::tipo
    r"\bILIKE\b",                    # Búsqueda insensible a mayúsculas
    r"\bRETURNING\b",                # Clausula RETURNING
    r"\b(JSONB|BYTEA|TIMESTAMPTZ|UUID)\b",
    r"\bGENERATED\s+(ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b",
    r"\bON\s+CONFLICT\b",            # Upsert en PostgreSQL
    r"\bCREATE\s+EXTENSION\b",
    r"\$\$.*?\$\$",                  # Bloques dollar-quoted (PL/pgSQL)
    r"\bVARCHAR\s*\(\d+\)\s*\[\]",   # Arrays nativos
]

# Mejora: cuando sqlglot no entiende una sentencia, la guarda como "Command" sin validarla.
# Estas sentencias sqlglot si las sabe analizar, asi que si terminan como "Command"
# es porque tienen un error de sintaxis (o son de otro motor).
SENTENCIAS_ANALIZABLES = (
    "SELECT", "INSERT", "UPDATE", "DELETE", "WITH",
    "CREATE TABLE", "ALTER TABLE", "DROP TABLE", "CREATE INDEX", "CREATE VIEW",
)


def detectar_dialecto(sql: str) -> Tuple[Dialecto, dict]:
    """
    Detecta si un script SQL pertenece a MySQL o PostgreSQL combinando
    heurísticas léxicas y pruebas de parseo con sqlglot.
    """
    puntos_mysql = sum(
        1 for patron in PATRONES_MYSQL if re.search(patron, sql, re.IGNORECASE | re.DOTALL)
    )
    puntos_postgres = sum(
        1 for patron in PATRONES_POSTGRES if re.search(patron, sql, re.IGNORECASE | re.DOTALL)
    )

    valido_mysql, _ = validar_sql(sql, "mysql")
    valido_postgres, _ = validar_sql(sql, "postgres")

    if valido_mysql and not valido_postgres:
        puntos_mysql += 2
    elif valido_postgres and not valido_mysql:
        puntos_postgres += 2

    detalles = {
        "puntos_mysql": puntos_mysql,
        "puntos_postgres": puntos_postgres,
        "valido_mysql": valido_mysql,
        "valido_postgres": valido_postgres,
    }

    dialecto: Dialecto = "postgres" if puntos_postgres > puntos_mysql else "mysql"
    return dialecto, detalles


def validar_sql(sql: str, dialecto: Dialecto) -> Tuple[bool, Optional[str]]:
    """Valida la sintaxis de un script SQL bajo un dialecto específico."""
    try:
        sentencias = sqlglot.parse(sql, read=dialecto)
    # Mejora: un texto con comillas sin cerrar lanza TokenError, que NO es un ParseError;
    # sin esto el programa se caia en lugar de reportar el error.
    except (ParseError, TokenError) as e:
        return False, limpiar_mensaje_error(str(e))

    sentencias = [
        s for s in sentencias if s is not None and not isinstance(s, getattr(exp, "Semicolon", ()))
    ]
    if not sentencias:
        return False, "El script está vacío o no contiene sentencias SQL válidas."

    # Mejora: detectar las sentencias que sqlglot no pudo analizar (ver SENTENCIAS_ANALIZABLES).
    for sentencia in sentencias:
        if isinstance(sentencia, exp.Command):
            texto = re.sub(r"\s+", " ", sentencia.sql(dialect=dialecto)).strip()
            if texto.upper().startswith(SENTENCIAS_ANALIZABLES):
                return False, f"Sintaxis no reconocida para {dialecto.upper()} en: {texto[:90]}"

    return True, None


def limpiar_mensaje_error(mensaje: str) -> str:
    """
    Mejora: sqlglot subraya el punto del error con codigos de color de consola (ANSI),
    que en Windows pueden verse como basura y que no le sirven a Gemini.
    Se cambian por marcas visibles: >>>texto_con_error<<<
    """
    mensaje = re.sub(r"\x1b\[4m(.*?)\x1b\[0m", r">>>\1<<<", mensaje, flags=re.DOTALL)
    return re.sub(r"\x1b\[[0-9;]*m", "", mensaje)


def formatear_sql(sql: str, origen: Dialecto, destino: Optional[Dialecto] = None) -> str:
    """Formatea un script válido y, si se indica destino, lo transpila de dialecto."""
    destino_final = destino or origen
    sentencias = sqlglot.transpile(
        sql,
        read=origen,
        write=destino_final,
        pretty=True,
    )
    return ";\n\n".join(s.strip() for s in sentencias if s.strip()) + ";"


def limpiar_bloques_markdown(texto: str) -> str:
    """Extrae únicamente el código SQL si el modelo lo devuelve dentro de bloques ```sql."""
    match = re.search(r"```(?:sql)?\s*(.*?)```", texto, re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else texto.strip()


def corregir_con_ia(
    sql: str,
    dialecto: Dialecto,
    error_sintaxis: Optional[str],
    max_reintentos: int = 3,
) -> Tuple[str, bool, Optional[str]]:
    """
    Envia el script con errores a Gemini para repararlo y valida cada intento
    con sqlglot hasta obtener un script sintácticamente correcto.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not GENAI_DISPONIBLE or not api_key:
        return sql, False, "GEMINI_API_KEY no configurada o paquete google-genai no instalado."

    client = genai.Client(api_key=api_key)
    sql_actual = sql
    ultimo_error = error_sintaxis

    for intento in range(1, max_reintentos + 1):
        prompt = f"""Eres un DBA experto en {dialecto.upper()}.
Revisa y corrige el siguiente script SQL para que sea 100% válido en {dialecto.upper()}.
Mantén intacta la lógica original y corrige errores de sintaxis, tipos de datos incompatibles o palabras reservadas mal usadas.
Devuelve ÚNICAMENTE el código SQL corregido, sin explicaciones adicionales.

Error detectado por el parser:
{ultimo_error or 'Ninguno (revisar buenas prácticas y compatibilidad de dialecto).'}

Script SQL:
```sql
{sql_actual}
```"""

        print(f"  [Intento {intento}/{max_reintentos}] Consultando a Gemini ({MODELO_GEMINI})...")
        # Mejora: si falla la conexion, la clave o el modelo, se informa sin cerrar el programa de golpe.
        try:
            respuesta = client.models.generate_content(
                model=MODELO_GEMINI,
                contents=prompt,
            )
        except Exception as e:  # noqa: BLE001 - cualquier fallo de la API se reporta igual
            return sql_actual, False, f"Error al llamar a Gemini: {e}"

        sql_candidato = limpiar_bloques_markdown(respuesta.text or "")
        es_valido, nuevo_error = validar_sql(sql_candidato, dialecto)

        if es_valido:
            return formatear_sql(sql_candidato, dialecto), True, None

        sql_actual = sql_candidato
        ultimo_error = nuevo_error
        print(f"  [Reintento {intento}/{max_reintentos}] Aún hay errores: {nuevo_error}")

    return sql_actual, False, ultimo_error


def pedir_api_key_si_falta() -> None:
    """Mejora: si no hay GEMINI_API_KEY, permite escribirla por teclado (oculta) solo para esta ejecucion."""
    if os.getenv("GEMINI_API_KEY") or not GENAI_DISPONIBLE or not sys.stdin.isatty():
        return
    print("No hay GEMINI_API_KEY configurada; sin ella el agente no puede corregir el script.")
    clave = getpass.getpass("Pegue su GEMINI_API_KEY (no se verá al escribir) o presione Enter para omitir: ").strip()
    if clave:
        os.environ["GEMINI_API_KEY"] = clave


def revisar_y_corregir_script(
    ruta_entrada: str,
    dialecto_destino: Optional[Dialecto] = None,
    ruta_salida: Optional[str] = None,
) -> None:
    """Flujo completo: lectura, detección, validación, corrección y guardado."""
    archivo = Path(ruta_entrada)
    if not archivo.exists():
        print(f"Error: no se encontró el archivo '{ruta_entrada}'.")
        sys.exit(1)

    # Mejora: "utf-8-sig" quita la marca BOM que agrega el Bloc de notas de Windows.
    sql_original = archivo.read_text(encoding="utf-8-sig")

    # 1. Detectar dialecto
    dialecto_detectado, detalles = detectar_dialecto(sql_original)
    print(f"Archivo analizado : {archivo.name}")
    print(f"Dialecto detectado: {dialecto_detectado.upper()} {detalles}")

    # 2. Validar sintaxis
    es_valido, error = validar_sql(sql_original, dialecto_detectado)

    if es_valido:
        print("Estado inicial    : Sintaxis válida.")
        sql_final = formatear_sql(sql_original, dialecto_detectado, dialecto_destino)
        if dialecto_destino and dialecto_destino != dialecto_detectado:
            print(f"Conversión        : Transpilado de {dialecto_detectado.upper()} a {dialecto_destino.upper()}.")
    else:
        print(f"Estado inicial    : Error de sintaxis detectado -> {error}")
        print("Acción            : Ejecutando agente corrector...")
        pedir_api_key_si_falta()
        sql_corregido, exito, error_final = corregir_con_ia(
            sql_original, dialecto_detectado, error
        )

        if not exito:
            print(f"No fue posible corregir automáticamente el script: {error_final}")
            sys.exit(1)

        print("Estado final      : Script corregido y validado correctamente.")
        sql_final = (
            formatear_sql(sql_corregido, dialecto_detectado, dialecto_destino)
            if dialecto_destino
            else sql_corregido
        )

    # 3. Guardar resultado
    destino_archivo = (
        Path(ruta_salida)
        if ruta_salida
        else archivo.with_name(f"{archivo.stem}_corregido.sql")
    )
    destino_archivo.write_text(sql_final + "\n", encoding="utf-8")
    print(f"Archivo guardado  : {destino_archivo}")

    # Mejora: mostrar tambien el resultado en pantalla.
    print("\n----- Script resultante -----")
    print(sql_final)
    print("-----------------------------")


# ---------------------------------------------------------------------------
# Captura del script por teclado (requisito de la entrega)
# ---------------------------------------------------------------------------
def capturar_por_teclado() -> str:
    """Lee el script SQL linea por linea hasta que el usuario escribe FIN."""
    print("Escriba o pegue su script SQL.")
    print(f"Cuando termine, escriba {FIN_CAPTURA} en una línea sola y presione Enter.\n")
    lineas = []
    while True:
        try:
            linea = input(f"{len(lineas) + 1:>3}| ")
        except EOFError:  # Ctrl+Z y Enter (Windows) o Ctrl+D (Linux/macOS)
            break
        if linea.strip().upper() == FIN_CAPTURA:
            break
        lineas.append(linea)
    return "\n".join(lineas).strip()


def preguntar_destino() -> Optional[Dialecto]:
    """Pregunta si se quiere convertir el resultado a otro motor."""
    try:
        respuesta = input("\n¿Convertir el resultado a otro motor? [Enter = no | mysql | postgres]: ")
    except EOFError:
        return None
    respuesta = respuesta.strip().lower()
    return respuesta if respuesta in ("mysql", "postgres") else None  # type: ignore[return-value]


def modo_teclado() -> None:
    """Captura el script por teclado, lo guarda en salidas/ y lo revisa."""
    print("=== Revisor de SQL con agente corrector (captura por teclado) ===\n")
    sql = capturar_por_teclado()
    if not sql:
        print("No se escribió ningún script.")
        sys.exit(1)

    destino = preguntar_destino()

    CARPETA_SALIDAS.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA_SALIDAS / "script_teclado.sql"
    ruta.write_text(sql + "\n", encoding="utf-8")
    print(f"\nScript capturado guardado en: {ruta}\n")

    revisar_y_corregir_script(str(ruta), dialecto_destino=destino)


if __name__ == "__main__":
    # Evita que un caracter raro en el SQL rompa la impresion en la consola de Windows.
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(errors="replace")
        except AttributeError:
            pass

    # Mejora: sin argumentos ya no muestra solo el "Uso", sino que captura el script por teclado.
    if len(sys.argv) < 2:
        modo_teclado()
        sys.exit(0)

    archivo_sql = sys.argv[1]
    destino: Optional[Dialecto] = None
    if len(sys.argv) >= 3 and sys.argv[2].lower() in ("mysql", "postgres"):
        destino = sys.argv[2].lower()  # type: ignore

    revisar_y_corregir_script(archivo_sql, dialecto_destino=destino)

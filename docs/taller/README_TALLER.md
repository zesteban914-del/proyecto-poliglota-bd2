# Taller sobre agentes — Revisor de SQL con agente corrector

Script en Python que revisa un script SQL:

1. **Detecta** si es de **MySQL** o de **PostgreSQL**.
2. **Valida** la sintaxis con la librería `sqlglot`.
3. Si es válido, lo **formatea** y, si se pide, lo **convierte** al otro motor.
4. Si tiene errores, un **agente corrector** (la IA Gemini de Google) lo repara, y `sqlglot` **revalida** cada intento, hasta 3 veces.

El script SQL se puede **escribir por teclado** (requisito de la entrega) o leer desde un archivo `.sql`.

## Contenido de la carpeta

```
Taller_Agentes/
├── sql_reviewer.py          # El programa
├── revisar_sql.bat          # Doble clic: abre el programa en modo teclado
├── requirements.txt         # Librerías: sqlglot y google-genai
├── ejemplos/
│   ├── 01_mysql_valido.sql
│   ├── 02_postgres_valido.sql
│   ├── 03_mysql_con_errores.sql
│   └── 04_postgres_con_errores.sql
└── salidas/                 # Aquí quedan los scripts escritos por teclado (se crea sola)
```

## 1. Instalación

```powershell
pip install -r requirements.txt
```

(Es lo mismo que `pip install sqlglot google-genai`, como dice la guía.)

### Clave de Gemini (para que el agente pueda corregir)

1. Entre a **aistudio.google.com/apikey** con su cuenta de Google y acepte los términos.
2. Pulse **"Create API key"** y copie la clave. A los usuarios nuevos AI Studio les crea un proyecto automáticamente. El nivel gratuito tiene límites de uso, pero alcanza de sobra para este taller.
3. En PowerShell, antes de ejecutar el programa:

```powershell
$env:GEMINI_API_KEY="su_api_key_aqui"
```

Si no la configura, el programa se la **pide por teclado** cuando encuentra errores (no se ve al escribirla y solo dura esa ejecución). Sin clave el programa igual detecta el motor, reporta el error exacto y formatea o convierte los scripts válidos.

**No ponga la clave dentro del código, del ZIP ni del video.** Si se filtra, bórrela en la misma página y cree otra.

**Modelo:** la guía usa `gemini-2.5-flash`, pero Google ya no lo ofrece a usuarios nuevos y desde el 1 de diciembre de 2026 lo redirige a `gemini-3.5-flash-lite`. Por eso el programa usa `gemini-3.5-flash-lite`. Para usar otro modelo sin tocar el código: `$env:GEMINI_MODEL="nombre-del-modelo"`.

## 2. Cómo usarlo

### a) Escribiendo el script por teclado

```powershell
python sql_reviewer.py
```

(o doble clic en `revisar_sql.bat`)

1. Escriba o pegue el script SQL, línea por línea.
2. Para terminar, escriba **`FIN`** en una línea sola y presione Enter.
3. Responda si quiere convertirlo a otro motor (`mysql`, `postgres` o Enter para no convertir).

El script escrito se guarda en `salidas/script_teclado.sql` y el resultado en `salidas/script_teclado_corregido.sql`.

### b) Desde un archivo

```powershell
python sql_reviewer.py ejemplos\01_mysql_valido.sql
python sql_reviewer.py ejemplos\01_mysql_valido.sql postgres     # revisa y convierte a PostgreSQL
python sql_reviewer.py ejemplos\03_mysql_con_errores.sql         # activa el agente corrector
```

El resultado se guarda al lado del archivo, con el nombre `<archivo>_corregido.sql`, y también se muestra en pantalla.

### Resultados con los ejemplos

| Ejemplo | Motor detectado | Qué pasa |
|---|---|---|
| `01_mysql_valido.sql` | MySQL (11 puntos contra 0) | Sintaxis válida → lo formatea |
| `02_postgres_valido.sql` | PostgreSQL (6 contra 0) | Sintaxis válida → lo formatea |
| `03_mysql_con_errores.sql` | MySQL (6 contra 0) | Error: falta una coma (línea 7) → agente corrector |
| `04_postgres_con_errores.sql` | PostgreSQL (4 contra 0) | Error: falta una coma (línea 6) → agente corrector |

## 3. Cómo funciona por dentro (para la exposición)

```
  Script SQL (teclado o archivo)
            │
            ▼
  detectar_dialecto()  ── patrones de texto + prueba con el parser ──► MySQL o PostgreSQL
            │
            ▼
  validar_sql()  ── sqlglot intenta convertir el texto en un árbol (AST)
            │
     ┌──────┴───────┐
  válido          con error
     │               │
     ▼               ▼
  formatear_sql()   corregir_con_ia()  ◄─────────────┐
  (formato y        1. Le envía a Gemini el script     │
   conversión)         + el error exacto del parser    │
     │              2. Gemini responde con SQL nuevo   │
     │              3. validar_sql() lo revisa ────────┘ si sigue mal (máx. 3 veces)
     │               │ si quedó bien
     ▼               ▼
  Guarda <archivo>_corregido.sql y lo muestra en pantalla
```

### Paso 1 — `detectar_dialecto()`: ¿MySQL o PostgreSQL?

Funciona por **puntos**:

- Busca **patrones típicos** de cada motor con expresiones regulares (`re.search`). Cada patrón encontrado suma 1 punto.
  - MySQL: `` `backticks` ``, `AUTO_INCREMENT`, `ENGINE=InnoDB`, `UNSIGNED`, `IFNULL(`, `LIMIT 0, 10`, `SHOW TABLES`…
  - PostgreSQL: `SERIAL`, `::tipo`, `ILIKE`, `RETURNING`, `JSONB`, `ON CONFLICT`, `$$ … $$`…
- Luego intenta **analizar el script con los dos motores**. Si solo es válido en uno, ese motor gana **2 puntos extra**.
- Gana el que tenga más puntos. **En empate elige MySQL.**

Como los patrones son solo búsquedas de texto, detecta el motor **aunque el script tenga errores**.

### Paso 2 — `validar_sql()`: ¿la sintaxis es correcta?

`sqlglot.parse()` lee el texto y lo convierte en un **árbol de sintaxis (AST)**, igual que hace el motor de base de datos antes de ejecutar algo. Si no puede, lanza un error con la **línea y columna exactas** (`Expecting ). Line 7, Col: 10.`). No necesita conectarse a ninguna base de datos.

### Paso 3 — `formatear_sql()`: formato y conversión

`sqlglot.transpile()` toma el árbol y lo vuelve a escribir como texto, ordenado (`pretty=True`) y en el motor de destino. Por ejemplo, `IFNULL(x, y)` pasa a `COALESCE(x, y)` y `LIMIT 5, 10` pasa a `LIMIT 10 OFFSET 5`.

### Paso 4 — `corregir_con_ia()`: el agente

Esto es lo que lo convierte en un **agente** y no en un simple chat con IA:

| Parte del agente | En el código |
|---|---|
| **Objetivo** | Obtener un script que `sqlglot` acepte como válido |
| **Percibe** | Lee el error exacto que dio el parser |
| **Razona y actúa** | Gemini propone una versión corregida del script |
| **Verifica con una herramienta** | `validar_sql()` revisa la propuesta: no le cree a la IA, la comprueba |
| **Ciclo con retroalimentación** | Si sigue mal, le vuelve a enviar el script con el **error nuevo**, hasta 3 intentos |

Otros detalles que conviene explicar:

- **El prompt** le da un rol ("Eres un DBA experto en MySQL"), le pide mantener la lógica y devolver **solo** el código.
- **`limpiar_bloques_markdown()`**: los modelos suelen responder con el código dentro de ` ```sql … ``` `. Esta función extrae solo el SQL.
- **Por qué 3 intentos:** el parser solo reporta **el primer error**. Si el script tiene dos errores, en el segundo intento Gemini recibe el siguiente. Además, el límite evita un ciclo infinito (y gastar la cuota de la API).
- **Sin clave** de Gemini, la función devuelve el script sin cambios e informa el motivo.

### `revisar_y_corregir_script()`: el que organiza todo

Lee el archivo, llama a los pasos 1 a 4 en orden, guarda el resultado como `<archivo>_corregido.sql` y lo muestra en pantalla.

### Captura por teclado: `capturar_por_teclado()`, `preguntar_destino()` y `modo_teclado()`

Leen el script con `input()` línea por línea hasta que el usuario escribe `FIN`. También se puede terminar con Ctrl+Z y Enter, que produce un `EOFError`. El script se guarda en `salidas/script_teclado.sql` y se revisa con el mismo flujo que un archivo.

## 4. Cambios respecto al código de la guía

En el código, cada cambio está marcado con un comentario `# Mejora:`.

| Cambio | Por qué |
|---|---|
| **Captura del script por teclado** (sin argumentos) | Lo pide la entrega. Antes, sin argumentos solo mostraba "Uso: …" |
| Se atrapa también `TokenError` | Un texto con una comilla sin cerrar (`'hola`) lanza `TokenError`, que no es un `ParseError`, y el programa se caía |
| Se revisan las sentencias que `sqlglot` deja como `Command` | Cuando `sqlglot` no entiende un `CREATE TABLE`, `SELECT`, etc., a veces lo deja como "comando" sin validarlo y un script con errores pasaba como válido |
| `limpiar_mensaje_error()` | `sqlglot` subraya el error con códigos de color que en Windows se ven como basura; se cambian por `>>>error<<<` |
| `try/except` al llamar a Gemini | Con la clave mala o sin internet, el programa lo informa en vez de cerrarse con un error largo |
| Pide la API key por teclado si falta | Para no tener que configurar la variable de entorno en cada consola |
| Modelo `gemini-3.5-flash-lite`, configurable con `GEMINI_MODEL` | Google ya no ofrece `gemini-2.5-flash` a usuarios nuevos y lo redirige a ese modelo desde el 1/12/2026 |
| Lee el archivo con `utf-8-sig` | El Bloc de notas de Windows agrega una marca invisible (BOM) al inicio que confundía al parser |
| Muestra el resultado en pantalla | Antes solo lo guardaba en el archivo |
| Se silencian los avisos internos de `sqlglot` | Llenaban la pantalla con mensajes en inglés |

## 5. Limitaciones (para responder con honestidad si preguntan)

- **La conversión entre motores no es perfecta.** `sqlglot` convierte bien las consultas, pero en la creación de tablas deja cosas sin traducir. Por ejemplo, de MySQL a PostgreSQL deja `UINT` y `ENGINE=InnoDB` y quita `AUTO_INCREMENT`; de PostgreSQL a MySQL deja `SERIAL`, `JSONB` y `RETURNING`. El resultado se debe revisar.
- **Al formatear, `sqlglot` reescribe algunas cosas**: en PostgreSQL cambia `SERIAL` por `INT GENERATED BY DEFAULT AS IDENTITY`, que es equivalente.
- **El parser se detiene en el primer error**; por eso el agente puede necesitar varios intentos.
- `sqlglot` es más permisivo que el motor real. Por ejemplo, acepta una coma de más al final de las columnas de un `CREATE TABLE`, cosa que MySQL rechaza.
- Si el script no tiene nada característico de ningún motor (por ejemplo, `SELECT * FROM t;`), hay empate y elige MySQL.
- La IA podría cambiar la lógica del script aunque se le pida que no lo haga. Por eso el resultado se valida, pero conviene revisarlo.

## 6. Entrega

- Subir como **`Taller_agentes_<Nombre del integrante que lo sube>`**.
- Subir el **link del video**.
- Sustentación **oral**: explicar cómo funciona internamente (sección 3).

### Guion sugerido para el video (5 a 7 minutos)

1. **Presentación (30 s):** qué hace el programa y qué librerías usa (`sqlglot` y `google-genai`).
2. **Instalación (30 s):** `pip install -r requirements.txt` y la variable `GEMINI_API_KEY`.
3. **Demo 1 — por teclado (1 min):** `python sql_reviewer.py`, pegar una consulta MySQL con `IFNULL` y `LIMIT 5, 10`, escribir `FIN` y convertirla a `postgres`. Mostrar el `COALESCE` y el `OFFSET`.
4. **Demo 2 — el agente (1,5 min):** `python sql_reviewer.py ejemplos\03_mysql_con_errores.sql`. Mostrar el error con línea y columna, los intentos de Gemini y el script corregido.
5. **Explicación del código (2,5 min):** recorrer `detectar_dialecto` (los puntos), `validar_sql` (el AST), `formatear_sql` (transpile) y `corregir_con_ia` (el ciclo del agente: percibe, actúa, verifica y repite).
6. **Cierre (30 s):** limitaciones y por qué se valida lo que responde la IA.

### Preguntas que podría hacer el profesor

- **¿Por qué es un agente y no solo una llamada a la IA?** Porque tiene un objetivo, usa una herramienta (el parser) para comprobar su propio resultado y repite con la retroalimentación del error hasta lograrlo o agotar los intentos.
- **¿Por qué no confiar directamente en lo que responde Gemini?** Porque un modelo de lenguaje puede equivocarse. `sqlglot` es determinista: siempre da la misma respuesta para el mismo texto.
- **¿Qué es un AST?** Es la representación en forma de árbol de la sentencia (por ejemplo, un SELECT con sus columnas, su FROM y su WHERE). Si el texto no se puede convertir en árbol, la sintaxis está mal.
- **¿Qué pasa si no hay API key?** Igual detecta el motor, reporta el error exacto y formatea o convierte los scripts válidos; solo no puede corregir.
- **¿Por qué en empate elige MySQL?** Por la condición `"postgres" if puntos_postgres > puntos_mysql else "mysql"`: PostgreSQL necesita tener más puntos.

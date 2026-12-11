# Informe técnico de evidencias — Proyecto Persistencia Políglota

**Asignatura:** Bases de Datos II · **Docente:** Manolo Pájaro Borras
**Integrante(s):** _escriba aquí su nombre completo_
**Repositorio:** https://github.com/zesteban914-del/proyecto-poliglota-bd2
**Video (3–5 min):** _pegue aquí el enlace del video_

> Todas las capturas son de una ejecución real del 10 de diciembre de 2026, con los cinco motores en
> Docker y Gemini (`gemini-3.5-flash`). Las salidas completas de esa corrida (script corregido,
> esquema, modelos CQL/Cypher/JSON y justificaciones) se guardan en `salidas/<fecha_hora>/`.

---

## 1. Arquitectura

La aplicación está organizada en capas (MVC):

| Capa | Archivos | Responsabilidad |
|---|---|---|
| **Vista** | `poliglota/gui/main_window.py` (Tkinter) | Carga el script, pide N registros (rango validado 1–100), muestra la consola y 8 pestañas de resultados. Nunca se conecta a una base de datos. |
| **Controlador** | `poliglota/orchestrator.py` | Ejecuta las 6 fases en un **hilo de fondo** y envía eventos a una cola; la ventana la lee cada 100 ms, por eso no se congela. |
| **Agentes** | `poliglota/agents/` | Detector, Corrector (con Gemini), Inspector, Poblador y los agentes MongoDB, Cassandra y Neo4j. Detector y Corrector se construyen sobre el revisor del Taller de agentes (`revisor_taller.py`, sección 9). |
| **Acceso a datos** | `poliglota/db/relational.py`, `poliglota/db/nosql.py` | Conexión a los 5 motores, con reintentos. |
| **Infraestructura** | `docker-compose.yml` | MySQL 8.4, PostgreSQL 16, MongoDB 7, Cassandra 4.1 y Neo4j 5, con *healthchecks*. |
| **Seguridad** | `.env` (ignorado por Git) y `.env.example` | La clave `GEMINI_API_KEY` y las contraseñas solo existen en `.env`. |

Flujo de los agentes:

```
Script .sql → [1] Detector → Corrector (sqlglot + Docker + Gemini, en bucle) → [2] Inspector (information_schema)
            → [3] Poblador (N filas por tabla, orden topológico) → [4] MongoDB · [5] Cassandra · [6] Neo4j
```

![Contenedores arriba](capturas/01_docker_ps.png)

*Los cinco contenedores del proyecto en estado `healthy`.*

---

## 2. Interfaz en ejecución

![Carga del script](capturas/02_carga_script.png)

*Script cargado en la pestaña "Script original", con 20 registros por tabla elegidos.*

![Verificación de servicios](capturas/03a_verificacion_servicios.png)

*El botón "Verificar contenedores" comprueba los 5 motores y la clave de Gemini antes de empezar.*

![Consola en tiempo real](capturas/03_ejecucion_consola.png)

*Durante la ejecución, la consola muestra en vivo los eventos de cada agente y las fases cambian de estado.*

---

## 3. Fase 1 — Detección del dialecto y autocorrección

### 3.1 Script MySQL (`ejemplos_sql/mysql_tienda_con_errores.sql`)

* **Limpieza previa:** se eliminan comentarios y se vacían los literales antes de puntuar. El comentario
  del script menciona `SERIAL`, `JSONB` y `BYTEA` a propósito, y **no** suma puntos para PostgreSQL.
* **Dialecto detectado:** **MySQL**, puntaje **83 contra 0**, confianza **100 %**.
* Patrones con más peso: `ENGINE=` (5 × 5 = 25), `AUTO_INCREMENT` (4 × 4 = 16), backticks (61 apariciones, tope 5 × 3 = 15), `UNSIGNED` (3 × 3 = 9).

![Detección MySQL](capturas/04_deteccion.png)

**Corrección:** la iteración 1 encontró **4 errores de sqlglot** y **5 errores del motor real**. Gemini
corrigió el script, y en la iteración 2 MySQL ejecutó todo sin errores dentro de una transacción con
**ROLLBACK**, en una base temporal que después se borra.

| Error sembrado | Corrección |
|---|---|
| `VARCHR(60)` | `VARCHAR(60)` |
| `PRIMARI KEY` | `PRIMARY KEY` |
| Coma colgante antes de `)` | Se eliminó |
| `pedido` creada antes que `cliente` | Se reordenaron las tablas |
| `NOT NUL` | `NOT NULL` |
| `REFERENCE` | `REFERENCES` |

![Original contra corregido](capturas/05a_correccion_lado_a_lado.png)
![Diferencias](capturas/05_correccion_diff.png)
![Iteraciones del agente](capturas/05c_correccion_iteraciones.png)

### 3.2 Script PostgreSQL (`ejemplos_sql/postgres_universidad_con_errores.sql`)

* **Dialecto detectado:** **PostgreSQL**, puntaje **44 contra 2**, confianza **96 %**. Los 2 puntos de
  MySQL vienen de `DATETIME`, que es uno de los errores sembrados.
* Se omitió el meta-comando `\c universidad` de psql.
* **Corrección en 2 iteraciones** (Gemini): `INTERGER` → `INTEGER`, `DATETIME` → `TIMESTAMP`, coma colgante,
  `FOREING KEY` → `FOREIGN KEY`, falta de `;` entre dos `CREATE TABLE` y `inscripcion` creada antes que `curso`.
  La validación se hace en un esquema temporal con un `SAVEPOINT` por sentencia y un `ROLLBACK` final.

![Detección PostgreSQL](capturas/06_deteccion_pg.png)
![Diferencias PostgreSQL](capturas/06b_correccion_diff_pg.png)

---

## 4. Fase 2 — Esquema verificado en information_schema

El Inspector materializa el script corregido en la base `poliglota_sandbox` y consulta `TABLES`,
`COLUMNS`, `TABLE_CONSTRAINTS`, `KEY_COLUMN_USAGE`, `REFERENTIAL_CONSTRAINTS` y `CHECK_CONSTRAINTS`.
Resultado MySQL: **5 tablas y 4 llaves foráneas**. Resultado PostgreSQL: **7 tablas y 8 llaves foráneas**,
incluida la auto-referencia `profesor.id_director`.

![Esquema verificado](capturas/07_esquema.png)

Las mismas PK y FK, consultadas directamente en el cliente de MySQL:

![PK y FK en MySQL](capturas/08_mysql_pk_fk.png)

---

## 5. Fase 3 — Poblado sintético

* Registros solicitados por tabla: **20** (MySQL) y **25** (PostgreSQL).
* Orden topológico MySQL: `categoria → cliente → pedido → producto → detalle_pedido`.
* Resultado: **100 filas (5 × 20) y 175 filas (7 × 25)**. `COUNT(*)` coincide **exactamente** en todas las tablas.
* La auto-referencia `profesor.id_director` se inserta en NULL y se completa en una segunda pasada (23 de 25 enlazadas).
* Los valores respetan `NOT NULL`, `UNIQUE`, `CHECK` (por ejemplo `precio > 0`), `ENUM` y las FK.

![Poblado](capturas/09_poblado.png)

Conteo y un JOIN en MySQL que demuestra la integridad referencial de los datos generados:

![Datos en MySQL](capturas/10_mysql_datos.png)

---

## 6. Fase 4 — MongoDB

Decisiones del agente:

* `categoria`, `cliente`, `pedido` y `producto` son **colecciones propias**, porque otras tablas las referencian.
* `detalle_pedido` se **embebe en `pedido`** como arreglo de subdocumentos (1:N), porque su FK forma parte
  de la PK (relación identificante con `ON DELETE CASCADE`). Así se lee un pedido completo en una sola operación.
* `producto` y `cliente` quedan **referenciados** por id (con índice), porque se comparten entre muchos documentos.
* En PostgreSQL, la tabla puente pura `curso_profesor` (N:M) se convierte en **arreglos de ids** en ambos lados,
  sin crear una colección.

![Pestaña MongoDB](capturas/11_mongo_app.png)
![Documento con detalle embebido](capturas/11b_mongo_muestra.png)

Verificación en `mongosh`: 20 documentos por colección, un pedido con su detalle embebido y una
agregación sobre el arreglo, sin `$lookup`:

![mongosh](capturas/12_mongosh.png)

---

## 7. Fase 5 — Cassandra

Modelo **orientado a consultas** (*query-driven*): sin JOIN ni FK, con una tabla por patrón de consulta.
El keyspace `poliglota` usa `SimpleStrategy` con `replication_factor 1`, porque es un solo nodo en Docker.

| Tabla CQL | Partición | Agrupamiento | Consulta que resuelve |
|---|---|---|---|
| `categoria_por_id` | `id_categoria` | — | Categoría por llave |
| `cliente_por_id` | `id_cliente` | — | Cliente por llave |
| `pedido_por_id` | `id_pedido` | — | Pedido por llave |
| `pedido_por_cliente` | `id_cliente` | `id_pedido` | Pedidos de un cliente (reemplaza el JOIN; datos del cliente como columnas `STATIC`) |
| `producto_por_id` | `id_producto` | — | Producto por llave |
| `producto_por_categoria` | `id_categoria` | `id_producto` | Productos de una categoría |
| `detalle_pedido_por_id` | `id_pedido` | `id_producto` | Líneas de un pedido |
| `detalle_pedido_por_producto` | `id_producto` | `id_pedido` | Pedidos en los que aparece un producto |

Las 8 tablas tienen 20 filas cada una, comprobadas con `COUNT(*)`.

![Pestaña Cassandra](capturas/13_cassandra_app.png)
![Modelo CQL generado](capturas/13c_cassandra_modelo.png)
![cqlsh](capturas/14_cqlsh.png)

---

## 8. Fase 6 — Neo4j

* Cada tabla con entidad propia se vuelve un **nodo**: `:Categoria`, `:Cliente`, `:Pedido` y `:Producto`, con una restricción de unicidad sobre su PK.
* Cada FK simple se vuelve una **relación dirigida**: `(:Pedido)-[:PERTENECE_A_CLIENTE]->(:Cliente)` y `(:Producto)-[:PERTENECE_A_CATEGORIA]->(:Categoria)`.
* La tabla puente `detalle_pedido` se vuelve la relación `(:Pedido)-[:DETALLE_PEDIDO]->(:Producto)`, **con propiedades** `cantidad` y `precio_unitario`.
* Verificación: **80 nodos y 60 relaciones** con N = 20. En PostgreSQL con N = 25: 125 nodos y 141 relaciones, incluida `(:Profesor)-[:DIRECTOR]->(:Profesor)`.

![Pestaña Neo4j](capturas/15_neo4j_app.png)
![Justificación Neo4j](capturas/15c_neo4j_modelo.png)

Grafo en Neo4j Browser (`MATCH p=(c:Cliente)<-[:PERTENECE_A_CLIENTE]-(pe:Pedido)-[d:DETALLE_PEDIDO]->(pr:Producto)-[:PERTENECE_A_CATEGORIA]->(ca:Categoria) RETURN p LIMIT 40`):

![Neo4j Browser - grafo](capturas/16_neo4j_browser.png)

---

## 9. Base del proyecto: el Taller de agentes

El proyecto final se construyó **sobre el revisor de SQL del Taller de agentes** (`sql_reviewer.py`).
Ese archivo está dentro del proyecto, como módulo base, en `poliglota/agents/revisor_taller.py`; en el
historial de Git es el commit *"Base: revisor de SQL del Taller de agentes (sin cambios)"*. Su README
original está en `docs/taller/README_TALLER.md`.

**Qué funciones del taller usa el proyecto final:**

| Función del taller | Dónde se usa en el proyecto final |
|---|---|
| `detectar_dialecto()` | El detector la ejecuta siempre como **verificación cruzada** (se ve en la pestaña "Detección de dialecto") y la usa para **desempatar** cuando los patrones ponderados quedan iguales, con la misma regla del taller: en empate total, MySQL. |
| `validar_sql()` | Es la **validación estática** de cada sentencia en el ciclo de corrección (sqlglot, `TokenError` y sentencias que sqlglot deja como `Command` sin validar). |
| Prompt de `corregir_con_ia()` | El corrector parte del mismo prompt ("Eres un DBA experto…", mantener la lógica, devolver solo el SQL) y le agrega los errores reales del motor. |
| `limpiar_bloques_markdown()` | Extrae el SQL de la respuesta de Gemini. |
| `formatear_sql()` | Botón **"⇄ Convertir al otro motor (taller)"** en la pestaña "Corrección SQL". |
| Modo consola | Sigue funcionando solo: `python poliglota/agents/revisor_taller.py archivo.sql [mysql\|postgres]` |

**Qué se agregó sobre esa base:**

| Taller de agentes | Proyecto final |
|---|---|
| Consola (teclado o archivo) | Interfaz gráfica Tkinter con hilo de fondo |
| 1 punto por patrón | Patrones **ponderados** (con tope), quitando antes comentarios y literales |
| Validación solo con sqlglot | sqlglot **+ ejecución real en Docker con ROLLBACK** |
| Hasta 3 intentos con Gemini | Ciclo configurable (`MAX_CORRECCIONES`) y corrector por reglas si Gemini falla |
| Termina al validar el script | Materializa, inspecciona information_schema, puebla N filas y migra a MongoDB, Cassandra y Neo4j |

Los cuatro scripts del taller están en `ejemplos_sql/taller/` como casos de prueba. Llamado desde el
proyecto final, el revisor del taller da exactamente los mismos puntajes que en su entrega (11–0, 0–6,
6–0 y 0–4); el detector ponderado los clasifica igual, con más margen (39–0, 0–25, 32–0 y 0–14).

---

## 10. Conclusiones

* **Relacional (MySQL/PostgreSQL):** garantiza la integridad con PK, FK, `CHECK` y transacciones. Por eso es
  el punto de partida y donde se valida el script (con `ROLLBACK`) antes de migrar.
* **MongoDB:** embeber `detalle_pedido` dentro de `pedido` hace que leer un pedido completo sea una sola
  operación atómica. Las entidades compartidas (cliente, producto) se referencian para no duplicarlas.
* **Cassandra:** se diseña desde las consultas. Cada JOIN relacional se convierte en una tabla desnormalizada
  cuya clave de partición es el filtro de la consulta. Se gana escalabilidad y se pierde flexibilidad: una
  consulta nueva exige una tabla nueva.
* **Neo4j:** las FK y las tablas puente se convierten en relaciones navegables, ideales para recorridos como
  "qué compran los clientes que compraron X", que en SQL requerirían varios JOIN.

**Limitaciones encontradas y cómo se resolvieron:**

| Problema | Solución |
|---|---|
| MySQL confirma el DDL de forma implícita (no se puede deshacer con `ROLLBACK`) | Validar en una base temporal `poliglota_val_xxxx` que se borra al terminar |
| Tablas creadas en orden incorrecto o con auto-referencias | Orden topológico; las auto-referencias se insertan en NULL y se completan en una segunda pasada |
| El modelo `gemini-2.5-flash` ya no estaba disponible (error 404) | Modelo configurable en `.env` (`GEMINI_MODEL=gemini-3.5-flash`), con un corrector por reglas si Gemini no responde |
| Conexiones lentas por `localhost` en Windows con WSL | Uso de `127.0.0.1`, `directConnection=true` en MongoDB y reintentos en todos los conectores |
| Equipo con poca RAM (Docker limitado a 2 GB) | Memoria de Cassandra (256 MB), Neo4j (384 MB) y caché de MongoDB (256 MB) ajustadas en `docker-compose.yml` |

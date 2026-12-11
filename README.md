# Persistencia Políglota con Agentes de IA — Bases de Datos II

Aplicación de escritorio (Python + **Tkinter**) que recibe un script SQL de **MySQL o PostgreSQL**,
detecta su dialecto, lo valida y lo **autocorrige con Gemini** contra el motor real en Docker,
puebla las tablas con la cantidad exacta de registros pedida y migra esquema y datos a
**MongoDB** (documental), **Apache Cassandra** (columnar) y **Neo4j** (grafos).

```
            ┌──────────────── Interfaz Tkinter (gui/) ────────────────┐
            │ carga .sql · registros/tabla · consola en vivo · visores │
            └───────────────┬─────────────────────────────────────────┘
                            │ eventos (cola + hilo de fondo)
            ┌───────────────▼──────────── Orquestador ────────────────┐
            │ 1 Detector+Corrector → 2 Inspector → 3 Poblador          │
            │ → 4 MongoDB → 5 Cassandra → 6 Neo4j                      │
            └───────────────┬─────────────────────────────────────────┘
                            │ agentes (agents/) + Gemini (llm.py)
            ┌───────────────▼──────── Capa de datos (db/) ────────────┐
            │ MySQL · PostgreSQL · MongoDB · Cassandra · Neo4j (Docker)│
            └──────────────────────────────────────────────────────────┘
```

## 1. Requisitos

| Herramienta | Versión probada |
|---|---|
| Python | 3.10 – 3.12 (Tkinter incluido; en Linux: `sudo apt install python3-tk`) |
| Docker Desktop / Docker Engine | 24+ con Docker Compose v2 |
| RAM para Docker | ≥ 2 GB (probado con 1,86 GB; heap de Cassandra 256 MB, Neo4j 384 MB y caché de MongoDB 256 MB) |
| Disco libre | ~5 GB para las imágenes |
| Clave de Google Gemini | https://aistudio.google.com/app/apikey |

## 2. Instalación paso a paso

### 2.1 Clonar y crear el entorno virtual
```powershell
git clone <url-del-repositorio> proyecto_poliglota
cd proyecto_poliglota
python -m venv venv
.\venv\Scripts\Activate.ps1          # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
```

### 2.2 Configurar credenciales y la API Key
```powershell
Copy-Item .env.example .env          # Linux/macOS: cp .env.example .env
```
Edite `.env` y reemplace:
* `GEMINI_API_KEY` → su clave de Gemini (**nunca** la escriba en el código).
* Las contraseñas de ejemplo (`cambia_esta_clave_...`). La de Neo4j necesita mínimo 8 caracteres.

`.env` está en `.gitignore`; solo se versiona `.env.example`, que no contiene claves reales.

### 2.3 Levantar los cinco motores
```powershell
docker compose up -d --wait
docker compose ps
```
`--wait` espera a que los *healthchecks* pasen (Cassandra tarda de 1 a 2 minutos la primera vez).

| Servicio | Contenedor | Puerto en el host |
|---|---|---|
| MySQL 8.4 | `poliglota_mysql` | **3307** |
| PostgreSQL 16 | `poliglota_postgres` | **5433** |
| MongoDB 7 | `poliglota_mongodb` | 27017 |
| Cassandra 4.1 | `poliglota_cassandra` | 9042 |
| Neo4j 5 | `poliglota_neo4j` | 7474 (Browser) / 7687 (Bolt) |

MySQL y PostgreSQL usan 3307 y 5433 para no chocar con instalaciones locales.

### 2.4 Ejecutar la interfaz
```powershell
python app.py
```

## 3. Uso

1. **Verificar contenedores**: confirma que los 5 motores y Gemini responden.
2. **📂 Cargar script .sql**: elija un archivo (por ejemplo, los de `ejemplos_sql/`). Se muestra en *Script original*.
3. **Registros por tabla**: valor entre `MIN_REGISTROS` y `MAX_REGISTROS` (por defecto 1–100).
4. **▶ Ejecutar flujo completo** (o los botones de cada fase). La consola inferior muestra en vivo
   qué agente trabaja; la interfaz no se congela porque el flujo corre en un hilo de fondo.
5. Revise las pestañas: *Detección*, *Corrección SQL* (lado a lado, diff e iteraciones; botón
   **Guardar SQL corregido**), *Esquema verificado*, *Poblado*, *MongoDB*, *Cassandra* y *Neo4j*.

Cada ejecución deja sus evidencias en `salidas/<fecha_hora>/`: script corregido, detección,
esquema, poblado, `mongodb_modelo.json`, `cassandra_modelo.cql` y `neo4j_modelo.cypher`.

## 4. Las seis fases del flujo multi-agente

| Fase | Agente | Qué hace |
|---|---|---|
| 1 | Detector | Quita comentarios y vacía literales de texto; evalúa ~40 patrones ponderados por motor (`ENGINE=`, backticks, `AUTO_INCREMENT` frente a `SERIAL`, `::cast`, `JSONB`, `$$`...). Gana el mayor puntaje; en empate desempata con sqlglot. |
| 1 | Corrector | Sanea (`CREATE DATABASE`, `USE`, `\c`, `BEGIN/COMMIT`), valida con **sqlglot** + reglas semánticas, ejecuta el script **real** en Docker dentro de una transacción con **ROLLBACK** y, si hay errores, le pide a **Gemini** el script corregido. Repite hasta validar (`MAX_CORRECCIONES`). Sin API key usa un corrector por reglas de respaldo. |
| 2 | Inspector | Aplica el DDL en el sandbox (`poliglota_sandbox`) y lee `information_schema` (TABLES, COLUMNS, TABLE_CONSTRAINTS, KEY_COLUMN_USAGE, REFERENTIAL_CONSTRAINTS, CHECK_CONSTRAINTS) para obtener tipos, PK, FK, UNIQUE y CHECK. |
| 3 | Poblador | Inserta **exactamente N filas por tabla** en orden topológico; las FK usan valores reales del padre; interpreta y repara violaciones NOT NULL / UNIQUE / CHECK / FK / longitud; completa auto-referencias en una segunda pasada y verifica con `COUNT(*)`. |
| 4 | MongoDB | Embebe las relaciones 1:N fuertes (FK identificante, `ON DELETE CASCADE` o hoja con FK obligatoria); referencia por `_id` las entidades independientes o compartidas; convierte las tablas puente N:M en arreglos de ids. |
| 5 | Cassandra | Modelo *query-driven*: `<tabla>_por_id` y `<hija>_por_<padre>` (partición = FK, agrupamiento = PK) con columnas del padre desnormalizadas como `STATIC`. Carga con `cassandra-driver` o, si falla, con `cqlsh` dentro del contenedor. |
| 6 | Neo4j | Las tablas se vuelven nodos `:PascalCase`, las FK se vuelven relaciones dirigidas y las tablas puente se vuelven relaciones con propiedades. Crea constraints de unicidad por PK. |

### Nota sobre ROLLBACK en MySQL
MySQL hace *commit implícito* con cada sentencia DDL, así que un `ROLLBACK` no deshace un
`CREATE TABLE`. Por eso el validador crea una **base efímera** `poliglota_val_xxxx`, ejecuta todo
dentro de `START TRANSACTION … ROLLBACK` (lo que revierte el DML) y al final elimina la base.
PostgreSQL sí tiene DDL transaccional: allí todo se hace en un esquema temporal dentro de una
transacción con `SAVEPOINT` por sentencia y un `ROLLBACK` final.

## 5. Verificar los datos migrados

```powershell
# MySQL / PostgreSQL (también con DBeaver: 127.0.0.1:3307 / 127.0.0.1:5433)
docker exec -it poliglota_mysql mysql -uroot -p poliglota_sandbox -e "SHOW TABLES;"
docker exec -it poliglota_postgres psql -U poliglota -d poliglota -c "\dt poliglota_sandbox.*"

# MongoDB (o MongoDB Compass con mongodb://poliglota:<clave>@127.0.0.1:27017/?authSource=admin&directConnection=true)
docker exec -it poliglota_mongodb mongosh -u poliglota -p --authenticationDatabase admin poliglota --eval "db.getCollectionNames()"

# Cassandra
docker exec -it poliglota_cassandra cqlsh -e "DESCRIBE KEYSPACE poliglota;"

# Neo4j Browser: http://127.0.0.1:7474 (usuario neo4j, clave NEO4J_PASSWORD)  →  MATCH (n) RETURN n LIMIT 150;
```

## 6. Estructura del proyecto

```
proyecto_poliglota/
├── app.py                      # punto de entrada
├── docker-compose.yml          # los 5 motores
├── requirements.txt · .env.example · .gitignore
├── ejemplos_sql/               # scripts con errores intencionales (MySQL y PostgreSQL)
├── docs/INFORME_TECNICO.md     # plantilla del informe de evidencias
└── poliglota/
    ├── config.py               # lee .env (sin secretos en el código)
    ├── models.py               # Schema, Table, Column, ForeignKey...
    ├── sqlutils.py             # tokenizador, separador de sentencias, saneamiento
    ├── orchestrator.py         # controlador del flujo (no conoce la interfaz)
    ├── gui/main_window.py      # vista Tkinter
    ├── agents/                 # lógica de los agentes de IA
    │   ├── detector.py · corrector.py · sql_rules.py · llm.py
    │   ├── inspector.py · populator.py · datagen.py
    │   └── mongo_agent.py · cassandra_agent.py · neo4j_agent.py · convert.py
    └── db/                     # capa de conexión a las bases de datos
        ├── relational.py       # MySQL / PostgreSQL
        └── nosql.py            # MongoDB / Cassandra / Neo4j
```

## 7. Origen: el Taller de agentes

Este proyecto es la evolución del **revisor de SQL del Taller de agentes** (`sql_reviewer.py`), que
detectaba el dialecto con patrones, validaba con sqlglot y corregía con Gemini en hasta 3 intentos.

| Taller de agentes | Proyecto final |
|---|---|
| Consola (entrada por teclado o archivo) | Interfaz gráfica Tkinter con hilo de fondo |
| 1 punto por patrón encontrado | Patrones **ponderados** (con tope), tras quitar comentarios y literales |
| Validación solo con sqlglot | sqlglot **+ ejecución real en Docker con ROLLBACK** |
| Hasta 3 intentos con Gemini | Ciclo configurable (`MAX_CORRECCIONES`) y corrector por reglas si Gemini falla |
| Termina al validar el script | Además materializa, inspecciona information_schema, puebla N filas y migra a MongoDB, Cassandra y Neo4j |

Se conservaron del taller dos ideas, marcadas en el código con el comentario "Heredado del Taller de agentes":
la detección de sentencias que sqlglot deja como `Command` sin validarlas (`agents/sql_rules.py`) y el
patrón `SHOW TABLES` del detector. Los cuatro scripts del taller están en `ejemplos_sql/taller/` como
casos de prueba adicionales: todos se detectan bien, con márgenes mayores que en el taller
(por ejemplo, 32 contra 0 en vez de 6 contra 0).

## 8. Solución de problemas

| Síntoma | Solución |
|---|---|
| `No hay conexión con MySQL en 127.0.0.1:3307` | `docker compose ps`; espere a que esté *healthy* o revise el puerto en `.env`. |
| Cassandra rechaza conexiones | Tarda en arrancar; `docker compose logs -f cassandra` hasta ver *Starting listening for CQL clients*. |
| `Unable to load a default connection class` (Cassandra, Python 3.12) | `pip install pyasyncore` (ya está en `requirements.txt`); si aun así falla, el agente usa `cqlsh` dentro del contenedor. |
| `DLL load failed ... nombre demasiado largo` (Windows) | Cree el proyecto/venv en una ruta corta, p. ej. `C:\proyectos\poliglota`. |
| Gemini no responde / sin cuota | El corrector cae al modo por reglas y lo informa en la consola. |
| Neo4j: contraseña inválida | `NEO4J_PASSWORD` debe tener ≥ 8 caracteres. Si la cambió después del primer arranque: `docker compose down -v`. |
| Conexiones que tardan ~30 s o fallan con `localhost` (Windows + WSL) | Use `127.0.0.1` en `.env` (ya viene así): `localhost` intenta IPv6 `::1`, que el relé de WSL a veces no atiende. |
| Gemini: `404 ... model is no longer available` | Cambie `GEMINI_MODEL` en `.env` por un modelo vigente (p. ej. `gemini-3.5-flash`). |
| El flujo completo tarda varios minutos | Es normal con poca RAM; para acelerar, `JUSTIFICACION_CON_IA=false` evita 3 llamadas extra a Gemini. |
| Docker Desktop no arranca / `unexpected EOF` al descargar | Falta espacio en disco: libere al menos 5 GB en C: y reinicie Docker Desktop. |
| Todos los contenedores se reinician solos a la vez, o las conexiones fallan al azar | La máquina virtual de Docker se quedó sin memoria. Cierre programas pesados o suba `memory=` a `3GB` en `%USERPROFILE%\.wslconfig` y ejecute `wsl --shutdown`. |

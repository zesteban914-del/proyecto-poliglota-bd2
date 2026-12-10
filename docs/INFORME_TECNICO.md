# Informe técnico de evidencias — Proyecto Persistencia Políglota

**Asignatura:** Bases de Datos II · **Docente:** Manolo Pájaro Borras
**Integrante(s):** _completar_ · **Repositorio:** _url_ · **Video:** _url (3–5 min)_

> Guarde las capturas en `docs/capturas/` con los nombres indicados; los enlaces de este
> informe ya apuntan a ellas. Exporte a PDF si el docente lo pide.

## 1. Arquitectura
Arquitectura por capas (MVC):
* **Vista**: `poliglota/gui/main_window.py` (Tkinter). Solo muestra eventos; nunca se conecta a una base de datos.
* **Controlador**: `poliglota/orchestrator.py`. Ejecuta las 6 fases en un hilo de fondo y emite eventos a una cola.
* **Modelo / lógica**: `poliglota/agents/` (agentes de IA y Gemini) y `poliglota/db/` (conexión a los 5 motores).
* **Infraestructura**: `docker-compose.yml` con MySQL 8.4, PostgreSQL 16, MongoDB 7, Cassandra 4.1 y Neo4j 5.
* **Seguridad**: credenciales solo en `.env` (ignorado por Git); en el repositorio solo está `.env.example`.

![Contenedores arriba](capturas/01_docker_ps.png)

## 2. Interfaz en ejecución
| Evidencia | Captura |
|---|---|
| Carga y previsualización del script | ![](capturas/02_carga_script.png) |
| Selección de registros por tabla y consola en tiempo real | ![](capturas/03_ejecucion_consola.png) |

## 3. Fase 1 — Detección y autocorrección
* Script usado: `ejemplos_sql/mysql_tienda_con_errores.sql` (6 errores sembrados).
* Dialecto detectado: _MySQL_, puntaje _83 vs 0_ (anotar los valores reales).
* Iteraciones hasta validar en Docker con ROLLBACK: _n_.

![Detección](capturas/04_deteccion.png)
![Original vs corregido](capturas/05_correccion_diff.png)

Repetir con `ejemplos_sql/postgres_universidad_con_errores.sql`:
![Detección PostgreSQL](capturas/06_deteccion_pg.png)

## 4. Fase 2 — Esquema verificado en information_schema
![Esquema](capturas/07_esquema.png)
![DBeaver - diagrama ER](capturas/08_dbeaver_er.png)

## 5. Fase 3 — Poblado sintético
Registros solicitados por tabla: _N_. Todas las tablas muestran `COUNT(*) = N`.
![Poblado](capturas/09_poblado.png)
![DBeaver - datos](capturas/10_dbeaver_datos.png)

## 6. Fase 4 — MongoDB
Decisiones del agente (copiar de la pestaña *MongoDB*):
* _p. ej. 'detalle_pedido' se embebe en 'pedido' como arreglo (FK identificante + ON DELETE CASCADE)_
* _p. ej. 'cliente' es colección propia porque 'pedido' la referencia_

![Pestaña MongoDB](capturas/11_mongo_app.png)
![MongoDB Compass / mongosh](capturas/12_mongo_compass.png)

## 7. Fase 5 — Cassandra
Tablas por patrón de consulta, con su clave de partición y de agrupamiento:

| Tabla CQL | Partición | Agrupamiento | Consulta que resuelve |
|---|---|---|---|
| _pedido_por_cliente_ | _id_cliente_ | _id_pedido_ | _pedidos de un cliente_ |

![Pestaña Cassandra](capturas/13_cassandra_app.png)
![cqlsh](capturas/14_cqlsh.png)

## 8. Fase 6 — Neo4j
![Pestaña Neo4j](capturas/15_neo4j_app.png)
![Neo4j Browser - grafo](capturas/16_neo4j_browser.png)

## 9. Conclusiones
* _Ventajas de cada paradigma para los patrones de acceso del caso._
* _Limitaciones encontradas y cómo se resolvieron._

# Guion del video (≈ 4 min, 2 integrantes)

**Persona A:** ________ · **Persona B:** ________

| Escena | Quién | Tema | Pantalla |
|---|---|---|---|
| 1 | A | Presentación | La aplicación abierta |
| 2 | B | Arquitectura | Los 5 contenedores en Docker |
| 3 | A | Carga y detección del dialecto | Carga del script y detección |
| 4 | B | Corrección con Gemini | Original contra corregido |
| 5 | A | Esquema y poblado | Esquema verificado y poblado |
| 6 | B | MongoDB | Pestaña MongoDB y mongosh |
| 7 | A | Cassandra | Pestaña Cassandra y cqlsh |
| 8 | B | Neo4j | Pestaña Neo4j y el grafo |
| 9 | A | Prueba con PostgreSQL | Detección de PostgreSQL |
| 10 | B | Conclusiones y cierre | Repositorio en GitHub |

Cada uno graba **5 escenas**: A las impares y B las pares.

> **Lo que pidió el profesor:** un video **bien editado y bien explicado, sin pasar nada por alto**,
> porque de eso depende la calificación. La tabla del final muestra en qué escena se cubre cada
> requisito de la guía; si cambian el texto, no quiten esas ideas.

## Cómo grabar
* **Un audio por escena.** Sirve una nota de voz del celular o de WhatsApp, o la Grabadora de voz de
  Windows. Cualquier formato funciona: m4a, mp3, ogg/opus, wav.
* Nombren los archivos con el número de escena: `escena1`, `escena2`, …, `escena10` (la extensión no importa).
* Guarden los 10 audios en la carpeta **`video/audios/`** del proyecto y me avisan.
* Hablen tranquilos, sin afán. Si alguien se equivoca, repite solo esa escena.
* No tienen que leerlo palabra por palabra: díganlo con sus palabras si les sale más natural.
  Lo importante son las ideas en **negrita**.
* Traten de grabar los dos en un lugar parecido (sin ruido, misma distancia al celular) para que
  las voces suenen parejas.

> Cada escena dura unos 20–30 s leída a ritmo normal; en total ≈ 4 min (la guía pide de 3 a 5 min).
> Yo ajusto las imágenes de cada escena a lo que dure su audio.

---

### Escena 1 — Persona A — Presentación
Hola, somos ________ y ________, y este es nuestro proyecto final de Bases de Datos Dos: **un sistema
multiagente de persistencia políglota.** Recibe un script SQL de MySQL o PostgreSQL, lo **corrige con
inteligencia artificial**, lo **puebla con datos** y lo **migra a MongoDB, Cassandra y Neo4j.**

### Escena 2 — Persona B — Arquitectura
Es una aplicación en Python con interfaz en Tkinter y **arquitectura por capas**: la vista, un orquestador
que coordina a los agentes y la capa de datos. Los **cinco motores corren en Docker** con un solo docker
compose. El proceso corre en un **hilo de fondo**, por eso la ventana no se congela, y la **clave de Gemini**
está solo en el archivo punto env, que no se sube al repositorio.

### Escena 3 — Persona A — Carga y detección del dialecto
Este proyecto lo construimos **sobre el revisor de SQL de nuestro taller de agentes**. Cargamos un script de
MySQL con **seis errores a propósito** y elegimos los registros por tabla, **entre 1 y 100**. El **agente
detector** quita comentarios y textos entre comillas para que no lo engañen y suma **patrones
ponderados**, como ENGINE o AUTO_INCREMENT. En pantalla se ven **los patrones, su peso y el puntaje**:
**MySQL, 83 contra 0**, y abajo el resultado del **revisor del taller**, que coincide.

### Escena 4 — Persona B — Corrección con Gemini
El **agente corrector** usa la validación con **sqlglot** y el prompt del taller, y ahora además **ejecuta
el script en Docker** dentro de una transacción con **ROLLBACK**, para no dejar nada creado. Encontró
errores como VARCHR, PRIMARI KEY o una tabla creada antes que su referencia. Se los envía a **Gemini**,
recibe la corrección y vuelve a validar, en ciclo. En la **segunda iteración** quedó **sin errores**.
Aquí se ve el original junto al corregido, se puede **descargar**, y con la función del taller se puede
**convertir al otro motor**.

### Escena 5 — Persona A — Esquema y poblado
El **agente inspector** crea las tablas y consulta **information_schema** para verificar las **llaves
primarias y foráneas** reales. Luego el **agente poblador** inserta en **orden topológico**, padres antes que
hijos, respetando NOT NULL, UNIQUE, CHECK y llaves foráneas; si una fila falla, **la repara y reintenta**.
El **COUNT de cada tabla coincide exactamente** con lo pedido.

### Escena 6 — Persona B — MongoDB
El **agente de MongoDB** decide entre **embeber o referenciar**. El detalle del pedido depende del pedido,
porque su llave foránea es parte de su llave primaria, así que se **embebe como arreglo dentro del pedido**
y se lee en una sola consulta. Clientes y productos se **referencian**, porque se comparten. Aquí se ve un
pedido en MongoDB y la **justificación del agente**.

### Escena 7 — Persona A — Cassandra
**Cassandra** no tiene JOIN, así que el agente crea **una tabla por consulta**. Por ejemplo, **pedido por
cliente** usa el id del cliente como **llave de partición** y el id del pedido como **llave de agrupamiento**,
con los datos del cliente como columnas estáticas. En cqlsh se ve que **cada tabla tiene sus filas**.

### Escena 8 — Persona B — Neo4j
En **Neo4j**, cada tabla es un **tipo de nodo** y cada llave foránea una **relación dirigida**. La tabla
intermedia detalle_pedido se vuelve la **relación entre pedido y producto, con cantidad y precio como
propiedades**. Aquí está el grafo en Neo4j Browser, y cada agente muestra su **justificación**.

### Escena 9 — Persona A — Prueba con PostgreSQL
Con un script de PostgreSQL de una universidad detectó **PostgreSQL, 44 contra 2**, lo corrigió en dos
iteraciones y pobló sus siete tablas, incluida una **auto-referencia**. La relación **muchos a muchos** entre
cursos y profesores quedó en MongoDB como **arreglos de ids** en los dos lados.

### Escena 10 — Persona B — Conclusiones y cierre
En conclusión: **la relacional garantiza la integridad, MongoDB agrupa lo que se lee junto, Cassandra se
diseña desde las consultas y Neo4j facilita recorrer relaciones.** En GitHub están el código, el docker
compose, los scripts de ejemplo, el informe con capturas y las instrucciones. Muchas gracias.

---

## Requisitos de la guía y dónde se cubren

| Requisito | Escena |
|---|---|
| Interfaz gráfica (no consola) que no se congela (hilos) | 2 |
| Arquitectura por capas, docker-compose con los 5 motores, clave solo en `.env` | 2 |
| N registros por tabla con rango validado en la interfaz | 3 |
| Detección del dialecto limpiando comentarios y literales; patrones y puntaje en pantalla | 3 |
| Validación con sqlglot + ejecución real en Docker con ROLLBACK | 4 |
| Autocorrección con Gemini en ciclo iterativo | 4 |
| SQL corregido junto al original, o descargable | 4 |
| Materialización e inspección de information_schema; PK/FK verificadas | 5 |
| Poblado de exactamente N filas en orden topológico, reparando NOT NULL/UNIQUE/CHECK/FK | 5 |
| MongoDB: embeber contra referenciar, con justificación | 6 |
| Cassandra: keyspace por consultas, llaves de partición y agrupamiento | 7 |
| Neo4j: nodos y relaciones dirigidas, justificación de cada agente | 8 |
| Funciona con MySQL y con PostgreSQL | 9 |
| Repositorio con README, `.gitignore`, `requirements.txt`, `.env.example`, ejemplos e informe | 10 |
| Construido sobre lo que ya teníamos (revisor del Taller de agentes) | 3 y 4 |

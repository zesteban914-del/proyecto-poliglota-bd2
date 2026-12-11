# Guion del video (≈ 4 minutos, 2 integrantes)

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

> Cada escena dura unos 20–30 s leída a ritmo normal; en total ≈ 4 min.
> Yo ajusto las imágenes de cada escena a lo que dure su audio.

---

### Escena 1 — Persona A — Presentación
Hola, somos ________ y ________, y este es nuestro proyecto final de Bases de Datos Dos:
**un sistema multiagente de persistencia políglota.** La aplicación recibe un script SQL de MySQL o de
PostgreSQL, lo **corrige con inteligencia artificial**, lo **puebla con datos sintéticos** y lo **migra
automáticamente a tres bases NoSQL: MongoDB, Cassandra y Neo4j.**

### Escena 2 — Persona B — Arquitectura
Yo les explico cómo está construido. Es una aplicación en Python con interfaz en Tkinter y una
**arquitectura por capas**: la vista, un orquestador que coordina a los agentes, y la capa de acceso a
datos. Los **cinco motores corren en Docker** con un solo `docker compose`. Todo el proceso se ejecuta en
un **hilo de fondo**, por eso la ventana nunca se congela. La **clave de Gemini** y las contraseñas están
solo en el archivo punto env, que no se sube al repositorio.

### Escena 3 — Persona A — Carga y detección del dialecto
Vamos con la demostración. Cargamos un script de MySQL de una tienda, que tiene **seis errores a
propósito**, y elegimos cuántos registros queremos por tabla. El **agente detector** primero elimina los
comentarios y los textos entre comillas, para que no lo engañen, y después suma **patrones ponderados**,
como ENGINE, AUTO_INCREMENT o las comillas invertidas. Aquí detectó **MySQL con 83 puntos contra 0**.

### Escena 4 — Persona B — Corrección con Gemini
Después entra el **agente corrector**. Valida el script con **sqlglot** y además **lo ejecuta de verdad en
Docker** dentro de una transacción que termina en **ROLLBACK**, para no dejar nada creado. Encontró
errores como VARCHR, PRIMARI KEY, una coma de más y una tabla creada antes de la tabla a la que
referencia. Le envía esos errores a **Gemini**, recibe el script corregido y vuelve a validar. En la
**segunda iteración** el motor ya lo ejecutó **sin ningún error**. Aquí se ve el original al lado del corregido.

### Escena 5 — Persona A — Esquema y poblado
Con el script correcto, el **agente inspector** crea las tablas y consulta **information_schema** para
verificar las llaves primarias y foráneas reales: cinco tablas y cuatro llaves foráneas. Luego el
**agente poblador** inserta los datos en **orden topológico**, primero los padres y después los hijos,
respetando NOT NULL, UNIQUE, CHECK y las llaves foráneas. Si una fila falla, **la repara y la reintenta**.
Al final, el **COUNT de cada tabla coincide exactamente** con los registros que pedimos.

### Escena 6 — Persona B — MongoDB
Ahora las migraciones. El **agente de MongoDB** decide entre **embeber o referenciar**. Como el detalle
del pedido depende totalmente del pedido, porque su llave foránea es parte de su llave primaria, lo
**embebe como un arreglo dentro de cada pedido**. Así un pedido completo se lee en una sola consulta.
Clientes y productos se **referencian**, porque los comparten muchos pedidos.

### Escena 7 — Persona A — Cassandra
En **Cassandra** no hay JOIN, así que el agente diseña **una tabla por cada consulta**. Por ejemplo,
**pedido por cliente** usa el id del cliente como **llave de partición** y el id del pedido como **llave de
agrupamiento**, y guarda los datos del cliente como columnas estáticas. Así se reemplaza el JOIN y la
consulta se resuelve en una sola partición.

### Escena 8 — Persona B — Neo4j
En **Neo4j**, cada tabla se convierte en un **tipo de nodo** y cada llave foránea en una **relación
dirigida**. La tabla intermedia detalle_pedido no se vuelve nodo: se vuelve la **relación entre pedido y
producto, con la cantidad y el precio como propiedades**. Aquí se ve el grafo en Neo4j Browser. Además,
cada agente muestra su **justificación**, redactada con apoyo de Gemini.

### Escena 9 — Persona A — Prueba con PostgreSQL
El mismo flujo funciona con PostgreSQL. Probamos un script de una universidad, también con errores, y
detectó **PostgreSQL con 44 puntos contra 2**. Lo corrigió en dos iteraciones, pobló las siete tablas,
incluida una tabla que se referencia a sí misma, y lo migró a las tres bases NoSQL.

### Escena 10 — Persona B — Conclusiones y cierre
Para concluir, cada base de datos tiene su fortaleza: **la relacional garantiza la integridad, MongoDB
agrupa lo que se lee junto, Cassandra se diseña desde las consultas y Neo4j hace fácil recorrer
relaciones.** El código, el informe técnico y las instrucciones para ejecutarlo están en nuestro
repositorio de GitHub. Muchas gracias.

# Guion del video (≈ 4 minutos)

## Cómo grabar
* Graba **un audio por escena** (9 en total). Sirve una nota de voz del celular o de WhatsApp,
  o la Grabadora de voz de Windows. Cualquier formato funciona: m4a, mp3, ogg/opus, wav.
* Nómbralos `escena1`, `escena2`, …, `escena9` (la extensión no importa).
* Guárdalos en la carpeta **`video/audios/`** del proyecto y avísame.
* Habla tranquilo, sin afán. Si te equivocas, repite esa escena; no hace falta grabar todo otra vez.
* No tienes que leerlo palabra por palabra: dilo con tus palabras si te sale más natural.
  Lo importante son las ideas en **negrita**.

> Duración de lectura a ritmo normal: unos 25–35 s por escena, ≈ 4 min en total.
> Yo ajusto las imágenes de cada escena a lo que dure tu audio.

---

### Escena 1 — Presentación  *(en pantalla: la aplicación abierta)*
Hola, mi nombre es ________ y este es mi proyecto final de Bases de Datos Dos:
**un sistema multiagente de persistencia políglota.** La aplicación recibe un script SQL de MySQL o de
PostgreSQL, lo **corrige con inteligencia artificial**, lo **puebla con datos sintéticos** y lo **migra
automáticamente a tres bases NoSQL: MongoDB, Cassandra y Neo4j.**

### Escena 2 — Arquitectura  *(en pantalla: los 5 contenedores en Docker)*
El proyecto está hecho en Python con una interfaz en Tkinter y una **arquitectura por capas**: la vista,
un orquestador que coordina a los agentes, y la capa de acceso a datos. Los **cinco motores corren en
Docker** con un solo `docker compose`. Todo el proceso se ejecuta en un **hilo de fondo**, por eso la
ventana nunca se congela. La **clave de Gemini** y las contraseñas están solo en el archivo punto env,
que no se sube al repositorio.

### Escena 3 — Carga y detección del dialecto  *(en pantalla: cargo el script y sale la detección)*
Cargo un script de MySQL de una tienda, que tiene **seis errores a propósito**, y elijo cuántos registros
quiero por tabla. Primero verifico que los contenedores estén arriba. El **agente detector** elimina los
comentarios y los textos entre comillas, para que no lo engañen, y después suma **patrones ponderados**,
como ENGINE, AUTO_INCREMENT o las comillas invertidas. Aquí detectó **MySQL con 83 puntos contra 0**.

### Escena 4 — Corrección con Gemini  *(en pantalla: original vs corregido y las iteraciones)*
Luego el **agente corrector** valida el script de dos formas: con **sqlglot** y **ejecutándolo de verdad en
Docker** dentro de una transacción que termina en **ROLLBACK**, para no dejar nada creado. Encontró
errores como VARCHR, PRIMARI KEY, una coma de más y una tabla creada antes de la tabla a la que
referencia. Le envía los errores a **Gemini**, recibe el script corregido y vuelve a validar, en un ciclo.
En la **segunda iteración** el motor ya lo ejecutó **sin ningún error**. Aquí se ve el original al lado del
corregido.

### Escena 5 — Esquema y poblado  *(en pantalla: esquema verificado y tabla de poblado)*
Después, el **agente inspector** crea las tablas y consulta **information_schema** para verificar las
llaves primarias y foráneas reales: cinco tablas y cuatro llaves foráneas. El **agente poblador** inserta
los datos en **orden topológico**, primero los padres y después los hijos, respetando NOT NULL, UNIQUE,
CHECK y las llaves foráneas. Si una fila falla, **la repara y la reintenta**. Al final, el **COUNT de cada
tabla coincide exactamente** con los veinte registros que pedí.

### Escena 6 — MongoDB  *(en pantalla: pestaña MongoDB y mongosh)*
Con los datos listos, empiezan las migraciones. El **agente de MongoDB** decide entre **embeber o
referenciar**. Como el detalle del pedido depende totalmente del pedido, porque su llave foránea es parte
de su llave primaria, lo **embebe como un arreglo dentro de cada pedido**. Así un pedido completo se lee
en una sola consulta. Clientes y productos se **referencian**, porque los comparten muchos pedidos.

### Escena 7 — Cassandra  *(en pantalla: pestaña Cassandra y cqlsh)*
En **Cassandra** no hay JOIN, así que el agente diseña **una tabla por cada consulta**. Por ejemplo,
**pedido por cliente** usa el id del cliente como **llave de partición** y el id del pedido como **llave de
agrupamiento**, y copia los datos del cliente como columnas estáticas. Así se reemplaza el JOIN y la
consulta se resuelve en una sola partición.

### Escena 8 — Neo4j  *(en pantalla: pestaña Neo4j y el grafo en Neo4j Browser)*
En **Neo4j**, cada tabla se convierte en un **tipo de nodo** y cada llave foránea en una **relación
dirigida**. La tabla intermedia detalle_pedido no se vuelve nodo: se vuelve la **relación entre pedido y
producto, con la cantidad y el precio como propiedades**. Aquí se ve el grafo en Neo4j Browser. Cada
agente además muestra su **justificación**, redactada con apoyo de Gemini.

### Escena 9 — PostgreSQL y cierre  *(en pantalla: detección de PostgreSQL y el repositorio)*
El mismo flujo funciona con PostgreSQL. Con este script de una universidad detectó **PostgreSQL con 44
puntos contra 2** y también lo corrigió en dos iteraciones. En conclusión, cada base de datos tiene su
fortaleza: **la relacional garantiza la integridad, MongoDB agrupa lo que se lee junto, Cassandra se diseña
desde las consultas y Neo4j hace fácil recorrer relaciones.** El código, el informe y las instrucciones
están en el repositorio de GitHub. Muchas gracias.

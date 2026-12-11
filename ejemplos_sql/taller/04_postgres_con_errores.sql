-- Ejemplo 4: script PostgreSQL CON ERRORES para probar el agente corrector
-- Error 1: falta la coma después de PRIMARY KEY
-- Error 2: "FORM" en lugar de "FROM"
CREATE TABLE productos (
  id SERIAL PRIMARY KEY
  nombre VARCHAR(100) NOT NULL,
  datos JSONB
);

INSERT INTO productos (nombre) VALUES ('Queso Campesino') RETURNING id;

SELECT nombre FORM productos WHERE nombre ILIKE '%queso%';

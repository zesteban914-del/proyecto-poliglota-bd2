-- Ejemplo 2: script PostgreSQL válido (SERIAL, JSONB, ON CONFLICT, RETURNING, ILIKE, ::)
CREATE TABLE productos (
  id SERIAL PRIMARY KEY,
  nombre VARCHAR(100) NOT NULL UNIQUE,
  precio NUMERIC(10, 2) NOT NULL CHECK (precio >= 0),
  datos JSONB,
  creado TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO productos (nombre, precio)
VALUES ('Leche Entera 1L', 4200)
ON CONFLICT (nombre) DO NOTHING
RETURNING id;

SELECT nombre, precio::INTEGER AS precio_entero
FROM productos
WHERE nombre ILIKE '%leche%'
ORDER BY precio DESC
LIMIT 10 OFFSET 0;

-- =====================================================================
-- Universidad (PostgreSQL 16) - SCRIPT CON ERRORES INTENCIONALES
-- Trampas para el detector: "Migrado desde MySQL (ENGINE=InnoDB,
-- AUTO_INCREMENT, UNSIGNED)". Está en un comentario, así que no puntúa.
--
-- Errores sembrados (para demostrar la autocorrección):
--   1. INTERGER en lugar de INTEGER
--   2. Tipo DATETIME (existe en MySQL, NO en PostgreSQL)
--   3. Coma colgante antes del cierre (tabla estudiante)
--   4. inscripcion se crea ANTES que curso (FK hacia tabla inexistente)
--   5. FOREING KEY en lugar de FOREIGN KEY
--   6. Falta el ';' entre dos CREATE TABLE
-- =====================================================================
\c universidad

CREATE TYPE estado_estudiante AS ENUM ('activo', 'graduado', 'retirado');

CREATE TABLE facultad (
    id_facultad SERIAL PRIMARY KEY,
    nombre      VARCHAR(80) NOT NULL UNIQUE,
    decano      VARCHAR(80),
    creada_en   DATE NOT NULL DEFAULT CURRENT_DATE
);

CREATE TABLE programa (
    id_programa  SERIAL PRIMARY KEY,
    id_facultad  INTERGER NOT NULL REFERENCES facultad(id_facultad) ON DELETE CASCADE,
    nombre       VARCHAR(100) NOT NULL,
    creditos_totales SMALLINT NOT NULL CHECK (creditos_totales BETWEEN 100 AND 200)
);

CREATE TABLE estudiante (
    id_estudiante   SERIAL PRIMARY KEY,
    id_programa     INTEGER NOT NULL REFERENCES programa(id_programa),
    documento       VARCHAR(15) NOT NULL UNIQUE,
    nombre          VARCHAR(60) NOT NULL,
    apellido        VARCHAR(60) NOT NULL,
    email           VARCHAR(120) NOT NULL UNIQUE CHECK (email LIKE '%@%'),
    fecha_nacimiento DATE NOT NULL,
    semestre        SMALLINT NOT NULL CHECK (semestre BETWEEN 1 AND 10),
    estado          estado_estudiante NOT NULL DEFAULT 'activo',
    intereses       TEXT[],
    registrado_en   DATETIME NOT NULL DEFAULT now(),
);

CREATE TABLE profesor (
    id_profesor  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_facultad  INTEGER NOT NULL REFERENCES facultad(id_facultad),
    id_director  INTEGER REFERENCES profesor(id_profesor),   -- jerarquía (auto-referencia)
    nombre       VARCHAR(60) NOT NULL,
    apellido     VARCHAR(60) NOT NULL,
    email        VARCHAR(120) NOT NULL UNIQUE,
    salario      NUMERIC(12,2) NOT NULL CHECK (salario > 0),
    perfil       JSONB
);

-- Error 4: inscripcion referencia a curso, que se crea después
CREATE TABLE inscripcion (
    id_estudiante INTEGER NOT NULL,
    id_curso      INTEGER NOT NULL,
    periodo       VARCHAR(6) NOT NULL,
    nota_final    NUMERIC(3,2) CHECK (nota_final >= 0 AND nota_final <= 5),
    PRIMARY KEY (id_estudiante, id_curso),
    FOREIGN KEY (id_estudiante) REFERENCES estudiante(id_estudiante) ON DELETE CASCADE,
    FOREING KEY (id_curso) REFERENCES curso(id_curso)
)

CREATE TABLE curso (
    id_curso     SERIAL PRIMARY KEY,
    codigo       VARCHAR(10) NOT NULL UNIQUE,
    nombre       VARCHAR(100) NOT NULL,
    creditos     SMALLINT NOT NULL CHECK (creditos > 0 AND creditos <= 6),
    fecha_inicio DATE NOT NULL,
    fecha_fin    DATE NOT NULL,
    CONSTRAINT chk_fechas CHECK (fecha_fin > fecha_inicio)
);

-- Tabla puente pura N:M: qué profesores dictan qué cursos
CREATE TABLE curso_profesor (
    id_curso    INTEGER NOT NULL REFERENCES curso(id_curso) ON DELETE CASCADE,
    id_profesor INTEGER NOT NULL REFERENCES profesor(id_profesor) ON DELETE CASCADE,
    PRIMARY KEY (id_curso, id_profesor)
);

COMMENT ON TABLE inscripcion IS 'Notas por periodo académico';

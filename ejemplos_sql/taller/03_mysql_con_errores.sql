-- Ejemplo 3: script MySQL CON ERRORES para probar el agente corrector
-- Error 1: falta la coma entre las columnas `nombre` y `correo`
-- Error 2: la sentencia SELECT no tiene tabla después de FROM
CREATE TABLE `clientes` (
  `id` INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  `nombre` VARCHAR(80) NOT NULL
  `correo` VARCHAR(120)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `clientes` (`nombre`, `correo`) VALUES ('Ana', 'ana@correo.com');

SELECT `nombre`, IFNULL(`correo`, 'sin correo') FROM WHERE `id` = 1;

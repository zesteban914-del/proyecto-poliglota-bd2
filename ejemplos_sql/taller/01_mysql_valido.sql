-- Ejemplo 1: script MySQL válido (backticks, AUTO_INCREMENT, ENGINE, IFNULL, LIMIT x, y)
CREATE DATABASE IF NOT EXISTS tienda;
USE tienda;

CREATE TABLE `clientes` (
  `id` INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  `nombre` VARCHAR(80) NOT NULL,
  `correo` VARCHAR(120),
  `creado` DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `clientes` (`nombre`, `correo`) VALUES ('Ana', 'ana@correo.com'), ('Luis', NULL);

SELECT `nombre`, IFNULL(`correo`, 'sin correo') AS correo
FROM `clientes`
ORDER BY `nombre`
LIMIT 0, 10;

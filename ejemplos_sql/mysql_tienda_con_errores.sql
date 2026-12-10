-- =====================================================================
-- Tienda en línea (MySQL 8) - SCRIPT CON ERRORES INTENCIONALES
-- Trampas para el detector: este comentario menciona SERIAL, JSONB y
-- BYTEA de PostgreSQL, pero los comentarios se eliminan antes de puntuar.
--
-- Errores sembrados (para demostrar la autocorrección):
--   1. Tipo mal escrito: VARCHR
--   2. PRIMARI KEY en lugar de PRIMARY KEY
--   3. Coma colgante antes del paréntesis de cierre (tabla producto)
--   4. La tabla pedido se crea ANTES que cliente (FK hacia tabla aún inexistente)
--   5. NOT NUL en lugar de NOT NULL
--   6. REFERENCE en lugar de REFERENCES
-- =====================================================================
CREATE DATABASE IF NOT EXISTS tienda;
USE tienda;

CREATE TABLE `categoria` (
  `id_categoria` INT AUTO_INCREMENT PRIMARY KEY,
  `nombre` VARCHR(60) NOT NULL UNIQUE,
  `descripcion` TEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `producto` (
  `id_producto` INT UNSIGNED AUTO_INCREMENT,
  `id_categoria` INT NOT NULL,
  `nombre` VARCHAR(100) NOT NULL,
  `precio` DECIMAL(10,2) NOT NULL,
  `stock` SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  `estado` ENUM('activo','agotado','descontinuado') NOT NULL DEFAULT 'activo',
  PRIMARI KEY (`id_producto`),
  CONSTRAINT `fk_producto_categoria` FOREIGN KEY (`id_categoria`)
      REFERENCES `categoria` (`id_categoria`) ON DELETE RESTRICT,
  CONSTRAINT `chk_precio` CHECK (`precio` > 0),
) ENGINE=InnoDB;

-- Error 4: pedido referencia a cliente, que todavía no existe
CREATE TABLE `pedido` (
  `id_pedido` INT AUTO_INCREMENT PRIMARY KEY,
  `id_cliente` INT NOT NUL,
  `fecha` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `total` DECIMAL(12,2) NOT NULL DEFAULT 0,
  `estado` ENUM('pendiente','pagado','enviado','entregado') NOT NULL DEFAULT 'pendiente',
  `actualizado` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY `idx_pedido_fecha` (`fecha`),
  CONSTRAINT `fk_pedido_cliente` FOREIGN KEY (`id_cliente`) REFERENCES `cliente` (`id_cliente`)
) ENGINE=InnoDB;

CREATE TABLE `cliente` (
  `id_cliente` INT AUTO_INCREMENT PRIMARY KEY,
  `documento` VARCHAR(15) NOT NULL UNIQUE,
  `nombre` VARCHAR(60) NOT NULL,
  `apellido` VARCHAR(60) NOT NULL,
  `email` VARCHAR(120) NOT NULL UNIQUE,
  `telefono` VARCHAR(20),
  `ciudad` VARCHAR(50) DEFAULT 'Medellín',
  `fecha_registro` DATE NOT NULL,
  `activo` TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'ENGINE=fake dentro de un literal'
) ENGINE=InnoDB;

-- Tabla puente con atributos (N:M entre pedido y producto)
CREATE TABLE `detalle_pedido` (
  `id_pedido` INT NOT NULL,
  `id_producto` INT UNSIGNED NOT NULL,
  `cantidad` INT NOT NULL,
  `precio_unitario` DECIMAL(10,2) NOT NULL,
  PRIMARY KEY (`id_pedido`, `id_producto`),
  CONSTRAINT `fk_detalle_pedido` FOREIGN KEY (`id_pedido`)
      REFERENCES `pedido` (`id_pedido`) ON DELETE CASCADE,
  CONSTRAINT `fk_detalle_producto` FOREIGN KEY (`id_producto`)
      REFERENCE `producto` (`id_producto`),
  CONSTRAINT `chk_cantidad` CHECK (`cantidad` BETWEEN 1 AND 20)
) ENGINE=InnoDB;

-- Datos de ejemplo (el poblador los omite para garantizar la cantidad exacta pedida)
INSERT INTO `categoria` (`nombre`, `descripcion`) VALUES ('Tecnología', 'Equipos y accesorios');

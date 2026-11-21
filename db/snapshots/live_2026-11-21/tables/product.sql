CREATE TABLE `product` (
  `product_id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `base_price` decimal(10,2) NOT NULL,
  `unit_cost` decimal(10,2) NOT NULL,
  `reorder_level` int NOT NULL DEFAULT '0',
  `category_id` int NOT NULL,
  `supplier_id` int NOT NULL,
  `unit_weight_kg` decimal(8,3) DEFAULT NULL,
  PRIMARY KEY (`product_id`),
  KEY `idx_product_category` (`category_id`),
  KEY `idx_product_supplier` (`supplier_id`),
  CONSTRAINT `fk_product_category` FOREIGN KEY (`category_id`) REFERENCES `category` (`category_id`) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT `fk_product_supplier` FOREIGN KEY (`supplier_id`) REFERENCES `supplier` (`supplier_id`) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT `chk_product_base_price` CHECK ((`base_price` >= 0)),
  CONSTRAINT `chk_product_reorder_level` CHECK ((`reorder_level` >= 0)),
  CONSTRAINT `chk_product_unit_cost` CHECK ((`unit_cost` >= 0)),
  CONSTRAINT `chk_product_unit_weight` CHECK (((`unit_weight_kg` is null) or (`unit_weight_kg` > 0)))
) ENGINE=InnoDB AUTO_INCREMENT=32 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
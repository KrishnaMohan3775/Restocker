CREATE TABLE `price_change` (
  `change_id` int NOT NULL AUTO_INCREMENT,
  `batch_id` int NOT NULL,
  `old_price` decimal(10,2) NOT NULL,
  `new_price` decimal(10,2) NOT NULL,
  `discount_percent` decimal(5,2) NOT NULL,
  `changed_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `reason` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`change_id`),
  KEY `idx_price_change_batch_date` (`batch_id`,`changed_at`),
  CONSTRAINT `fk_price_change_batch` FOREIGN KEY (`batch_id`) REFERENCES `inventory_batch` (`batch_id`) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT `chk_price_change_discount` CHECK ((`discount_percent` between 0 and 100)),
  CONSTRAINT `chk_price_change_new` CHECK ((`new_price` >= 0)),
  CONSTRAINT `chk_price_change_old` CHECK ((`old_price` >= 0))
) ENGINE=InnoDB AUTO_INCREMENT=18 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
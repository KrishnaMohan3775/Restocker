CREATE TABLE `supplier` (
  `supplier_id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `lead_time_days` int NOT NULL DEFAULT '0',
  PRIMARY KEY (`supplier_id`),
  CONSTRAINT `chk_supplier_lead_time` CHECK ((`lead_time_days` >= 0))
) ENGINE=InnoDB AUTO_INCREMENT=16 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
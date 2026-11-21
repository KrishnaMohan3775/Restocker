CREATE TABLE `ngo` (
  `ngo_id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `capacity_kg_per_day` decimal(10,2) NOT NULL DEFAULT '0.00',
  `lat` decimal(10,7) DEFAULT NULL,
  `lng` decimal(10,7) DEFAULT NULL,
  `accepts_categories` json DEFAULT NULL,
  `is_verified` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`ngo_id`),
  CONSTRAINT `chk_ngo_capacity` CHECK ((`capacity_kg_per_day` >= 0)),
  CONSTRAINT `chk_ngo_lat` CHECK (((`lat` is null) or (`lat` between -(90) and 90))),
  CONSTRAINT `chk_ngo_lng` CHECK (((`lng` is null) or (`lng` between -(180) and 180)))
) ENGINE=InnoDB AUTO_INCREMENT=9002 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
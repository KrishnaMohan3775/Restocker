
USE restocker;

-- =====================================================
-- RESTOCKER MASTER DATA - EXPANDED DATASET
-- 10 Categories | 15 Suppliers | 30 Products
-- Synthetic demonstration data; prices in INR.
-- =====================================================

-- 1. CATEGORIES (10)
INSERT INTO category
(category_id, name, is_perishable, shelf_life_days)
VALUES
(1, 'Dairy', TRUE, 7),
(2, 'Bakery', TRUE, 4),
(3, 'Fresh Produce', TRUE, 6),
(4, 'Packaged Food', FALSE, NULL),
(5, 'Beverages', FALSE, NULL),
(6, 'Frozen Foods', TRUE, 90),
(7, 'Snacks', FALSE, NULL),
(8, 'Grains and Pulses', FALSE, NULL),
(9, 'Personal Care', FALSE, NULL),
(10, 'Household Essentials', FALSE, NULL)
ON DUPLICATE KEY UPDATE
name = VALUES(name),
is_perishable = VALUES(is_perishable),
shelf_life_days = VALUES(shelf_life_days);


-- 2. SUPPLIERS (15)
INSERT INTO supplier
(supplier_id, name, lead_time_days)
VALUES
(1, 'Fresh Farms Distributors', 1),
(2, 'City Dairy Suppliers', 1),
(3, 'Sunrise Bakery Wholesale', 1),
(4, 'Metro Food and Beverage Supply', 3),
(5, 'Green Harvest Traders', 2),
(6, 'Southern Grains Wholesale', 3),
(7, 'Daily Fresh Produce Supply', 1),
(8, 'Golden Fields Distributors', 2),
(9, 'Urban Frozen Foods Supply', 2),
(10, 'Prime Snacks Distribution', 2),
(11, 'Healthy Living Wholesale', 3),
(12, 'Bangalore Grocery Distributors', 2),
(13, 'Fresh Choice Suppliers', 1),
(14, 'National Consumer Products Supply', 4),
(15, 'ValueMart Wholesale', 3)
ON DUPLICATE KEY UPDATE
name = VALUES(name),
lead_time_days = VALUES(lead_time_days);


-- 3. PRODUCTS (30)
INSERT INTO product
(product_id, name, base_price, unit_cost, reorder_level,
 category_id, supplier_id)
VALUES
-- Dairy
(1, 'Milk 500ml', 30.00, 22.00, 20, 1, 2),
(2, 'Curd 500g', 35.00, 25.00, 15, 1, 2),
(3, 'Paneer 200g', 90.00, 68.00, 10, 1, 13),
(4, 'Butter 100g', 58.00, 43.00, 12, 1, 2),

-- Bakery
(5, 'Bread 400g', 40.00, 28.00, 15, 2, 3),
(6, 'Burger Buns 4pcs', 35.00, 24.00, 10, 2, 3),
(7, 'Rusk 200g', 45.00, 31.00, 10, 2, 3),

-- Fresh Produce
(8, 'Tomato 1kg', 40.00, 25.00, 20, 3, 1),
(9, 'Banana 1kg', 50.00, 32.00, 20, 3, 5),
(10, 'Potato 1kg', 35.00, 22.00, 20, 3, 7),
(11, 'Onion 1kg', 40.00, 26.00, 20, 3, 7),
(12, 'Apple 1kg', 160.00, 120.00, 10, 3, 5),

-- Packaged Food
(13, 'Rice 1kg', 70.00, 55.00, 10, 4, 6),
(14, 'Wheat Flour 1kg', 55.00, 42.00, 12, 4, 6),
(15, 'Cooking Oil 1L', 145.00, 120.00, 10, 4, 8),

-- Beverages
(16, 'Fruit Juice 1L', 100.00, 72.00, 10, 5, 4),
(17, 'Packaged Water 1L', 20.00, 10.00, 20, 5, 4),
(18, 'Soft Drink 750ml', 45.00, 32.00, 15, 5, 4),

-- Frozen Foods
(19, 'Frozen Peas 500g', 90.00, 65.00, 8, 6, 9),
(20, 'Frozen French Fries 500g', 130.00, 95.00, 8, 6, 9),
(21, 'Frozen Sweet Corn 500g', 85.00, 60.00, 8, 6, 9),

-- Snacks
(22, 'Biscuits 200g', 25.00, 17.00, 15, 7, 10),
(23, 'Potato Chips 100g', 30.00, 20.00, 15, 7, 10),
(24, 'Namkeen 200g', 55.00, 38.00, 12, 7, 10),

-- Grains and Pulses
(25, 'Toor Dal 1kg', 160.00, 130.00, 10, 8, 6),
(26, 'Moong Dal 1kg', 140.00, 112.00, 10, 8, 8),

-- Personal Care
(27, 'Bath Soap 100g', 40.00, 28.00, 12, 9, 14),
(28, 'Shampoo 180ml', 120.00, 88.00, 10, 9, 14),

-- Household Essentials
(29, 'Dishwash Liquid 500ml', 110.00, 78.00, 10, 10, 15),
(30, 'Laundry Detergent 1kg', 125.00, 92.00, 10, 10, 15)

ON DUPLICATE KEY UPDATE
name = VALUES(name),
base_price = VALUES(base_price),
unit_cost = VALUES(unit_cost),
reorder_level = VALUES(reorder_level),
category_id = VALUES(category_id),
supplier_id = VALUES(supplier_id);


-- =====================================================
-- VERIFICATION
-- =====================================================

SELECT COUNT(*) AS total_categories FROM category;
SELECT COUNT(*) AS total_suppliers FROM supplier;
SELECT COUNT(*) AS total_products FROM product;

SELECT
    p.product_id,
    p.name AS product_name,
    c.name AS category,
    s.name AS supplier,
    p.base_price,
    p.unit_cost,
    p.reorder_level
FROM product p
JOIN category c ON p.category_id = c.category_id
JOIN supplier s ON p.supplier_id = s.supplier_id
ORDER BY p.product_id;

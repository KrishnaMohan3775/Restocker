CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_match_donations`()
BEGIN

    INSERT INTO donation (
        batch_id,
        ngo_id,
        qty,
        status,
        offered_at,
        pickup_by,
        offer_unit_price
    )
    SELECT
        b.batch_id,
        n.ngo_id,

        LEAST(
            b.qty_remaining - b.qty_reserved,
            FLOOR(
                (
                    n.capacity_kg_per_day -
                    COALESCE((
                        SELECT SUM(d2.qty * p2.unit_weight_kg)
                        FROM donation d2
                        JOIN inventory_batch b2
                            ON b2.batch_id = d2.batch_id
                        JOIN product p2
                            ON p2.product_id = b2.product_id
                        WHERE d2.ngo_id = n.ngo_id
                          AND d2.pickup_by = b.expiry_date
                          AND d2.status IN (
                              'PENDING_APPROVAL',
                              'OFFERED',
                              'ACCEPTED'
                          )
                    ), 0)
                ) / p.unit_weight_kg
            )
        ),

        'PENDING_APPROVAL',
        NULL,
        b.expiry_date,
        ROUND(b.original_price * 0.50, 2)

    FROM inventory_batch b

    JOIN product p
        ON p.product_id = b.product_id

    JOIN category c
        ON c.category_id = p.category_id

    JOIN ngo n
        ON n.is_verified = 1
       AND n.capacity_kg_per_day > 0
       AND (
            n.accepts_categories IS NULL
            OR JSON_CONTAINS(
                n.accepts_categories,
                JSON_QUOTE(c.name)
            )
       )

    WHERE b.expiry_date IS NOT NULL
      AND DATEDIFF(b.expiry_date, CURDATE()) >= 2
      AND b.risk_score >= 0.70
      AND b.qty_remaining > b.qty_reserved
      AND p.unit_weight_kg > 0
      AND b.status IN ('ACTIVE', 'LOW_STOCK')

      AND NOT EXISTS (
          SELECT 1
          FROM donation d
          WHERE d.batch_id = b.batch_id
            AND d.status IN (
                'PENDING_APPROVAL',
                'OFFERED',
                'ACCEPTED'
            )
      )

      AND n.ngo_id = (
          SELECT n2.ngo_id
          FROM ngo n2
          WHERE n2.is_verified = 1
            AND n2.capacity_kg_per_day > 0
            AND (
                n2.accepts_categories IS NULL
                OR JSON_CONTAINS(
                    n2.accepts_categories,
                    JSON_QUOTE(c.name)
                )
            )
            AND (
                n2.capacity_kg_per_day -
                COALESCE((
                    SELECT SUM(d3.qty * p3.unit_weight_kg)
                    FROM donation d3
                    JOIN inventory_batch b3
                        ON b3.batch_id = d3.batch_id
                    JOIN product p3
                        ON p3.product_id = b3.product_id
                    WHERE d3.ngo_id = n2.ngo_id
                      AND d3.pickup_by = b.expiry_date
                      AND d3.status IN (
                          'PENDING_APPROVAL',
                          'OFFERED',
                          'ACCEPTED'
                      )
                ), 0)
            ) >= p.unit_weight_kg
          ORDER BY n2.capacity_kg_per_day DESC, n2.ngo_id
          LIMIT 1
      );

END
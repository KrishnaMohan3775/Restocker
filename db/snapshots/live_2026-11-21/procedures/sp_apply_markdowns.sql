CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_apply_markdowns`()
BEGIN
    UPDATE inventory_batch b
    SET b.current_price =
        CASE
            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 1
                 AND b.risk_score >= 0.60
                THEN ROUND(b.original_price * 0.50, 2)

            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 2
                 AND b.risk_score >= 0.50
                THEN ROUND(b.original_price * 0.65, 2)

            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 3
                 AND b.risk_score >= 0.40
                THEN ROUND(b.original_price * 0.80, 2)

            ELSE b.current_price
        END
    WHERE b.expiry_date IS NOT NULL
      AND b.expiry_date >= CURDATE()
      AND b.qty_remaining > 0
      AND b.qty_reserved = 0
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

      AND (
          (DATEDIFF(b.expiry_date, CURDATE()) <= 1
           AND b.risk_score >= 0.60
           AND b.current_price > ROUND(b.original_price * 0.50, 2))

          OR

          (DATEDIFF(b.expiry_date, CURDATE()) <= 2
           AND b.risk_score >= 0.50
           AND b.current_price > ROUND(b.original_price * 0.65, 2))

          OR

          (DATEDIFF(b.expiry_date, CURDATE()) <= 3
           AND b.risk_score >= 0.40
           AND b.current_price > ROUND(b.original_price * 0.80, 2))
      );
END
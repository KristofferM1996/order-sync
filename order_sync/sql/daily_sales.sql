-- Sales per day for orders in the ERP, with a running total.
-- The amounts are what the ERP has, so an order that was changed in the shop later still counts.
WITH days AS (
    SELECT o.order_date AS day, COUNT(*) AS orders, SUM(e.total_ore) AS total_ore
    FROM erp_orders AS e
    JOIN orders AS o ON o.order_no = e.order_no
    GROUP BY o.order_date
)
SELECT day, orders, ROUND(total_ore / 100.0, 2) AS total_nok,
       ROUND(SUM(total_ore) OVER (ORDER BY day) / 100.0, 2) AS running_total_nok
FROM days
ORDER BY day;

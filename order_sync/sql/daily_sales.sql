-- Sales per day for orders in the ERP, with a running total
WITH days AS (
    SELECT DATE(ordered_at) AS day, COUNT(*) AS orders, SUM(total_ore) AS total_ore
    FROM orders
    WHERE status = 'sent'
    GROUP BY DATE(ordered_at)
)
SELECT day, orders, ROUND(total_ore / 100.0, 2) AS total_nok,
       ROUND(SUM(total_ore) OVER (ORDER BY day) / 100.0, 2) AS running_total_nok
FROM days
ORDER BY day;

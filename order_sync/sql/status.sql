-- How many orders are in each status, and what they are worth
SELECT status, COUNT(*) AS orders, ROUND(SUM(total_ore) / 100.0, 2) AS total_nok
FROM orders
GROUP BY status
ORDER BY status;

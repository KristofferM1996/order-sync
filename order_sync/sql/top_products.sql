-- The five products with the highest sales
SELECT l.sku, SUM(l.quantity) AS sold, ROUND(SUM(l.quantity * l.unit_price_ore) / 100.0, 2) AS total_nok,
       RANK() OVER (ORDER BY SUM(l.quantity * l.unit_price_ore) DESC) AS place
FROM order_lines AS l
JOIN orders AS o ON o.order_no = l.order_no
WHERE o.status = 'sent'
GROUP BY l.sku
ORDER BY place, l.sku
LIMIT 5;

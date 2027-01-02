-- What is different in each order, with the shop's value next to the ERP's.
-- A difference that a person has approved is left out until the ERP's order changes again.
WITH both_systems AS (
    SELECT o.order_no, o.customer_no AS shop_customer, e.customer_no AS erp_customer,
           o.total_ore AS shop_total, e.total_ore AS erp_total
    FROM orders AS o
    JOIN erp_orders AS e ON e.order_no = o.order_no
    WHERE o.accepted_content IS NOT e.content
),
products AS (
    SELECT order_no, sku, unit_price_ore, quantity AS in_shop, 0 AS in_erp FROM order_lines
    UNION ALL
    SELECT order_no, sku, unit_price_ore, 0, quantity FROM erp_lines
)
SELECT order_no, 'customer' AS what, shop_customer AS in_shop, erp_customer AS in_erp
FROM both_systems
WHERE shop_customer <> erp_customer
UNION ALL
SELECT order_no, 'total', PRINTF('%.2f', shop_total / 100.0), PRINTF('%.2f', erp_total / 100.0)
FROM both_systems
WHERE shop_total IS NOT erp_total
UNION ALL
SELECT order_no, PRINTF('number of %s at %.2f', sku, unit_price_ore / 100.0), SUM(in_shop), SUM(in_erp)
FROM products
WHERE order_no IN (SELECT order_no FROM both_systems)
GROUP BY order_no, sku, unit_price_ore
HAVING SUM(in_shop) <> SUM(in_erp)
ORDER BY 1, 2;

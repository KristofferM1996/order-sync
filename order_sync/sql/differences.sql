-- Orders where our database and the ERP disagree. An empty result means they match.
-- A difference in content that a person has approved is left out until the ERP's order changes again.
WITH ours AS (
    SELECT order_no, sku, unit_price_ore, SUM(quantity) AS quantity
    FROM order_lines
    GROUP BY order_no, sku, unit_price_ore
),
theirs AS (
    SELECT order_no, sku, unit_price_ore, SUM(quantity) AS quantity
    FROM erp_lines
    GROUP BY order_no, sku, unit_price_ore
),
different_lines AS (
    SELECT DISTINCT COALESCE(ours.order_no, theirs.order_no) AS order_no
    FROM ours
    FULL OUTER JOIN theirs ON theirs.order_no = ours.order_no AND theirs.sku = ours.sku
                          AND theirs.unit_price_ore = ours.unit_price_ore
    WHERE ours.quantity IS NOT theirs.quantity
),
compared AS (
    SELECT COALESCE(o.order_no, e.order_no) AS order_no,
           ROUND(o.total_ore / 100.0, 2) AS our_total,
           ROUND(e.total_ore / 100.0, 2) AS erp_total,
           CASE
               WHEN o.order_no IS NULL THEN 'only in the ERP'
               WHEN e.order_no IS NULL AND o.erp_no IS NOT NULL THEN 'sent, but missing in the ERP'
               WHEN e.order_no IS NULL THEN NULL
               WHEN o.erp_no IS NULL THEN 'in the ERP, but not marked as sent'
               WHEN o.erp_no <> e.erp_no THEN 'different ERP number'
               WHEN o.accepted_content = e.content THEN NULL
               WHEN o.customer_no <> e.customer_no THEN 'different customer'
               WHEN o.total_ore IS NOT e.total_ore THEN 'different total'
               WHEN d.order_no IS NOT NULL THEN 'different lines'
           END AS difference
    FROM orders AS o
    FULL OUTER JOIN erp_orders AS e ON e.order_no = o.order_no
    LEFT JOIN different_lines AS d ON d.order_no = o.order_no
)
SELECT order_no, our_total, erp_total, difference
FROM compared
WHERE difference IS NOT NULL
ORDER BY order_no;

-- Orders where our database and the ERP disagree. An empty result means they match.
SELECT COALESCE(o.order_no, e.order_no) AS order_no,
       ROUND(o.total_ore / 100.0, 2) AS our_total,
       ROUND(e.total_ore / 100.0, 2) AS erp_total,
       CASE
           WHEN o.order_no IS NULL THEN 'only in the ERP'
           WHEN e.order_no IS NULL THEN 'sent, but missing in the ERP'
           WHEN o.erp_no IS NULL THEN 'in the ERP, but not marked as sent'
           WHEN o.erp_no <> e.erp_no THEN 'different ERP number'
           ELSE 'different total'
       END AS difference
FROM orders AS o
FULL OUTER JOIN erp_orders AS e ON e.order_no = o.order_no
WHERE o.order_no IS NULL
   OR (e.order_no IS NULL AND o.erp_no IS NOT NULL)
   OR (e.order_no IS NOT NULL AND (o.erp_no IS NULL OR o.erp_no <> e.erp_no OR o.total_ore IS NOT e.total_ore))
ORDER BY 1;

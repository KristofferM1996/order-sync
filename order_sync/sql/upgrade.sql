-- Moves a database from the first version of the program to the tables in schema.sql
INSERT INTO orders (order_no, status, reason, customer_no, ordered_at, order_date, updated_at, total_ore,
                    content_hash, sent_hash, erp_no, sent_at)
SELECT order_no, status, reason, customer_no, ordered_at, order_date(ordered_at), updated_at, total_ore,
       content_hash, CASE WHEN status = 'sent' THEN content_hash END, erp_no, sent_at
FROM old_orders;

INSERT INTO order_lines SELECT order_no, line_no, sku, quantity, unit_price_ore FROM old_lines;

INSERT INTO order_events (order_no, at, event, detail)
SELECT order_no, sent_at, 'sent', erp_no FROM old_orders WHERE sent_at IS NOT NULL;

DROP TABLE old_lines;
DROP TABLE old_orders;

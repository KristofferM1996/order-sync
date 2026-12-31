-- Orders a person must look at, oldest first
SELECT order_no, customer_no, ordered_at, reason
FROM orders
WHERE status = 'review'
ORDER BY ordered_at, order_no;

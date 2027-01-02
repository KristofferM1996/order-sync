-- Everything that has happened to one order, oldest first
SELECT at, event, detail
FROM order_events
WHERE order_no = ?
ORDER BY event_id;

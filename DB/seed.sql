USE store_inventory;

INSERT INTO stores (name, city)
SELECT 'Store ' || i::STRING,
       (ARRAY['Cairo','Alex','Giza','Aswan','Luxor'])[1 + (i % 5)]
FROM generate_series(1, 5) AS g(i);

INSERT INTO products (sku, name, price)
SELECT 'SKU-' || i::STRING,
       'Product ' || i::STRING,
       round((random()*500 + 5)::DECIMAL, 2)
FROM generate_series(1, 1000) AS g(i);

INSERT INTO inventory (store_id, product_id, quantity)
SELECT s.store_id, p.product_id, 100
FROM stores s CROSS JOIN products p;
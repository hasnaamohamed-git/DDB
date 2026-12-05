CREATE DATABASE IF NOT EXISTS store_inventory;
USE store_inventory;

CREATE TABLE stores (
    store_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        STRING NOT NULL,
    city        STRING NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_stores_city (city)
);

CREATE TABLE products (
    product_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku         STRING NOT NULL UNIQUE,
    name        STRING NOT NULL,
    price       DECIMAL(10,2) NOT NULL CHECK (price >= 0),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE inventory (
    store_id    UUID NOT NULL REFERENCES stores(store_id),
    product_id  UUID NOT NULL REFERENCES products(product_id),
    quantity    INT NOT NULL CHECK (quantity >= 0),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (store_id, product_id),
    INDEX idx_inventory_product (product_id) STORING (quantity)
);

CREATE TABLE orders (
    order_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    store_id     UUID NOT NULL REFERENCES stores(store_id),
    customer_ref STRING NOT NULL,
    status       STRING NOT NULL DEFAULT 'CONFIRMED'
                 CHECK (status IN ('PENDING','CONFIRMED','CANCELLED')),
    total_amount DECIMAL(12,2) NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_orders_store_created (store_id, created_at DESC),
    INDEX idx_orders_customer (customer_ref)
);

CREATE TABLE order_items (
    order_id    UUID NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    product_id  UUID NOT NULL REFERENCES products(product_id),
    quantity    INT NOT NULL CHECK (quantity > 0),
    unit_price  DECIMAL(10,2) NOT NULL,
    PRIMARY KEY (order_id, product_id)
);

CREATE TABLE idempotency_keys (
    idempotency_key UUID PRIMARY KEY,
    request_hash    STRING NOT NULL,
    order_id        UUID REFERENCES orders(order_id),
    status          STRING NOT NULL DEFAULT 'COMPLETED',
    response_body   JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_idem_created (created_at)
);
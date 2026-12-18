ALTER TABLE idempotency_keys ADD COLUMN created_at timestamptz;

UPDATE idempotency_keys AS keys
SET created_at = orders.created_at
FROM orders
WHERE keys.order_id = orders.id;

ALTER TABLE idempotency_keys
    ALTER COLUMN created_at SET DEFAULT now(),
    ALTER COLUMN created_at SET NOT NULL;

CREATE INDEX ix_idempotency_keys_created_at ON idempotency_keys(created_at);

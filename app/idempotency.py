import hashlib
import json
import uuid

from psycopg.types.json import Jsonb

from app.transactions import create_order, run_transaction


class IdempotencyKeyReuseError(ValueError):
    """
    Raised when the same idempotency key is sent with a different request body.
    """


def normalize_key(idempotency_key):
    """
    Validate an idempotency key and return it as a UUID.

    The idempotency_keys table stores the key as UUID, so the value that
    arrives in the Idempotency-Key header must be a UUID as well.
    """
    if idempotency_key is None or str(idempotency_key).strip() == "":
        raise ValueError("Idempotency-Key header is required")

    try:
        return uuid.UUID(str(idempotency_key).strip())
    except (ValueError, AttributeError):
        raise ValueError("Idempotency-Key must be a UUID")


def build_request_hash(store_id, customer_ref, items):
    """
    Build a stable fingerprint of an order request.

    The same idempotency key may only be reused for the same request,
    so the fingerprint has to ignore item order and combine duplicate
    products exactly the way create_order does.
    """
    combined_items = {}

    for item in items:
        product_id = str(item["product_id"])
        quantity = int(item["quantity"])
        combined_items[product_id] = combined_items.get(product_id, 0) + quantity

    payload = {
        "store_id": str(store_id),
        "customer_ref": str(customer_ref),
        "items": [
            {"product_id": product_id, "quantity": quantity}
            for product_id, quantity in sorted(combined_items.items())
        ],
    }

    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_stored_response(conn, idempotency_key):
    """
    Read the idempotency record for this key, if it exists.
    Must be called inside a transaction.
    """
    cursor = conn.execute(
        """
        SELECT request_hash, status, response_body
        FROM idempotency_keys
        WHERE idempotency_key = %s
        """,
        (idempotency_key,)
    )

    return cursor.fetchone()


def claim_key(conn, idempotency_key, request_hash):
    """
    Insert the idempotency record before the order is created.

    This INSERT is what serializes two concurrent requests that carry the
    same key: the primary key on idempotency_key lets only one of them
    write the row, the other one is retried and then finds the stored
    response. Must be called inside a transaction.
    """
    conn.execute(
        """
        INSERT INTO idempotency_keys (idempotency_key, request_hash, status)
        VALUES (%s, %s, 'IN_PROGRESS')
        """,
        (idempotency_key, request_hash)
    )


def store_response(conn, idempotency_key, order_id, response):
    """
    Attach the order and its response body to the idempotency record.
    Must be called inside the same transaction that created the order.
    """
    conn.execute(
        """
        UPDATE idempotency_keys
        SET status = 'COMPLETED',
            order_id = %s,
            response_body = %s
        WHERE idempotency_key = %s
        """,
        (uuid.UUID(str(order_id)), Jsonb(response), idempotency_key)
    )


def create_order_once(conn, idempotency_key, request_hash, store_id, customer_ref, items):
    """
    Create the order, or return the response stored for this key.

    The idempotency record and the order are written in the same
    transaction, so a crash or a rolled back transaction leaves no
    half-finished key behind and the client can safely retry.
    """
    stored = load_stored_response(conn, idempotency_key)

    if stored is not None:
        stored_hash, status, stored_body = stored

        if stored_hash != request_hash:
            raise IdempotencyKeyReuseError(
                "Idempotency-Key was already used for a different request"
            )

        if stored_body is None:
            # Only possible if a row was committed without its response,
            # which the single-transaction design prevents.
            raise IdempotencyKeyReuseError(
                "Idempotency-Key is still in progress, retry the request"
            )

        response = dict(stored_body)
        response["replayed"] = True
        return response

    claim_key(conn, idempotency_key, request_hash)

    response = create_order(conn, store_id, customer_ref, items)

    store_response(
        conn,
        idempotency_key,
        response["order_id"],
        response
    )

    response["replayed"] = False
    return response


def place_order_once(idempotency_key, store_id, customer_ref, items):
    """
    Place an order exactly once for a given idempotency key.

    A repeated request with the same key returns the stored response
    instead of creating a second order.
    """
    key = normalize_key(idempotency_key)
    request_hash = build_request_hash(store_id, customer_ref, items)

    return run_transaction(
        lambda conn: create_order_once(
            conn,
            key,
            request_hash,
            store_id,
            customer_ref,
            items
        )
    )

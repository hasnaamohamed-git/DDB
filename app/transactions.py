import time
import psycopg

from app.db import get_connection, rotate_node
from decimal import Decimal

# CockroachDB asks the client to retry the whole transaction.
RETRYABLE_SQLSTATE = "40001"

# Another request already stored this idempotency key.
DUPLICATE_KEY_SQLSTATE = "23505"

# SQLSTATE class 08 = connection exception (node down, connection reset).
CONNECTION_ERROR_CLASS = "08"

# The server is shutting down (for example "docker stop roach2").
SERVER_SHUTDOWN_SQLSTATES = {"57P01", "57P02", "57P03"}


def is_connection_error(error):
    """
    True when the error means the connection to the node is gone,
    so the transaction has to be retried on another connection.
    """
    if isinstance(error, psycopg.OperationalError):
        return True

    sqlstate = getattr(error, "sqlstate", None) or ""

    if sqlstate in SERVER_SHUTDOWN_SQLSTATES:
        return True

    return sqlstate.startswith(CONNECTION_ERROR_CLASS)


def run_transaction(transaction_function, max_retries=5, max_connection_retries=8):
    """
    Run a transaction and retry if CockroachDB
    returns a serialization failure (SQLSTATE 40001).

    A lost connection is retried as well: the transaction never committed,
    so it is safe to run it again on the next node in the cluster.
    """
    if max_retries < 1:
        raise ValueError("max_retries must be at least 1")

    serialization_attempts = 0
    connection_attempts = 0

    while True:
        try:
            with get_connection() as conn:
                with conn.transaction():
                    conn.execute(
                        "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"
                    )

                    result = transaction_function(conn)

                return result

        except psycopg.Error as error:
            sqlstate = getattr(error, "sqlstate", None)

            # A duplicate idempotency key means a concurrent request
            # committed first. Retrying reads its stored response.
            if sqlstate == DUPLICATE_KEY_SQLSTATE:
                serialization_attempts += 1

                if serialization_attempts >= max_retries:
                    raise

                time.sleep(0.1 * (2 ** (serialization_attempts - 1)))
                continue

            if sqlstate != RETRYABLE_SQLSTATE:
                if not is_connection_error(error):
                    raise

                connection_attempts += 1

                if connection_attempts >= max_connection_retries:
                    raise

                # The node that failed must not be used again right away.
                # HAProxy needs a few seconds to mark a stopped node down,
                # so the backoff is capped at 2 seconds instead of doubling
                # without a limit.
                rotate_node()
                time.sleep(min(0.25 * (2 ** (connection_attempts - 1)), 2.0))
                continue

            serialization_attempts += 1

            if serialization_attempts >= max_retries:
                raise

            # Exponential backoff before retrying
            time.sleep(0.1 * (2 ** (serialization_attempts - 1)))


def decrement_inventory(conn, store_id, product_id, quantity):
    """
    Decrease inventory only if enough stock is available.
    Must be called inside a transaction.
    """

    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("Quantity must be a positive integer")

    cursor = conn.execute(
        """
        UPDATE inventory
        SET quantity = quantity - %s,
            updated_at = now()
        WHERE store_id = %s
          AND product_id = %s
          AND quantity >= %s
        RETURNING quantity
        """,
        (quantity, store_id, product_id, quantity)
    )

    row = cursor.fetchone()

    if row is None:
        raise ValueError(
            "Insufficient stock or inventory record not found"
        )

    return row[0]


def create_order(conn, store_id, customer_ref, items):
    """
    Create an order and its items inside an existing transaction.
    """

    if not items:
        raise ValueError("Order must contain at least one item")

    # Validate and combine duplicate products
    combined_items = {}

    for item in items:
        product_id = item["product_id"]
        quantity = item["quantity"]

        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Quantity must be a positive integer")

        combined_items[product_id] = (
            combined_items.get(product_id, 0) + quantity
        )

    # Get product prices and validate products before creating the order
    validated_items = []
    total_amount = Decimal("0.00")

    for product_id, quantity in combined_items.items():
        product_cursor = conn.execute(
            """
            SELECT price
            FROM products
            WHERE product_id = %s
            """,
            (product_id,)
        )

        product = product_cursor.fetchone()

        if product is None:
            raise ValueError(f"Product not found: {product_id}")

        unit_price = product[0]
        total_amount += unit_price * quantity

        validated_items.append({
            "product_id": product_id,
            "quantity": quantity,
            "unit_price": unit_price
        })

    # Create the order
    order_cursor = conn.execute(
        """
        INSERT INTO orders (store_id, customer_ref, status, total_amount)
        VALUES (%s, %s, 'CONFIRMED', %s)
        RETURNING order_id
        """,
        (store_id, customer_ref, total_amount)
    )

    order_id = order_cursor.fetchone()[0]

    for item in validated_items:
        product_id = item["product_id"]
        quantity = item["quantity"]
        unit_price = item["unit_price"]

        decrement_inventory(
            conn, store_id, product_id, quantity
        )

        conn.execute(
            """
            INSERT INTO order_items
                (order_id, product_id, quantity, unit_price)
            VALUES (%s, %s, %s, %s)
            """,
            (order_id, product_id, quantity, unit_price)
        )

    return {
        "order_id": str(order_id),
        "total_amount": str(total_amount),
        "status": "CONFIRMED"
    }


def place_order(store_id, customer_ref, items):
    """
    Create an order with automatic transaction retries.

    Kept unchanged for the Task 4 flow. The order endpoint now uses
    place_order_once from app/idempotency.py, which calls create_order
    inside the same retry loop and records the idempotency key.
    """

    return run_transaction(
        lambda conn: create_order(
            conn,
            store_id,
            customer_ref,
            items
        )
    )

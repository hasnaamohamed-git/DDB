
import time
import psycopg

from app.db import get_connection
from decimal import Decimal

def run_transaction(transaction_function, max_retries=5):
    """
    Run a transaction and retry if CockroachDB
    returns a serialization failure (SQLSTATE 40001).
    """
    if max_retries < 1:
         raise ValueError("max_retries must be at least 1")


    for attempt in range(max_retries):
        try:
            with get_connection() as conn:
                with conn.transaction():
                    conn.execute(
                        "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"
                    )

                    result = transaction_function(conn)

                return result

        except psycopg.Error as error:
            if error.sqlstate != "40001":
                raise

            if attempt == max_retries - 1:
                raise

            # Exponential backoff before retrying
            time.sleep(0.1 * (2 ** attempt))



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
    """

    return run_transaction(
        lambda conn: create_order(
            conn,
            store_id,
            customer_ref,
            items
        )
    )

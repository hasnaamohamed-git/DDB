
from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

from app.db import active_node, get_connection
from app.idempotency import (
    IdempotencyKeyReuseError,
    place_order_once,
)

app = FastAPI(title="Store Inventory API")


class OrderItem(BaseModel):
    product_id: str
    quantity: int = Field(gt=0)


class OrderRequest(BaseModel):
    store_id: str
    customer_ref: str
    items: list[OrderItem]


@app.post("/orders")
def create_order_endpoint(
    request: OrderRequest,
    response: Response,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    )
):
    """
    Create an order once per idempotency key.

    A retried request with the same key and the same body returns the
    stored response instead of creating a second order.
    """
    try:
        result = place_order_once(
            idempotency_key,
            request.store_id,
            request.customer_ref,
            [
                {
                    "product_id": item.product_id,
                    "quantity": item.quantity
                }
                for item in request.items
            ]
        )

        replayed = result.pop("replayed", False)

        if replayed:
            response.headers["Idempotency-Replayed"] = "true"

        return result

    except IdempotencyKeyReuseError as error:
        raise HTTPException(
            status_code=409,
            detail=str(error)
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except ConnectionError as error:
        raise HTTPException(
            status_code=503,
            detail=str(error)
        )


@app.get("/health/db")
def database_health():
    """
    Report which node the application is using.

    During the failover demo this endpoint shows the application moving
    to another node after one node is stopped.
    """
    try:
        with get_connection() as conn:
            conn.execute("SELECT 1")

        return {
            "database": "up",
            "active_node": active_node()
        }

    except Exception as error:
        return {
            "database": "down",
            "active_node": active_node(),
            "error": str(error)
        }


from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from app.transactions import place_order

app = FastAPI(title="Store Inventory API")


class OrderItem(BaseModel):
    product_id: str
    quantity: int = Field(gt=0)


class OrderRequest(BaseModel):
    store_id: str
    customer_ref: str
    items: list[OrderItem]


@app.post("/orders")
def create_order_endpoint(request: OrderRequest):
    try:
        result = place_order(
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
        return result

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

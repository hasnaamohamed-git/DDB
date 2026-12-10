
# Task 4 - Transactions and Isolation

## 1. Serializable Isolation
All order transactions use SERIALIZABLE isolation level.

## 2. Automatic Transaction Retry
The application retries transactions when CockroachDB returns SQLSTATE 40001.

Retry mechanism:
- Maximum attempts: 5
- Exponential backoff: 0.1, 0.2, 0.4, 0.8 seconds

Test result:
- Attempt 1: Simulated serialization failure
- Attempt 2: Simulated serialization failure
- Attempt 3: SUCCESS

Note: This test simulated serialization failures to verify the retry mechanism. It did not generate a real database concurrency conflict.

## 3. Inventory Protection
Inventory is decremented inside the order transaction using a conditional UPDATE.

The update succeeds only when sufficient stock is available.

Overselling test:
- Initial inventory: 18
- Requested quantity: 25
- Result: Insufficient stock error
- Inventory remained: 18
- No order was created.

## 4. Successful Order Creation
API endpoint: POST /orders

Test result:
- HTTP Status: 200
- Order Status: CONFIRMED
- Total Amount: 15000.00
- Inventory decreased from 18 to 17.

## 5. Conclusion
The transaction functions, SERIALIZABLE isolation, inventory protection, automatic retry logic, and order creation API were implemented and tested.

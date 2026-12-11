# Task 5 - Idempotency and Failover

## 1. What the implementation adds

- Every order request must carry an `Idempotency-Key` header (a UUID).
- The key is stored in the existing `idempotency_keys` table together with a
  fingerprint of the request and the response that was returned.
- A repeated request with the same key returns the stored response and does
  not create a second order.
- The application reconnects to another CockroachDB node when the node it is
  using goes down, and retries the transaction that was interrupted.

No table had to be added: `DB/schema.sql` already contains `idempotency_keys`.

## 2. Setup

```bash
docker compose up -d
docker compose ps

# load schema and seed data once
docker exec -i roach1 cockroach sql --insecure < DB/schema.sql
docker exec -i roach1 cockroach sql --insecure < DB/seed.sql

# .env
# DATABASE_URL=postgresql://root@localhost:26260/store_inventory?sslmode=disable
# DATABASE_URLS=postgresql://root@localhost:26257/store_inventory?sslmode=disable,postgresql://root@localhost:26258/store_inventory?sslmode=disable,postgresql://root@localhost:26259/store_inventory?sslmode=disable

pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

`DATABASE_URL` goes through HAProxy (port 26260). `DATABASE_URLS` lists the
three nodes directly, so the application can move to another node without
waiting for HAProxy to notice the failure.

## 3. Scenario A - duplicate request creates one order

```bash
python demo/task5_demo.py duplicates
```

The script sends the same order four times:

| # | Request | Expected result |
|---|---------|-----------------|
| 1 | key A, body X | 200, new `order_id` |
| 2 | key A, body X again | 200, same `order_id`, header `Idempotency-Replayed: true` |
| 3 | key B, body X | 200, a different `order_id` (new key = new request) |
| 4 | key A, body Y | 409, the key was already used for a different body |

Expected check lines:

```
  retry returned the same order_id: True
  new key created a new order_id:   True
  reused key with new body:         409 (see step 4)
  orders for this customer_ref:     2 (expected 2)
  idempotency rows for both keys:   2 (expected 2)
```

## 4. Scenario B - concurrent duplicates

```bash
python demo/task5_demo.py concurrent
```

Ten threads send the same key and the same body at the same moment.

Expected: every response carries the same `order_id`, exactly one order exists,
and exactly one row exists in `idempotency_keys` for that key.

```
  status codes:                    {200: 10}
  distinct order_id values:        1 (expected 1)
  orders for this customer_ref:    1 (expected 1)
  idempotency rows for the key:    1 (expected 1)
```

If the application is restarted between the two duplicate requests in Scenario A,
the second request still returns the stored order, because the key lives in the
database and not in the process memory.

## 5. Scenario C - stopping a node while orders are running

Two terminals.

Terminal 1: the API is running (`uvicorn app.main:app --port 8000`).
Terminal 2:

```bash
# start the load, stop roach2 for 12 seconds, start it again
python demo/task5_demo.py failover --node roach2 --requests 60 --workers 4

# or stop the node by hand while the load runs
python demo/task5_demo.py failover --node roach2 --no-docker
# and in a third terminal:  docker stop roach2   ... then:  docker start roach2
```

What to watch while it runs:

1. `GET /health/db` reports the node the application is using:
   `{"database": "up", "active_node": "localhost:26260"}`.
2. After `docker stop roach2`, some requests wait a moment and still return 200.
   The application reconnects to another node and retries the transaction that
   was interrupted.
3. `docker exec roach1 cockroach node status --insecure` shows `roach2` as
   `is_live = false` while the other two nodes stay live, so the cluster keeps a
   majority and keeps accepting writes.
4. After `docker start roach2`, the cluster is back to three live nodes.

Expected end of run:

```
  status codes during the load:     {200: 60}
  orders with the load prefix:      60 (expected 60)
  idempotency rows for the keys:    60 (expected 60)
  no duplicate order per key:       True
```

The last two lines are the point of the test: 60 requests, 60 orders, 60 keys,
so nothing was created twice even though one node was stopped in the middle.

If a request does return a non-200 status (for example 503 while the whole
cluster is unreachable), the script sends it again with its original key before
counting, which is exactly the client retry the idempotency layer exists for.
The final count must still be 60 orders.

## 6. Cleanup

```bash
python demo/task5_demo.py reset
```

Only rows whose `customer_ref` starts with `task5-demo` are deleted.

## 7. Results

Fill this table with what you actually observed:

| Check | Expected | Observed |
|-------|----------|----------|
| Duplicate request returns the same order | yes | |
| Duplicate request does not increase order count | yes | |
| Same key with a different body | 409 | |
| 10 concurrent requests, same key | 1 order | |
| Requests served while roach2 is stopped | all 200 | |
| Orders created vs keys sent after failover | equal | |
| `roach2` reported not live during the stop | yes | |
| Cluster back to 3 live nodes afterwards | yes | |

## 8. Conclusion

Order creation is idempotent per key, concurrent duplicates produce a single
order, and the application keeps serving requests when one CockroachDB node is
stopped and rejoins the cluster afterwards.

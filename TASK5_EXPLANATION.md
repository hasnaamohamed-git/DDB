# Task 5 - Idempotency and Failover

## What the task asks for

Two things have to hold for the order API:

1. A retried or duplicated request must never create a second order.
2. The application must keep working when one CockroachDB node goes down,
   and must reconnect to the cluster by itself.

The deliverable is the code plus a run where a node is stopped while orders
are being created.

## Part 1: idempotent order creation

### The problem

A client sends `POST /orders`. The server creates the order, then the response
is lost: the connection drops, the node restarts, the client times out. The
client does the normal thing and sends the request again. Without protection,
the customer is charged for two orders and the inventory is decremented twice.

A timeout never tells the client whether the write happened. That is why the
decision has to be made on the server side.

### The design

The client sends an `Idempotency-Key` header, a UUID it generates once per
order attempt and reuses on every retry of that same attempt.

Inside one transaction, the application does four steps:

1. `SELECT` the key from `idempotency_keys`.
2. If the key exists and the request fingerprint matches, return the stored
   response. Nothing is written.
3. If the key does not exist, `INSERT` it with status `IN_PROGRESS`. This
   `INSERT` claims the key.
4. Create the order, then `UPDATE` the key row with the order id, the status
   `COMPLETED` and the response body, and commit.

Because the claim, the order and the stored response commit together, a crash
or a rollback leaves no key behind. A half-written key can never block a
legitimate retry, and a committed order always has its response stored.

### Why the database decides, not the application

The primary key on `idempotency_keys.idempotency_key` is the only place where
two requests can be ordered reliably. An in-memory set of seen keys would fail
as soon as uvicorn runs more than one worker, or after a restart, or when the
request lands on a different process.

Two duplicate requests arriving at the same moment both find no row and both
try to insert. CockroachDB runs them at SERIALIZABLE, so only one can commit;
the other gets SQLSTATE 40001 and the existing retry loop runs it again. On the
second run the key is there, so it returns the stored response. The unique key
turns a race into a retry, and the retry turns into a read.

### Why the response is stored

Returning `409` for a duplicate would be technically correct and useless to
the client: the client still would not know its `order_id`. Storing
`response_body` means the retry gets the original answer, including the same
`order_id` and total, with the header `Idempotency-Replayed: true`.

### Why the request fingerprint

`request_hash` is a SHA-256 of the store, the customer and the normalized items
(duplicate products combined, item order ignored). If the same key arrives with
a different body, that is a client bug, and answering with the old order would
hide it. The API returns `409` instead.

## Part 2: connection failover

### Two layers

**HAProxy** already sits in front of the three nodes on port 26260 and checks
them every 3 seconds. After three failed checks it stops sending traffic to a
dead node. This handles new connections.

**The application** handles what HAProxy cannot: a connection that dies in the
middle of a transaction, and the few seconds before HAProxy has marked the node
down.

`app/db.py` keeps a list of nodes (`DATABASE_URL` first, then `DATABASE_URLS`).
`get_connection()` tries the current node, and if the connection is refused it
moves to the next node and tries again, with a short backoff. The node that
failed is not used again right away.

`run_transaction()` in `app/transactions.py` now also catches connection errors
(SQLSTATE class `08`, and `57P01`/`57P02`/`57P03` for a server shutting down).
When the connection is lost, the transaction is rolled back by CockroachDB, so
it is safe to run it again on a fresh connection, which goes to a healthy node.

### What happens, step by step, when `docker stop roach2` runs

1. CockroachDB on `roach2` shuts down. Its TCP connections close.
2. A request that was using `roach2` gets a connection error. The transaction
   did not commit, so nothing was written. `run_transaction` rotates the node
   and runs the whole transaction again on `roach1` or `roach3`.
3. A new request connects through HAProxy, or directly to the next node in
   `DATABASE_URLS`. It is served normally.
4. For a few seconds HAProxy still believes `roach2` is alive and may send a
   connection there. That connection fails, and the same retry handles it.
5. The cluster still has two of three nodes, which is a majority, so writes
   continue. The ranges that lived on `roach2` are served by the other two.
6. `docker start roach2` brings the node back. It rejoins, catches up, and
   HAProxy marks it healthy again after two successful checks.
7. The application keeps using whichever node worked. Nothing has to be
   restarted.

### Why the two parts belong together

Failover means transactions get retried. Retrying a transaction is exactly the
situation that creates duplicate orders. So the retry logic from Task 4, the
reconnect logic, and the idempotency key are one mechanism: the database is
allowed to make the application try again, and the key guarantees that trying
again is free.

Without the key, failover would trade availability for correctness: requests
would succeed, but some of them twice. With the key, a retry after a lost
response returns the order that already exists.

## How this connects to the other tasks

| Task | What it provides | How Task 5 uses it |
|------|------------------|--------------------|
| 1 - cluster | `docker-compose.yml` with three nodes and HAProxy | Gives the cluster a majority when one node stops, and gives the app a failover address |
| 2 - schema | `idempotency_keys` table, `orders`, `order_items`, `inventory` | The key table was already defined and unused; Task 5 is what finally uses it |
| 3 - API | `POST /orders` in `app/main.py` | The endpoint now requires `Idempotency-Key` and returns `409` or `503` with the right meaning |
| 4 - transactions | SERIALIZABLE isolation, 40001 retry, conditional inventory update | Task 5 extends the same retry loop with connection errors and duplicate keys, and keeps the order and the key in one transaction |
| 5 - this part | idempotency, failover, stopped-node scenario | - |
| 6 | the remaining part of the project | not touched |

Nothing from Tasks 1 to 4 was changed in behaviour: isolation level, retry
count and backoff for `40001`, and the conditional `UPDATE` on inventory all
stay as they were. `place_order()` still exists and still works, so any test
written for Task 4 keeps passing.

## Questions likely to come up

**Why not check for a duplicate order by customer and total?**
Because two real orders can be identical. Only a key that the client chooses
identifies "this same attempt".

**What if the client sends no key?**
The request is rejected with `400`. If keys were optional, the protection would
be optional too.

**What if the client reuses a key days later for a new order?**
It gets `409`, which is correct: a key identifies one attempt. A real system
would also expire old keys; the schema already has `created_at` and an index
for that, but no cleanup job is part of this task.

**Why is the key a UUID?**
Because `DB/schema.sql` declares `idempotency_key UUID PRIMARY KEY`. The API
validates the header against that type instead of changing the schema.

**Does the retry loop hide real outages?**
It retries a bounded number of times (8 connection attempts, capped backoff).
When every node is down the API returns `503`, which is the honest answer.

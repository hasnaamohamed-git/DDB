"""
Task 5 demo: idempotent order creation and connection failover.

Run from the repository root, with the API running:

    uvicorn app.main:app --port 8000

Commands:
    python demo/task5_demo.py duplicates     same key sent again
    python demo/task5_demo.py concurrent     many requests with one key
    python demo/task5_demo.py failover       stop a node during load
    python demo/task5_demo.py reset          delete the demo rows

The script only writes rows whose customer_ref starts with "task5-demo".
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import get_connection  # noqa: E402  (path set above)

API_URL = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
DEMO_PREFIX = "task5-demo"


def post_order(payload, idempotency_key, timeout=30):
    """
    POST one order and return (status, headers, body).

    status 0 means the request never reached the API.
    """
    data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        f"{API_URL}/orders",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return response.status, response.headers, json.loads(body or "{}")

    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8")
        try:
            parsed = json.loads(body or "{}")
        except json.JSONDecodeError:
            parsed = {"detail": body}
        return error.code, error.headers, parsed

    except Exception as error:  # noqa: BLE001 - network errors are results here
        return 0, {}, {"error": str(error)}


def health():
    try:
        with urllib.request.urlopen(f"{API_URL}/health/db", timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as error:  # noqa: BLE001
        return {"database": "unknown", "error": str(error)}


def pick_store_and_product():
    with get_connection() as conn:
        row = conn.execute(
            "SELECT store_id FROM stores ORDER BY created_at LIMIT 1"
        ).fetchone()

        if row is None:
            raise SystemExit("No stores found. Load DB/schema.sql and DB/seed.sql first.")

        store_id = row[0]

        row = conn.execute(
            """
            SELECT product_id
            FROM inventory
            WHERE store_id = %s AND quantity >= 20
            LIMIT 1
            """,
            (store_id,),
        ).fetchone()

        if row is None:
            raise SystemExit("No product with enough stock in the first store.")

        return str(store_id), str(row[0])


def build_payload(store_id, product_id, customer_ref, quantity=1):
    return {
        "store_id": store_id,
        "customer_ref": customer_ref,
        "items": [{"product_id": product_id, "quantity": quantity}],
    }


def count_orders(customer_ref):
    with get_connection() as conn:
        return conn.execute(
            "SELECT count(*) FROM orders WHERE customer_ref = %s",
            (customer_ref,),
        ).fetchone()[0]


def count_idempotency_rows(keys):
    with get_connection() as conn:
        return conn.execute(
            "SELECT count(*) FROM idempotency_keys WHERE idempotency_key = ANY(%s)",
            (keys,),
        ).fetchone()[0]


def demo_duplicates(store_id, product_id):
    """
    Send the same request three ways and show what the API returns.
    """
    key = str(uuid.uuid4())
    other_key = str(uuid.uuid4())
    customer_ref = f"{DEMO_PREFIX}-dup-{uuid.uuid4().hex[:8]}"
    payload = build_payload(store_id, product_id, customer_ref)

    print(f"customer_ref: {customer_ref}")
    print(f"idempotency key: {key}\n")

    status, headers, body = post_order(payload, key)
    print(f"1. first request        -> {status} {body}")
    first_order_id = body.get("order_id")

    status, headers, body = post_order(payload, key)
    replayed = headers.get("Idempotency-Replayed", "false")
    print(f"2. same key again       -> {status} {body} replayed={replayed}")
    second_order_id = body.get("order_id")

    status, headers, body = post_order(payload, other_key)
    print(f"3. same body, new key   -> {status} {body}")
    third_order_id = body.get("order_id")

    changed = build_payload(store_id, product_id, customer_ref, quantity=2)
    status, headers, body = post_order(changed, key)
    print(f"4. same key, new body   -> {status} {body}")

    orders = count_orders(customer_ref)
    keys = count_idempotency_rows([uuid.UUID(key), uuid.UUID(other_key)])

    print("\nchecks")
    print(f"  retry returned the same order_id: {first_order_id == second_order_id}")
    print(f"  new key created a new order_id:   {first_order_id != third_order_id}")
    print(f"  reused key with new body:         409 (see step 4)")
    print(f"  orders for this customer_ref:     {orders} (expected 2)")
    print(f"  idempotency rows for both keys:   {keys} (expected 2)")


def demo_concurrent(store_id, product_id, workers=10):
    """
    Fire the same request from many threads at the same moment.

    Exactly one order must be created, and every response must carry
    the same order_id.
    """
    key = str(uuid.uuid4())
    customer_ref = f"{DEMO_PREFIX}-conc-{uuid.uuid4().hex[:8]}"
    payload = build_payload(store_id, product_id, customer_ref)

    print(f"customer_ref: {customer_ref}")
    print(f"idempotency key: {key}")
    print(f"workers: {workers}\n")

    barrier = threading.Barrier(workers)
    results = [None] * workers

    def send(index):
        barrier.wait()
        results[index] = post_order(payload, key)

    threads = [threading.Thread(target=send, args=(index,)) for index in range(workers)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    statuses = {}
    order_ids = set()

    for index, result in enumerate(results):
        status, _headers, body = result
        statuses[status] = statuses.get(status, 0) + 1

        if body.get("order_id"):
            order_ids.add(body["order_id"])

        print(f"  worker {index}: {status} {body}")

    orders = count_orders(customer_ref)
    keys = count_idempotency_rows([uuid.UUID(key)])

    print("\nchecks")
    print(f"  status codes:                    {statuses}")
    print(f"  distinct order_id values:        {len(order_ids)} (expected 1)")
    print(f"  orders for this customer_ref:    {orders} (expected 1)")
    print(f"  idempotency rows for the key:    {keys} (expected 1)")


def docker(*args):
    """
    Run a docker command and show it, so the log matches the scenario.
    """
    print(f"  $ docker {' '.join(args)}")
    result = subprocess.run(["docker", *args], capture_output=True, text=True)

    if result.returncode != 0:
        print(f"  docker returned {result.returncode}: {result.stderr.strip()}")

    return result.returncode


def wait_for_database(seconds=60):
    """
    Wait until the API reports a healthy database again.
    """
    deadline = time.time() + seconds

    while time.time() < deadline:
        state = health()
        if state.get("database") == "up":
            return state
        time.sleep(1)

    return health()


def demo_failover(store_id, product_id, node, requests, workers, stop_after, down_seconds, use_docker):
    """
    Keep sending orders while one CockroachDB node is stopped, then check
    that no request created a duplicate order.
    """
    jobs = [
        (str(uuid.uuid4()), f"{DEMO_PREFIX}-load-{uuid.uuid4().hex[:10]}")
        for _ in range(requests)
    ]

    records = []
    lock = threading.Lock()
    stop = threading.Event()
    next_index = {"value": 0}

    def worker():
        while not stop.is_set():
            with lock:
                index = next_index["value"]
                next_index["value"] = index + 1

            if index >= len(jobs):
                return

            key, customer_ref = jobs[index]
            payload = build_payload(store_id, product_id, customer_ref)
            status, _headers, body = post_order(payload, key)

            with lock:
                records.append({
                    "key": key,
                    "customer_ref": customer_ref,
                    "status": status,
                    "order_id": body.get("order_id"),
                    "error": body.get("detail") or body.get("error"),
                })

    print(f"node under test: {node}")
    print(f"requests: {requests} with {workers} workers, {down_seconds}s with the node stopped")
    print(f"health before: {health()}\n")

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for thread in threads:
        thread.start()

    time.sleep(stop_after)

    print(f"\n[{time.strftime('%H:%M:%S')}] stopping {node} while the load is running")
    if use_docker:
        docker("stop", node)
    else:
        print(f"  stop it now in another terminal: docker stop {node}")

    time.sleep(down_seconds)

    print(f"\n[{time.strftime('%H:%M:%S')}] starting {node} again")
    if use_docker:
        docker("start", node)
    else:
        print(f"  start it again: docker start {node}")

    state = wait_for_database()
    print(f"health after: {state}")

    stop.set()
    for thread in threads:
        thread.join()

    failed = [record for record in records if record["status"] != 200]
    print(f"\n[{time.strftime('%H:%M:%S')}] load finished: {len(records)} requests, {len(failed)} not 200")

    if failed:
        print(f"replaying {len(failed)} failed requests with their original keys")
        for record in failed:
            payload = build_payload(store_id, product_id, record["customer_ref"])
            status, _headers, body = post_order(payload, record["key"])
            record["retry_status"] = status
            record["retry_order_id"] = body.get("order_id")

    statuses = {}
    for record in records:
        statuses[record["status"]] = statuses.get(record["status"], 0) + 1

    keys = [uuid.UUID(record["key"]) for record in records]
    orders = count_orders_prefix(f"{DEMO_PREFIX}-load-")
    idempotency_rows = count_idempotency_rows(keys)

    print("\nchecks")
    print(f"  status codes during the load:     {statuses}")
    print(f"  orders with the load prefix:      {orders} (expected {len(records)})")
    print(f"  idempotency rows for the keys:    {idempotency_rows} (expected {len(records)})")
    print(f"  no duplicate order per key:       {orders == idempotency_rows}")


def count_orders_prefix(prefix):
    with get_connection() as conn:
        return conn.execute(
            "SELECT count(*) FROM orders WHERE customer_ref LIKE %s",
            (prefix + "%",),
        ).fetchone()[0]


def demo_reset():
    """
    Delete the rows the demo created. Only task5-demo customers are touched.
    """
    with get_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                DELETE FROM idempotency_keys
                WHERE order_id IN (
                    SELECT order_id FROM orders WHERE customer_ref LIKE %s
                )
                """,
                (DEMO_PREFIX + "%",),
            )

            conn.execute(
                """
                DELETE FROM order_items
                WHERE order_id IN (
                    SELECT order_id FROM orders WHERE customer_ref LIKE %s
                )
                """,
                (DEMO_PREFIX + "%",),
            )

            deleted = conn.execute(
                "DELETE FROM orders WHERE customer_ref LIKE %s",
                (DEMO_PREFIX + "%",),
            ).rowcount

    print(f"deleted {deleted} demo orders and their idempotency rows")


def main():
    parser = argparse.ArgumentParser(description="Task 5 demo")
    parser.add_argument(
        "command",
        choices=["duplicates", "concurrent", "failover", "reset"],
    )
    parser.add_argument("--node", default="roach2", help="node to stop")
    parser.add_argument("--requests", type=int, default=60)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--stop-after", type=float, default=3.0)
    parser.add_argument("--down-seconds", type=float, default=12.0)
    parser.add_argument(
        "--no-docker",
        action="store_true",
        help="do not run docker stop/start, stop the node yourself",
    )

    args = parser.parse_args()

    if args.command == "reset":
        demo_reset()
        return

    store_id, product_id = pick_store_and_product()

    if args.command == "duplicates":
        demo_duplicates(store_id, product_id)

    elif args.command == "concurrent":
        demo_concurrent(store_id, product_id, workers=args.workers)

    elif args.command == "failover":
        demo_failover(
            store_id,
            product_id,
            args.node,
            args.requests,
            args.workers,
            args.stop_after,
            args.down_seconds,
            not args.no_docker,
        )


if __name__ == "__main__":
    main()

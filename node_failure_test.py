
import time
import uuid
import psycopg
import threading
from concurrent.futures import ThreadPoolExecutor

DATABASE_URL = (
    "postgresql://root@localhost:26260/"
    "store_inventory?sslmode=disable"
)

WORKERS = 20
INSERTS_PER_WORKER = 500

stop_event = threading.Event()

successful = 0
failed = 0
lock = threading.Lock()


def insert_records(worker_id):

    global successful, failed

    for _ in range(INSERTS_PER_WORKER):

        if stop_event.is_set():
            break

        try:
            with psycopg.connect(
                DATABASE_URL,
                autocommit=True,
                connect_timeout=5
            ) as conn:

                conn.execute(
                    """
                    INSERT INTO load_test_inserts
                    (id, worker_id)
                    VALUES (%s, %s)
                    """,
                    (str(uuid.uuid4()), worker_id)
                )

            with lock:
                successful += 1

        except Exception as error:

            with lock:
                failed += 1

            print(f"Worker {worker_id} error: {error}")

        time.sleep(0.02)


def main():

    global successful, failed

    print("Starting node failure experiment...")
    print(f"Workers: {WORKERS}")
    print(f"INSERTs per worker: {INSERTS_PER_WORKER}")
    print(f"Maximum attempts: {WORKERS * INSERTS_PER_WORKER}")
    print("\nSTOP roach3 from another terminal while this runs!")
    print("The experiment runs until all workers finish.")

    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=WORKERS) as executor:
        futures = [
            executor.submit(insert_records, i)
            for i in range(WORKERS)
        ]

        for future in futures:
            future.result()

    elapsed = time.perf_counter() - start

    print("\n========== NODE FAILURE RESULTS ==========")
    print(f"Total attempted: {successful + failed}")
    print(f"Successful INSERTs: {successful}")
    print(f"Failed INSERTs: {failed}")
    print(f"Execution time: {elapsed:.2f} seconds")
    print(f"Throughput: {(successful + failed) / elapsed:.2f} attempts/sec")
    print("==========================================")


if __name__ == "__main__":
    main()

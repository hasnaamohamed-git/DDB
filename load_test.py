import time
import uuid
import psycopg
from concurrent.futures import ThreadPoolExecutor

# Database connection through HAProxy
DATABASE_URL = (
    "postgresql://root@localhost:26260/"
    "store_inventory?sslmode=disable"
)

# Number of INSERT operations performed by each worker
INSERTS_PER_WORKER = 10


def create_test_table():
    """Create a separate table for load testing."""

    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS load_test_inserts (
                id UUID PRIMARY KEY,
                worker_id INT NOT NULL,
                inserted_at TIMESTAMPTZ DEFAULT now()
            );
        """)

    print("Test table is ready.")


def insert_records(worker_id):
    """Insert records using one independent database connection."""

    successful = 0
    failed = 0
    latencies = []

    try:
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:

            for _ in range(INSERTS_PER_WORKER):
                record_id = str(uuid.uuid4())

                start = time.perf_counter()

                try:
                    conn.execute(
                        """
                        INSERT INTO load_test_inserts
                        (id, worker_id)
                        VALUES (%s, %s)
                        """,
                        (record_id, worker_id)
                    )

                    elapsed = time.perf_counter() - start
                    latencies.append(elapsed)
                    successful += 1

                except Exception as error:
                    failed += 1
                    print(f"Insert error: {error}")

    except Exception as error:
        failed += INSERTS_PER_WORKER
        print(f"Worker {worker_id} connection error: {error}")

    return successful, failed, latencies


def run_load_test(number_of_workers):
    """Run concurrent INSERT operations and measure performance."""

    print(f"\nStarting test with {number_of_workers} concurrent workers")

    start_time = time.perf_counter()

    with ThreadPoolExecutor(max_workers=number_of_workers) as executor:
        results = list(
            executor.map(
                insert_records,
                range(number_of_workers)
            )
        )

    total_time = time.perf_counter() - start_time

    total_successful = sum(result[0] for result in results)
    total_failed = sum(result[1] for result in results)

    all_latencies = [
        latency
        for result in results
        for latency in result[2]
    ]

    total_attempted = total_successful + total_failed
    throughput = total_attempted / total_time

    average_latency = (
        sum(all_latencies) / len(all_latencies)
        if all_latencies else 0
    )

    print("--------------------------------")
    print(f"Concurrent workers: {number_of_workers}")
    print(f"Total INSERT attempts: {total_attempted}")
    print(f"Successful INSERTs: {total_successful}")
    print(f"Failed INSERTs: {total_failed}")
    print(f"Total execution time: {total_time:.3f} seconds")
    print(f"Average INSERT latency: {average_latency * 1000:.2f} ms")
    print(f"Throughput: {throughput:.2f} attempts/second")
    print("--------------------------------")


if __name__ == "__main__":

    create_test_table()

    for workers in [10, 25, 50, 100]:
        run_load_test(workers)
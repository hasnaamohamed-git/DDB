import os
import threading
import time

import psycopg
from dotenv import load_dotenv

# Load environment variables from .env
load_dotenv()

# How many times get_connection tries before it gives up.
CONNECT_ATTEMPTS = int(os.getenv("DB_CONNECT_ATTEMPTS", "6"))

# Seconds to wait before the next connection attempt.
CONNECT_BACKOFF_SECONDS = float(os.getenv("DB_CONNECT_BACKOFF_SECONDS", "0.2"))

# Seconds to wait for a node to accept a TCP connection.
CONNECT_TIMEOUT_SECONDS = int(os.getenv("DB_CONNECT_TIMEOUT", "5"))

# The node the application currently prefers. Requests are handled by
# many threads, so it is guarded by a lock.
_current_index = 0
_lock = threading.Lock()


def get_database_urls():
    """
    Return the CockroachDB nodes the application may connect to.

    DATABASE_URL is the first choice (normally the HAProxy address).
    DATABASE_URLS is a comma separated list of direct node addresses
    used as fallbacks, so the application can still reach the cluster
    when one node is down.
    """
    primary = os.getenv("DATABASE_URL", "").strip()

    extras = [
        url.strip()
        for url in os.getenv("DATABASE_URLS", "").split(",")
        if url.strip()
    ]

    urls = ([primary] if primary else []) + [url for url in extras if url != primary]

    if not urls:
        raise RuntimeError("DATABASE_URL is not configured")

    return urls


def node_label(url):
    """
    Return 'host:port' for a connection URL, without any credentials.
    Used by the health endpoint and the logs.
    """
    try:
        info = psycopg.conninfo.conninfo_to_dict(url)
    except psycopg.Error:
        return "unknown"

    host = info.get("host") or "unknown"
    port = info.get("port")

    return f"{host}:{port}" if port else str(host)


def active_node():
    """
    Return the address of the node the application connects to next.
    """
    urls = get_database_urls()

    with _lock:
        index = _current_index % len(urls)

    return node_label(urls[index])


def rotate_node():
    """
    Move the application to the next node in the list.

    Called when a connection is lost, so the following attempt does not
    wait for the node that just failed.
    """
    global _current_index

    with _lock:
        _current_index = _current_index + 1


def get_connection():
    """
    Create and return a connection to CockroachDB.

    The current node is tried first. If it refuses the connection, the
    application moves on to the next node and tries again, so a request
    that arrives while a node is down is still served by the cluster.
    """
    urls = get_database_urls()
    last_error = None

    for attempt in range(CONNECT_ATTEMPTS):
        with _lock:
            index = _current_index % len(urls)

        url = urls[index]

        try:
            connection = psycopg.connect(
                url,
                connect_timeout=CONNECT_TIMEOUT_SECONDS
            )

            return connection

        except psycopg.OperationalError as error:
            last_error = error
            rotate_node()

            if attempt == CONNECT_ATTEMPTS - 1:
                break

            time.sleep(CONNECT_BACKOFF_SECONDS * (2 ** attempt))

    raise ConnectionError(
        f"Could not connect to CockroachDB: {last_error}"
    ) from last_error

# Task 1: CockroachDB Cluster & Replication

## Setup
- CockroachDB v23.1.30, 3 nodes (roach1, roach2, roach3), insecure mode
- SQL ports: 26257, 26258, 26259 | DB Console: 8080, 8081, 8082

## Run
```bash
docker compose up -d
docker exec roach1 ./cockroach init --insecure --host=roach1:26257
docker exec roach1 ./cockroach node status --insecure --host=roach1:26257
```

## Results
- Replication factor: 3 (num_replicas = 3), replicas {1,2,3} on all nodes
- One node down: writes succeed (quorum 2 of 3), node catches up on restart
- Two nodes down: writes hang (no quorum). The pending write committed after quorum returned.

Screenshots are in `screenshots/`.

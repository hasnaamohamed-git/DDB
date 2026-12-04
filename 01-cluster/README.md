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

## Screenshots
![node status](screenshots/01-node-status.png)
![DB console](screenshots/02-db-console.png)
![ranges and zone](screenshots/03-show-ranges-zone.png)
![node down](screenshots/04-roach3-down.png)
![node down status](screenshots/05-roach3-down-status.png)
![test 1](screenshots/06-test1.png)
![test 2](screenshots/07-test2.png)
![quorum loss](screenshots/08-quorum-loss.png)

## Connection String (for the team)
Direct to node 1: `postgresql://root@localhost:26257/defaultdb?sslmode=disable`
Other nodes: ports 26258 (roach2), 26259 (roach3)
Note: after Task 3, apps should connect through HAProxy instead.

## Connection String (for the team)
Direct to node 1: `postgresql://root@localhost:26257/defaultdb?sslmode=disable`
Other nodes: ports 26258 (roach2), 26259 (roach3)
Note: after Task 3, apps should connect through HAProxy instead.

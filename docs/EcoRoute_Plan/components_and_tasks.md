1. Frontend:
    - Queries Router (api) and gets responses in format of map routes.
    - Client facing so should look good.
    - Can it store the n routes locally in session so that we can leave redis to caching?

2. Router:
    - Gets requrests and returns responses.
    - Gets requests -> forwards request to C++ engine.
        a. along with node and edge data.
        b. without node and edge data.
    - Gets back n routes -> sends response to frontend.

3. Databases:
    1. DB_a:
        - Stores geographic data and updates it based on road closure, accident or other data.
        - Provides C++ access to values in 2.b and Router in 2.a.
    2. DB_b:
        - Stores cf obtained from ML and gives C++ engine access.
        - Has to be fast for access and updates.
    3. Redis:
        - Caches user req and sends them w/o delay.
    
4. C++ engine:
    - Gets (source, destination) and maybe nodes + edges from router.
    - Calculates n Route by using cf and nodes edges data.
    - SEnds data back to router in gRPC + Protobuf.

5. ML daemon:
    - Keeps on working on areas of the map. \(Using celery most probably\)
    - Recalculates cf and updates in DB_b \(Maybe delegatied to another worker \(Yes, like RabbitMQ or Kafka\)\)

6. Telemetry:
    - Prometheus on both ends of each of these containers:
        - Requests and responses have timestamps
        - Routes measures C++ engine request-response time.
        - ML daemon have time measured between updates and normalised based on number of nodes, edges.
        - DB queries are timestamped
        - Frontend measures the time from request obtainment to response sending.

7. Infra and services that I wanna use.
    1. Kubernetes: Container mgmt and pod handling
    2. Terraform
    3. Celery: For the ML daemon
    4. RabbitMQ: For the updating daemon
    5. gRPC Protobuf: Communication between python api backend and c++ engine.
    6. DB scaling mgmt to serve regions.
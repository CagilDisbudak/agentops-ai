# Runbook: Database connection failures

Services: payment-service, order-service, user-service, inventory-service
Tags: database, postgresql, connectivity

## Symptoms
- Error logs such as `Database connection failed: ConnectionRefusedError` or `could not connect to server`.
- Readiness probe returns HTTP 503 with `database=error`.
- HTTP 5xx/503 responses from the affected service; callers (for example order-service) log
  `Call to payment-service returned HTTP 503`.

## Likely causes
1. The service holds a broken connection pool or wrong connection settings (most common after a bad config reload).
2. The database server is down, restarting or out of connections.
3. Network policy or DNS change between the service and the database.

## Diagnosis
1. Check whether other services that use the same database are healthy. If they are, the database itself is up
   and the problem is local to the failing service.
2. Compare the first error timestamp with recent deployments or configuration changes.
3. Look for `too many connections` (pool exhaustion) versus `connection refused` (wrong endpoint or server down).

## Remediation
- If only one service is affected and the database is healthy: restart the service to rebuild its connection pool
  (`restart_demo_service` with the affected service). Expected impact: a few seconds of unavailability for that
  service; in-flight requests fail and clients retry.
- If all services are affected: escalate to the database owner; do not restart application services repeatedly.

## Verification
- Readiness returns 200, database connection errors stop, 5xx rate returns below 1 % within two collection cycles.

## Prevention
- Validate connection settings before reload; add connection pool health checks; alert on readiness failures.

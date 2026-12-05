# Runbook: Service unavailable / crashed process

Services: user-service, order-service, payment-service, inventory-service
Tags: availability, crash, process

## Symptoms
- Readiness probe unreachable (`connection refused`) for consecutive checks; the service is reported `down`.
- A final log line such as `Fatal error: worker process is terminating unexpectedly` (CRITICAL).
- Callers log connection errors to the service.

## Likely causes
1. The process exited (fatal error, out-of-memory kill, panic).
2. The container was stopped or failed its liveness check repeatedly.

## Remediation
- Start the service again: `restart_demo_service` with the crashed service. Expected impact: the service becomes
  available after start-up (about 5-10 seconds); no data loss for stateless services.
- If it crashes again immediately, stop restarting and investigate the fatal error.

## Verification
- Readiness returns 200 and the service status returns to `healthy` within two collection cycles.

# Runbook: Excessive response latency

Services: user-service, order-service, payment-service, inventory-service
Tags: performance, latency

## Symptoms
- p95 latency above 1500 ms for consecutive checks while error rate may still be low.

## Likely causes
1. Slow dependency (database, downstream service) — check callers' timeouts.
2. CPU saturation or garbage collection pauses.
3. Injected or configured artificial delay (testing, chaos experiments).

## Remediation
- If a dependency is slow, remediate the dependency.
- If the service itself is slow without resource pressure, restart it (`restart_demo_service`) to clear degraded
  in-process state, and open an issue.

## Verification
- p95 latency back under the threshold for five minutes.

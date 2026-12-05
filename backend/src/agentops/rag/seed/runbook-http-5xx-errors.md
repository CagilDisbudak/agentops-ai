# Runbook: Elevated HTTP 5xx error rate

Services: order-service, payment-service, user-service, inventory-service, api-gateway
Tags: http, errors, availability

## Symptoms
- 5xx error ratio above 5 % for consecutive checks.
- Logs with `Unhandled exception while processing request` (application defect) or upstream failures
  (`Call to <service> failed` / `returned HTTP 5xx`).

## Likely causes
1. A dependency is failing and the error propagates to callers (check the dependency graph first).
2. An application defect triggered by specific input or a bad release.
3. Resource exhaustion (CPU, memory) causing timeouts.

## Diagnosis
1. Identify the deepest failing service in the dependency chain: if order-service fails because payment-service
   returns 503, investigate payment-service.
2. Group exceptions by type; a single repeated exception type points to a defect.
3. Correlate with CPU, memory and latency of the same service.

## Remediation
- Fix the root dependency first; callers usually recover by themselves.
- For a stuck process or corrupted in-memory state: `restart_demo_service` for the failing service.
- For a defect introduced by a release: roll back and open a tracking issue (`create_github_issue`).

## Verification
- 5xx ratio below 1 % and no new unhandled exceptions for five minutes.

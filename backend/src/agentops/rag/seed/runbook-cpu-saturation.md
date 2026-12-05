# Runbook: CPU saturation

Services: user-service, order-service, payment-service, inventory-service
Tags: performance, cpu

## Symptoms
- Process CPU above 85 % of a core for consecutive checks; latency often rises at the same time.

## Likely causes
1. A runaway background task or busy loop inside the process.
2. Traffic spike beyond capacity.
3. Inefficient code path triggered by specific requests.

## Diagnosis
- Compare request rate with CPU: CPU rising while traffic is flat indicates a runaway task in the process.

## Remediation
- Runaway task: `restart_demo_service` to stop it, then open an issue with the evidence.
- Traffic spike: scale out the deployment (`scale_deployment`, Kubernetes only).

## Verification
- CPU back under 50 % and p95 latency back to baseline.

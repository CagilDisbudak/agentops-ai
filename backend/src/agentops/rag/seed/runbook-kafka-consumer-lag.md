# Runbook: Kafka consumer lag

Services: inventory-service, log-service
Tags: kafka, messaging, lag

## Symptoms
- Consumer group lag above 100 messages and growing; the consumer service may still be healthy and serving HTTP.
- Downstream effects: stock reservations not applied (inventory-service), logs not searchable (log-service).

## Likely causes
1. The consumer stopped fetching (stalled or paused consumer loop) while the process is alive.
2. Processing is slower than the produce rate.
3. The consumer is repeatedly rebalancing.

## Diagnosis
- Lag growing linearly with traffic while CPU is low indicates a stalled consumer rather than slow processing.

## Remediation
- Stalled consumer: `restart_demo_service` for the consuming service; it resumes from the last committed offset,
  so no messages are lost (consumers are idempotent).

## Verification
- Lag decreases steadily and reaches near zero.

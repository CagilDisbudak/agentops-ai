# Kafka Event Contracts

The Pydantic models in `backend/src/agentops/contracts/events.py` are the source of truth; this document mirrors them.

## Envelope

Every message value is a JSON envelope. The Kafka message key is `envelope.key` (used for partition ordering).

```json
{
  "event_id": "5a0d3c7e-0c9a-4b38-9a8e-1f7b5b8f7d11",
  "event_type": "incident.created",
  "event_version": 1,
  "occurred_at": "2026-12-04T10:15:00.123Z",
  "producer": "incident-service",
  "correlation_id": "c-2f0c...",
  "key": "9b6f...incident-id",
  "data": { }
}
```

| Field | Rule |
|---|---|
| `event_id` | UUID, globally unique, used for consumer idempotency |
| `event_type` | `<aggregate>.<verb>` in past tense |
| `event_version` | integer; breaking changes bump the version and consumers accept `N` and `N-1` |
| `correlation_id` | propagated from the originating HTTP request when present |

Headers: `event_type`, `correlation_id`, `content-type: application/json`.

## Topics

| Topic | Key | Producer | Consumers | Events |
|---|---|---|---|---|
| `logs.raw` | service | demo services, HTTP ingest | log-service | `log.recorded` |
| `logs.ingested` | service | log-service | incident-service, gateway | `log.ingested` |
| `metrics.snapshots` | service | metrics-service | incident-service, gateway | `metrics.snapshot` |
| `services.health` | service | metrics-service | incident-service, gateway | `service.health_changed` |
| `incidents.events` | incident_id | incident-service | agent, notification, rag, gateway | `incident.created`, `incident.updated`, `incident.status_changed`, `incident.resolved` |
| `approvals.events` | incident_id | incident-service | agent (resume on `approval.decided`), notification, gateway | `approval.requested`, `approval.decided` (approved, rejected, expired, cancelled on resolution), `approval.executed` |
| `agent.events` | incident_id | agent-service | incident-service, gateway | `agent.run_started`, `agent.step_completed`, `agent.analysis_completed`, `agent.run_finished` |
| `remediation.events` | incident_id | agent-service | gateway (WebSocket channel `agent`) | `remediation.executed`, `remediation.verified` |
| `notifications.events` | user_id or `broadcast` | notification-service | gateway | `notification.created` |
| `audit.events` | actor_id | all services | auth-service | `audit.recorded` |
| `demo.orders` | order_id | order-service | inventory-service | `order.created` |
| `<topic>.dlq` | original key | consumer runner | operators | original envelope + `error`, `failed_at`, `attempts`, `consumer_group` |

## Payloads (v1)

### `log.recorded` / `log.ingested`

```json
{
  "timestamp": "2026-12-04T10:14:58.001Z",
  "service": "payment-service",
  "level": "ERROR",
  "message": "Database connection failed: connection refused",
  "logger": "payment.repository",
  "request_id": "r-91c...",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "exception_type": "OperationalError",
  "stacktrace": "Traceback ...",
  "host": "payment-service-7d9f",
  "attributes": {"http.status_code": 500, "db.system": "postgresql"}
}
```

`log.ingested` adds `"id": 18233` (storage ID).

### `metrics.snapshot`

```json
{
  "service": "payment-service",
  "timestamp": "2026-12-04T10:15:00Z",
  "up": true,
  "cpu_percent": 12.5,
  "memory_mb": 84.2,
  "latency_p95_ms": 1830.0,
  "request_rate": 4.2,
  "error_rate": 0.38,
  "consumer_lag": null
}
```

### `service.health_changed`

```json
{"service": "payment-service", "previous_status": "healthy", "status": "down", "reason": "readiness probe failed: connection refused", "changed_at": "..."}
```

### `incident.created` / `incident.updated` / `incident.status_changed` / `incident.resolved`

`previous_status` is set on status changes and `previous_severity` on severity changes (escalation by detection or a manual change); the notification service derives `incident.escalated` from it.

```json
{
  "incident_id": "…",
  "number": 42,
  "title": "Database connection failures in payment-service",
  "severity": "high",
  "status": "OPEN",
  "previous_status": null,
  "affected_services": ["payment-service"],
  "rule_id": "db_connection_failure",
  "fingerprint": "db_connection_failure:payment-service",
  "created_at": "…",
  "resolved_at": null
}
```

### `approval.requested` / `approval.decided` / `approval.executed`

```json
{
  "approval_id": "…",
  "incident_id": "…",
  "agent_run_id": "…",
  "action": "restart_demo_service",
  "parameters": {"service": "payment-service"},
  "risk_level": "medium",
  "status": "approved",
  "decided_by": "alice@example.com",
  "comment": "Go ahead"
}
```

`approval.requested` adds `reasoning` and `expected_impact`; `approval.executed` (published when the MCP server completes a claimed approval) adds `executed_by`, `success` and a summarized `result`. `status` follows the approval lifecycle (`pending` → `approved` | `rejected` | `expired`; `approved` → `executing` → `executed` | `failed`).

### `agent.*`

```json
{"run_id": "…", "incident_id": "…", "node": "hypothesize", "status": "completed", "summary": "…", "tokens": {"prompt": 812, "completion": 240}}
```

### `remediation.executed` / `remediation.verified`

```json
{"incident_id": "…", "approval_id": "…", "action": "restart_demo_service", "parameters": {"service": "payment-service"}, "success": true, "details": {"runtime": "docker"}, "verified": true}
```

### `audit.recorded`

```json
{"actor_type": "user", "actor_id": "…", "actor_name": "alice@example.com", "action": "approval.approve", "resource_type": "approval", "resource_id": "…", "outcome": "success", "details": {}, "ip_address": "10.0.0.5", "source_service": "incident-service"}
```

## Consumer guarantees

1. **At-least-once delivery**: offsets are committed only after the handler succeeds or the message is dead-lettered.
2. **Idempotency**: `processed:{group}:{event_id}` is set with `SET NX EX` *after* successful handling; a message whose key exists is skipped.
3. **Retries**: transient errors are retried with exponential backoff (`base * 2^attempt`, capped, with jitter) up to `KAFKA_MAX_RETRIES`.
4. **Dead-letter**: after the final attempt — or immediately for non-retryable errors such as schema validation failures — the envelope is published to `<topic>.dlq` with error metadata and the offset is committed.

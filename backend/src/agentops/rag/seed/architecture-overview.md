# AgentOps demo environment architecture

Tags: architecture

## Services and dependencies
- order-service depends on user-service (customer validation), inventory-service (availability check),
  payment-service (charge) and publishes `order.created` events to Kafka.
- inventory-service consumes `order.created` from Kafka (consumer group `demo-inventory`) to reserve stock.
- payment-service, user-service and inventory-service each use PostgreSQL.

## Failure propagation
- A failure in payment-service makes order creation fail with HTTP 502 in order-service.
- A stalled inventory consumer does not break order creation but stock reservations lag behind.

## Allowed remediation actions
- `restart_demo_service`: restart one demo service (allowlisted: user-service, order-service, payment-service,
  inventory-service). Requires human approval.
- `scale_deployment`: Kubernetes only. Requires human approval.
- `create_github_issue`: open a tracking issue. Requires human approval.

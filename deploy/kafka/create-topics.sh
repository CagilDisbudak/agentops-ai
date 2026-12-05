#!/usr/bin/env bash
# Creates AgentOps topics and their dead-letter topics. Idempotent.
set -euo pipefail

BOOTSTRAP="${KAFKA_BOOTSTRAP_SERVERS:-kafka:9092}"
PARTITIONS="${KAFKA_TOPIC_PARTITIONS:-3}"
TOPICS=(
  logs.raw logs.ingested metrics.snapshots services.health
  incidents.events approvals.events agent.events remediation.events
  notifications.events audit.events demo.orders
)

for topic in "${TOPICS[@]}"; do
  for name in "$topic" "$topic.dlq"; do
    /opt/kafka/bin/kafka-topics.sh --bootstrap-server "$BOOTSTRAP" --create --if-not-exists \
      --topic "$name" --partitions "$PARTITIONS" --replication-factor 1 \
      --config retention.ms="${KAFKA_RETENTION_MS:-604800000}"
  done
done
echo "Kafka topics ready:"
/opt/kafka/bin/kafka-topics.sh --bootstrap-server "$BOOTSTRAP" --list

# AgentOps on Kubernetes

Kustomize manifests for running the whole platform on Kubernetes: datastores with persistent volumes, the ten
platform services, the demo environment, Prometheus and Grafana, an Ingress and network policies.

```
deploy/kustomization.yaml     the base (shares Grafana, Kafka and bootstrap files with Docker Compose)
deploy/kubernetes/*.yaml      base manifests
k8s/local/                    overlay for kind / Docker Desktop / minikube (development defaults)
k8s/production/               overlay template: registry, secrets file, hostname + TLS, production mode
```

Verified on kind v0.33 (Kubernetes 1.37, kindnet with network policies): every pod passes the `restricted` Pod
Security profile, and the full loop (fault, detection, AI investigation, approval, rollout restart through the
Kubernetes API, verified recovery, report) completes.

## Run it locally with kind

Requirements: Docker, [kind](https://kind.sigs.k8s.io/) and kubectl, plus about 4 GB of memory for the cluster.

```bash
kind create cluster --name agentops

# Build the images (same Dockerfiles as Docker Compose) and load them into the cluster.
docker compose build
docker images --format '{{.Repository}}:{{.Tag}}' | grep '^agentops/.*:local$' | xargs kind load docker-image --name agentops

make k8s-keys                            # token signing key pair in k8s/local/keys/ (git-ignored, kept if present)
kubectl apply -k k8s/local
kubectl -n agentops get pods -w          # about 3 minutes until everything is Running / Completed
```

Open the dashboard and Grafana with port-forwarding (or install ingress-nginx and use `http://agentops.localhost`):

```bash
kubectl -n agentops port-forward svc/dashboard 3000:8080 &
kubectl -n agentops port-forward svc/api-gateway 8000:8000 &   # the dashboard calls /api on the same origin
kubectl -n agentops port-forward svc/grafana 3001:3000 &
```

With port-forwarding the dashboard's nginx proxies `/api` and `/ws` to the gateway, as in Docker Compose; with the
Ingress they go to the gateway directly. Sign in with the demo accounts from the main README.

The `make k8s-up` and `make k8s-down` targets wrap these steps.

## What runs where

| Component | Kind | Notes |
|---|---|---|
| postgres, redis, kafka (KRaft), qdrant | StatefulSet + PVC | single node; use managed services or operators in production |
| migrate, kafka-topics | Job | idempotent; services wait for the migrations with an init container |
| auth, api-gateway, log, metrics, incident, agent, rag, mcp, notification | Deployment + Service | probes on `/health/live` and `/health/ready`, scraped by Prometheus |
| user, order, payment, inventory, traffic-generator | Deployment | the demo environment the agent may remediate |
| dashboard | Deployment + Service | unprivileged nginx, read-only root filesystem |
| prometheus, grafana | Deployment + PVC | Prometheus discovers annotated pods in the namespace |

## Security model

- **Pod Security:** the namespace enforces the `restricted` profile. Every container runs as a non-root user,
  drops all capabilities, cannot escalate privileges and uses the RuntimeDefault seccomp profile; the platform
  services also have read-only root filesystems.
- **No API access by default:** pods use a service account without a token. Only two have one:
  - `mcp-server` may `get/list` pods and read their logs in this namespace, and `get/patch` only the four demo
    deployments (and their scale subresource), by name. Even a compromised MCP server cannot touch the platform.
  - `prometheus` may discover pods, services and endpoints in this namespace.
- **Network policies:** default deny. Datastores accept AgentOps workloads only; only the agent, the gateway (for
  external MCP clients), the metrics service (health checks) and Prometheus reach the MCP server; the gateway and
  dashboard accept the ingress controller.
- **Client IPs:** the gateway honours `X-Forwarded-For` only from `TRUSTED_PROXY_NETWORKS` (the pod CIDR; kind uses
  10.244.0.0/16). Set it to your cluster's pod CIDR.
- **Tokens:** RS256. The `jwt-private` Secret is mounted into the auth service only; every other pod mounts the
  `jwt-public` ConfigMap and can verify but not mint tokens. The keys are created per overlay by `make k8s-keys`.
- **Database:** the demo services log in as `agentops_demo`, limited to the `demo` schema (created by the migrations).
- **Secrets:** the `local` overlay contains the public development values from `docker-compose.yml`. The production
  overlay reads `k8s/production/secrets.env`, which is git-ignored; production mode refuses development defaults.

## Production

1. Push the images to your registry and set `newName` / `newTag` in `k8s/production/kustomization.yaml`:
   ```bash
   REGISTRY=registry.example.com/agentops TAG=0.1.0
   for image in $(docker images --format '{{.Repository}}' | grep '^agentops/'); do
     docker tag "$image:local" "$REGISTRY/${image#agentops/}:$TAG" && docker push "$REGISTRY/${image#agentops/}:$TAG"
   done
   ```
2. `cp k8s/production/secrets.env.example k8s/production/secrets.env` and fill in strong values
   (`openssl rand -hex 32`). `SETTINGS_ENCRYPTION_KEY` is needed to store LLM API keys from the dashboard.
   Create the signing keys with `make k8s-keys OVERLAY=production` (or put your own PEM files in
   `k8s/production/keys/jwt.pem` and `jwt-public.pem`).
3. Set the hostname, TLS secret (`agentops-tls`, e.g. from cert-manager) and pod CIDR in the overlay's patches.
4. `kubectl apply -k k8s/production`. The services start in production mode, which refuses default secrets and
   wildcard CORS.

Consider managed PostgreSQL, Redis and Kafka (or operators) instead of the bundled single-node StatefulSets, and
set `storageClassName` on the volume claims if your cluster has no default storage class.

## Operations

- **Upgrades:** Job templates are immutable. Delete the finished jobs, then apply:
  `kubectl -n agentops delete job migrate kafka-topics && kubectl apply -k k8s/production`.
- **Demo faults:** a demo service with a fault stays Ready (its readiness probe is the liveness endpoint), so
  AgentOps, not Kubernetes, has to detect and remediate it. A crash fault is restarted by the kubelet.
- **Remediation:** the agent's restarts become `kubectl rollout restart`-style patches
  (`kubectl.kubernetes.io/restartedAt`) and scaling uses the scale subresource; both are audited.
- **Scaling the platform:** the gateway can run several replicas (rate limits in Redis, WebSocket fan-out from
  Kafka without a consumer group). The agent coordinates runs through Redis locks and checkpoints in PostgreSQL.

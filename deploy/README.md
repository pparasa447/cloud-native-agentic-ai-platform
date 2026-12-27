# Private deployment to an existing EKS cluster

The renderer produces two Deployments and a ClusterIP service. No public ingress or IAM keys are created. The API starts first so it can initialize the database before the worker. The service and worker share one image pinned by digest.

## Prerequisites

- Use a dedicated namespace in an existing EKS cluster with Linux amd64 nodes and pull access to an existing private Amazon ECR repository named triage-service. The script targets commercial AWS regions.
- Supply reachable PostgreSQL and Redis services and a namespaced Secret named triage-config through your approved secret manager. Keys are DATABASE_URL (postgresql+psycopg connection string), REDIS_URL (prefer rediss with TLS) and API_KEY (random, at least 24 characters). The worker receives only the database and Redis configuration. Do not commit credentials.
- Use AWS CLI v2 with short-lived credentials, Docker, kubectl, Git and Python. The operator needs ECR login, push and metadata permissions, cluster description and namespace authorization to inspect the secret and manage deployments and services. Review the namespace for existing triage-api and triage-worker objects before applying.

## Preview and run

```bash
bash deploy/eks.sh
python deploy/render.py "example.org/triage@sha256:$(printf 'a%.0s' {1..64})" > /tmp/triage-preview.json
```

Review the preview with a placeholder image. The following operation pushes a container, applies resources and can incur charges. Set all variables to your authorized target first.

```bash
export AWS_ACCOUNT_ID=123456789012 AWS_REGION=us-east-1
export EKS_CLUSTER=replace-me K8S_NAMESPACE=replace-me
bash deploy/eks.sh --run
```

The script checks the account, selects a temporary kubeconfig, publishes an image and waits for deployment rollout. A successful rollout only establishes process availability. Verify the expected cluster context independently before using kubectl afterward. Port-forward service/triage-api at 8000:8000 in the selected namespace and run smoke.py with the matching API_KEY. Review /metrics for failed jobs.

For rollback, use the last known-good digest and review database compatibility before applying. For cleanup remove only the two deployments and the service you created, then review ECR image retention separately. PostgreSQL, Redis, cluster and registry lifecycles remain operator-managed.

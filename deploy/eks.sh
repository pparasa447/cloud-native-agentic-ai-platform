#!/usr/bin/env bash
# Run from the repository root. No cloud calls without explicit --run.
set -euo pipefail
name=triage-service
if [[ ${1:-} != --run ]]; then
  echo "Preview only: build $name, push to existing ECR, apply API, Service and worker to EKS."
  echo "Set AWS_ACCOUNT_ID, AWS_REGION, EKS_CLUSTER and K8S_NAMESPACE, then pass --run."
  exit 0
fi
: "${AWS_ACCOUNT_ID:?}" "${AWS_REGION:?}" "${EKS_CLUSTER:?}" "${K8S_NAMESPACE:?}"
[[ $AWS_ACCOUNT_ID =~ ^[0-9]{12}$ && $AWS_REGION =~ ^[a-z0-9-]+$ ]]
[[ $K8S_NAMESPACE =~ ^[a-z0-9][a-z0-9-]*$ && $EKS_CLUSTER =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]
export AWS_DEFAULT_REGION="$AWS_REGION"
for tool in aws docker kubectl python3 git; do command -v "$tool" >/dev/null; done
[[ "$(aws sts get-caller-identity --query Account --output text)" == "$AWS_ACCOUNT_ID" ]] || {
  echo 'Wrong AWS account' >&2; exit 2;
}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export KUBECONFIG="$tmp/config"
aws eks update-kubeconfig --name "$EKS_CLUSTER" --region "$AWS_REGION" --kubeconfig "$KUBECONFIG"
k=(kubectl --namespace "$K8S_NAMESPACE")
"${k[@]}" get secret triage-config -o name
for resource in deployments.apps services; do
  for action in create patch; do "${k[@]}" auth can-i "$action" "$resource"; done
done
repo=$(aws ecr describe-repositories --repository-names "$name" --query 'repositories[0].repositoryUri' --output text)
registry=${repo%%/*}
[[ $registry == "$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com" ]] || exit 2
tag="$(git rev-parse --short HEAD)-$(date +%s)-$RANDOM"
export DOCKER_CONFIG="$tmp/docker"
mkdir -p "$DOCKER_CONFIG"
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$registry"
docker build --platform linux/amd64 -f deploy/Dockerfile -t "$repo:$tag" .
docker push "$repo:$tag"
digest=$(aws ecr describe-images --repository-name "$name" --image-ids imageTag="$tag" --query 'imageDetails[0].imageDigest' --output text)
[[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]
python3 deploy/render.py "$repo@$digest" > "$tmp/job.json"
python3 - "$tmp/job.json" "$tmp" <<'PY'
import json, sys
for i,item in enumerate(json.load(open(sys.argv[1]))["items"]):
    with open(f"{sys.argv[2]}/{i}.json","w") as f:
        json.dump(item,f)
PY
for i in 0 1 2; do
  "${k[@]}" apply -f "$tmp/$i.json"
  if [[ $i == 0 ]]; then "${k[@]}" rollout status deployment/triage-api --timeout=180s; fi
done
"${k[@]}" rollout status deployment/triage-worker --timeout=180s

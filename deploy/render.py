"""Emit a Kubernetes List. The operator manages backing services and secrets."""
import json
import re
import sys


def render(image):
    if not re.fullmatch(r"[a-z0-9./_-]+@sha256:[0-9a-f]{64}",image):
        raise ValueError("Supply an immutable image digest")
    items=[]
    for role in ["api","worker"]:
        label={"app":"triage-"+role}
        keys=["DATABASE_URL","REDIS_URL"]+(["API_KEY"] if role=="api" else [])
        c=dict(name=role,image=image,
               env=[dict(name=k,valueFrom=dict(secretKeyRef=dict(name="triage-config",key=k))) for k in keys],
               securityContext=dict(readOnlyRootFilesystem=True,allowPrivilegeEscalation=False,
                                    capabilities={"drop":["ALL"]}),
               resources=dict(requests={"cpu":"100m","memory":"128Mi"},limits={"cpu":"1","memory":"512Mi"}))
        if role=="api":
            c.update(ports=[{"containerPort":8000}],readinessProbe={"httpGet":{"path":"/health","port":8000}})
        else:
            c["command"]=["python","worker.py"]
        pod=dict(automountServiceAccountToken=False,containers=[c],nodeSelector={"kubernetes.io/arch":"amd64"},
                 securityContext=dict(runAsNonRoot=True,runAsUser=10001,seccompProfile={"type":"RuntimeDefault"}))
        items.append(dict(apiVersion="apps/v1",kind="Deployment",metadata={"name":label["app"]},
                          spec=dict(replicas=1,selector={"matchLabels":label},
                                    template={"metadata":{"labels":label},"spec":pod})))
    items.insert(1,dict(apiVersion="v1",kind="Service",metadata={"name":"triage-api"},
                        spec={"type":"ClusterIP","ports":[{"port":8000}],"selector":{"app":"triage-api"}}))
    return dict(apiVersion="v1",kind="List",items=items)


if __name__=="__main__":
    print(json.dumps(render(sys.argv[1]),indent=2))

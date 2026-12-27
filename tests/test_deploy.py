import pytest
from kubernetes_validate import validate
from deploy.render import render


def test_manifest():
    api, service, worker = render("example.org/triage@sha256:" + "a" * 64)["items"]
    for item in [api, service, worker]:
        validate(item, "1.34.0", strict=True)
    assert service["spec"]["type"] == "ClusterIP"
    assert "API_KEY" not in str(worker)


def test_tag_refused():
    with pytest.raises(ValueError):
        render("triage:latest")

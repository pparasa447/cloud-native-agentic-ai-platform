from agent import ModelGuard, triage


def test_recovery():
    calls = []
    now = [0]

    def model(data):
        calls.append(data)
        if len(calls) <= 3:
            raise TimeoutError
        return {"check": "verify the service", "rows": [1]}

    guard = ModelGuard(model, lambda: now[0])
    for _ in range(3):
        report = triage("HTTP 503 token=private", guard)
        assert report["model"] == "model_unavailable"
        assert report["findings"][0]["topic"] == "api"
    assert triage("HTTP 503", guard)["model"] == "circuit_open"
    assert len(calls) == 3 and "private" not in str(calls)
    now[0] = 60
    assert triage("HTTP 503", guard)["rows"] == [1]
    assert guard.failures == 0


def test_invalid_json_object():
    assert triage("deadlock", lambda f: [])["model"] == "rejected"

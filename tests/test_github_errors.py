"""GitHub request, error handling, warning and diagnostics tests."""
from types import SimpleNamespace

import pytest

import api
import repo_agent

TOKEN = "ghp_test_token_value_123456"
DIFF = (
    "diff --git a/a.py b/a.py\n"
    "--- a/a.py\n"
    "+++ b/a.py\n"
    "@@ -0,0 +1 @@\n"
    "+print(1)\n"
)


class FakeResponse:
    def __init__(self, status, payload=None, text="", headers=None, reason=""):
        self.status_code = status
        self._payload = payload
        self.text = text
        self.headers = headers or {}
        self.reason = reason

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def patch_get(monkeypatch, *responses):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append({"url": url, "headers": dict(headers or {}), "timeout": timeout})
        result = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(repo_agent.requests, "get", fake_get)
    return calls


def test_token_loading_and_headers(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", '  "ghp_abc123"  ')
    assert repo_agent.get_github_token() == "ghp_abc123"
    assert repo_agent.token_type() == "classic"
    calls = patch_get(monkeypatch, FakeResponse(200, text=DIFF))
    assert repo_agent.fetch_github_diff("o", "r", "1") == DIFF
    headers = calls[0]["headers"]
    assert headers["Accept"] == "application/vnd.github.v3.diff"
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert headers["User-Agent"] == "gitdefender"
    assert headers["Authorization"] == "Bearer ghp_abc123"


def test_no_token_omits_authorization(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    calls = patch_get(monkeypatch, FakeResponse(200, text=DIFF))
    assert repo_agent.fetch_github_diff("o", "r", "1") == DIFF
    assert "Authorization" not in calls[0]["headers"]
    assert calls[0]["headers"]["User-Agent"] == "gitdefender"


def test_401_retries_once_without_token_and_adds_warning(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    calls = patch_get(
        monkeypatch,
        FakeResponse(401, payload={"message": "Bad credentials"}),
        FakeResponse(200, text=DIFF),
    )
    warnings = []
    assert repo_agent.fetch_github_diff("o", "r", "1", warnings) == DIFF
    assert len(calls) == 2
    assert calls[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert "Authorization" not in calls[1]["headers"]
    assert warnings == [repo_agent.TOKEN_401_WARNING]
    assert TOKEN not in warnings[0]


def test_401_retry_failure_raises_clear_error(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    calls = patch_get(
        monkeypatch,
        FakeResponse(401, payload={"message": "Bad credentials"}),
        FakeResponse(401, payload={"message": "Bad credentials"}),
    )
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    assert str(exc.value) == "GitHub token is invalid or expired."
    assert len(calls) == 2
    assert TOKEN not in str(exc.value)


def test_401_without_token_raises(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    calls = patch_get(monkeypatch, FakeResponse(401, payload={"message": "Bad credentials"}))
    with pytest.raises(RuntimeError, match="GitHub token is invalid or expired"):
        repo_agent.fetch_github_diff("o", "r", "1")
    assert len(calls) == 1


@pytest.mark.parametrize("with_token", [True, False])
def test_403_rate_limit_message(monkeypatch, with_token):
    if with_token:
        monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    else:
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    patch_get(
        monkeypatch,
        FakeResponse(
            403,
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"},
            payload={"message": "API rate limit exceeded"},
        ),
    )
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    who = "yes" if with_token else "no"
    assert str(exc.value) == (
        f"GitHub rate limit reached (authenticated: {who}). Resets at 00:00 UTC."
    )
    assert TOKEN not in str(exc.value)


def test_403_denied_uses_github_message(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    patch_get(
        monkeypatch,
        FakeResponse(403, payload={"message": "Resource not accessible"}),
    )
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    assert str(exc.value) == "GitHub denied access: Resource not accessible"


def test_404_message(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    patch_get(monkeypatch, FakeResponse(404, payload={"message": "Not Found"}))
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    assert str(exc.value) == "Pull request not found, or the repository is private."


@pytest.mark.parametrize("status", [406, 422])
def test_diff_too_large_messages(monkeypatch, status):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    patch_get(
        monkeypatch,
        FakeResponse(
            status,
            payload={"message": "Sorry, the diff exceeded the maximum number of lines"},
        ),
    )
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    assert str(exc.value) == "GitHub cannot return a diff this large."


def test_429_retry_after(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    patch_get(monkeypatch, FakeResponse(429, headers={"Retry-After": "30"}))
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    assert str(exc.value) == "GitHub secondary rate limit; retry after 30 seconds"


def test_token_never_leaks_in_error_or_result(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    patch_get(monkeypatch, FakeResponse(403, payload={"message": f"bad {TOKEN}"}))
    with pytest.raises(RuntimeError) as exc:
        repo_agent.fetch_github_diff("o", "r", "1")
    assert TOKEN not in str(exc.value)
    assert "[REDACTED]" in str(exc.value)

    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    patch_get(
        monkeypatch,
        FakeResponse(401, payload={"message": "Bad credentials"}),
        FakeResponse(200, text=DIFF),
    )
    update = repo_agent.run(SimpleNamespace(
        diff="", source="https://github.com/o/r/pull/1", demo=False,
    ))
    assert update["warnings"] == [repo_agent.TOKEN_401_WARNING]
    assert TOKEN not in repr(update)


def test_startup_log_line_has_type_length_not_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "github_pat_example_secret")
    line = repo_agent.github_token_log_line()
    assert line == (
        "GITHUB_TOKEN configured: yes (fine-grained, 25 characters)"
    )
    assert "example_secret" not in line
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert repo_agent.github_token_log_line() == (
        "GITHUB_TOKEN configured: no (unknown, 0 characters)"
    )


def test_diag_github_localhost_only_and_no_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_example_secret")
    calls = patch_get(
        monkeypatch,
        FakeResponse(
            200,
            payload={"rate": {"limit": 5000, "remaining": 4999, "reset": 1700000000}},
        ),
    )
    local = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    data = api.diag_github(local)
    assert data == {
        "token_configured": True,
        "token_type": "classic",
        "authenticated": True,
        "rate_limit": {"limit": 5000, "remaining": 4999, "reset": 1700000000},
    }
    assert "ghp_example_secret" not in repr(data)
    assert calls[0]["url"] == "https://api.github.com/rate_limit"
    assert calls[0]["headers"]["Authorization"] == "Bearer ghp_example_secret"

    remote = SimpleNamespace(client=SimpleNamespace(host="203.0.113.5"))
    denied = api.diag_github(remote)
    assert denied.status_code == 404


def test_diag_github_unauthenticated(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    calls = patch_get(
        monkeypatch,
        FakeResponse(
            200,
            payload={"resources": {"core": {"limit": 60, "remaining": 59, "reset": 1}}},
        ),
    )
    data = api.diag_github(SimpleNamespace(client=SimpleNamespace(host="::1")))
    assert data["token_configured"] is False
    assert data["token_type"] == "unknown"
    assert data["authenticated"] is False
    assert data["rate_limit"] == {"limit": 60, "remaining": 59, "reset": 1}
    assert "Authorization" not in calls[0]["headers"]

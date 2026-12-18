"""Browser fixture checks that don't need Playwright or a running server."""
from unittest.mock import Mock

import pytest

from tests.browser.conftest import live_url, remote_project


def test_live_url_only_starts_local_server_without_remote_url(monkeypatch):
    request = Mock()
    request.getfixturevalue.return_value = "http://127.0.0.1:1234"
    monkeypatch.setenv("VAUNDRO_E2E_BASE_URL", "https://staging.example.org/")
    assert live_url.__wrapped__(request) == "https://staging.example.org"
    request.getfixturevalue.assert_not_called()

    monkeypatch.delenv("VAUNDRO_E2E_BASE_URL")
    assert live_url.__wrapped__(request) == "http://127.0.0.1:1234"
    request.getfixturevalue.assert_called_once_with("local_server")


def test_remote_project_refuses_unrelated_workspaces():
    client = Mock()
    client.get.return_value.raise_for_status.return_value.json.return_value = [
        {"slug": "other"}, {"slug": "staging-e2e"},
    ]
    with pytest.raises(pytest.fail.Exception, match="staging-e2e"):
        with remote_project(client):
            pytest.fail("unexpected project")
    client.post.assert_not_called()
    client.delete.assert_not_called()


def test_remote_project_cleans_up_after_failure():
    client = Mock()
    client.get.return_value.raise_for_status.return_value.json.return_value = [
        {"slug": "staging-e2e", "id": "workspace"},
    ]
    client.post.return_value.status_code = 201
    client.post.return_value.json.side_effect = lambda: {
        "id": "fresh", "workspace_id": "workspace", "name": client.post.call_args.kwargs["json"]["name"],
    }
    client.delete.return_value.status_code = 204
    with pytest.raises(RuntimeError, match="journey failed"):
        with remote_project(client) as pid:
            assert pid == "fresh"
            raise RuntimeError("journey failed")
    client.delete.assert_called_once_with("/api/v1/projects/fresh")

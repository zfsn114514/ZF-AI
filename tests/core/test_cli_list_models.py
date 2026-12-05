"""``main.py --list-models`` 的返回码与失败路径。"""

from __future__ import annotations

from types import SimpleNamespace

import main as entry


class _Providers:
    def __init__(self, models=None, error: Exception | None = None) -> None:
        self.models = models or []
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def fetch_models(self, config, *, timeout: float = 8.0):
        self.calls.append((config.base_url, config.api_key))
        if self.error is not None:
            raise self.error
        return self.models


def test_list_models_success() -> None:
    providers = _Providers(["a", "b"])
    code = entry._run_list_models(SimpleNamespace(providers=providers), "http://x/v1", "")
    assert code == 0
    assert providers.calls == [("http://x/v1", "")]


def test_list_models_empty_means_failure() -> None:
    code = entry._run_list_models(SimpleNamespace(providers=_Providers([])), "http://x/v1", "")
    assert code == 1


def test_list_models_reports_error() -> None:
    providers = _Providers(error=RuntimeError("连接被拒绝"))
    code = entry._run_list_models(SimpleNamespace(providers=providers), "http://x/v1", "")
    assert code == 1


def test_list_models_without_service_slot() -> None:
    assert entry._run_list_models(SimpleNamespace(), "http://x/v1", "") == 2

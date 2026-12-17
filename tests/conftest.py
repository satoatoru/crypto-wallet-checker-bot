import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wallet_monitor.http import ProviderError


class FakeHttp:
    """Answers by URL fragment. A value that is an Exception is raised; a list is used one item per call."""

    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    async def get_json(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        for fragment, answer in self.routes.items():
            if fragment in url:
                if isinstance(answer, list):
                    answer = answer.pop(0) if len(answer) > 1 else answer[0]
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise ProviderError("no route")


BTC = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
ETH = "0xde0b295669a9fd93d5f28d9ec85e40f4cb697bae"
TRON = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"

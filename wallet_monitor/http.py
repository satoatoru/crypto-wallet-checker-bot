"""One place for outgoing requests. Certificates are verified, and errors never carry the URL
(it can contain an API key)."""

from __future__ import annotations

from typing import Any, Mapping, Optional, Protocol

import aiohttp


class ProviderError(Exception):
    """A data provider failed or answered with something unusable. The text is safe to log."""


class JsonClient(Protocol):
    async def get_json(self, url: str, params: Optional[Mapping[str, Any]] = None,
                       headers: Optional[Mapping[str, str]] = None) -> Any: ...


class Http:
    def __init__(self, timeout: int = 10) -> None:
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: Optional[aiohttp.ClientSession] = None

    async def get_json(self, url: str, params: Optional[Mapping[str, Any]] = None,
                       headers: Optional[Mapping[str, str]] = None) -> Any:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        host = url.split("/")[2] if "//" in url else url
        try:
            async with self._session.get(url, params=params, headers=headers) as response:
                if response.status != 200:
                    raise ProviderError(f"{host}: HTTP {response.status}")
                return await response.json(content_type=None)
        except ProviderError:
            raise
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise ProviderError(f"{host}: {type(exc).__name__}") from None

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

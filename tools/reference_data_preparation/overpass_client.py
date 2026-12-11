"""Talking to the Overpass API, with a cache so that re-running the tool is cheap and repeatable.

Every response is written to the cache folder under the hash of the query that produced it.
A second run with the same query reads the file instead of asking the server again, which keeps
the tool idempotent and keeps load off a free public service.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import requests

from .configuration import PreparationConfiguration, SourceUnavailableError

_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})


class OverpassClient:
    def __init__(self, configuration: PreparationConfiguration, refresh_cache: bool = False) -> None:
        self._configuration = configuration
        self._refresh_cache = refresh_cache
        self._cache_folder = configuration.cache_folder
        self._cache_folder.mkdir(parents=True, exist_ok=True)

    def run_query(self, query_text: str, description: str) -> dict[str, Any]:
        """Return the parsed Overpass response for a query, from cache when possible."""
        cache_path = self._cache_path_for(query_text)
        if cache_path.exists() and not self._refresh_cache:
            print(f"  using cached response for {description} ({cache_path.name})")
            return json.loads(cache_path.read_text(encoding="utf-8"))

        print(f"  requesting {description} from {self._configuration.overpass_endpoint_url}")
        response_text = self._request_with_retries(query_text, description)
        try:
            parsed_response = json.loads(response_text)
        except json.JSONDecodeError as error:
            raise SourceUnavailableError(
                f"Overpass returned something that is not JSON for {description}. "
                f"First 200 characters: {response_text[:200]!r}"
            ) from error

        cache_path.write_text(json.dumps(parsed_response), encoding="utf-8")
        element_count = len(parsed_response.get("elements", []))
        print(f"  received {element_count} elements for {description}")
        return parsed_response

    def _cache_path_for(self, query_text: str) -> Path:
        query_hash = hashlib.sha256(query_text.encode("utf-8")).hexdigest()[:16]
        return self._cache_folder / f"overpass_{query_hash}.json"

    def _request_with_retries(self, query_text: str, description: str) -> str:
        last_failure_description = "no attempt was made"
        for attempt_number in range(1, self._configuration.overpass_maximum_attempts + 1):
            try:
                response = requests.post(
                    self._configuration.overpass_endpoint_url,
                    data={"data": query_text},
                    headers={"User-Agent": self._configuration.request_user_agent},
                    timeout=self._configuration.overpass_timeout_seconds,
                )
            except requests.RequestException as error:
                last_failure_description = f"the request failed: {error}"
            else:
                if response.status_code == 200:
                    return response.text
                last_failure_description = f"the server answered with status {response.status_code}"
                if response.status_code not in _RETRYABLE_STATUS_CODES:
                    break

            if attempt_number < self._configuration.overpass_maximum_attempts:
                pause_seconds = self._configuration.overpass_retry_pause_seconds * attempt_number
                print(
                    f"  attempt {attempt_number} for {description} did not succeed "
                    f"({last_failure_description}); waiting {pause_seconds:.0f} s"
                )
                time.sleep(pause_seconds)

        raise SourceUnavailableError(
            f"Could not fetch {description} from {self._configuration.overpass_endpoint_url} "
            f"after {self._configuration.overpass_maximum_attempts} attempts: "
            f"{last_failure_description}. The tool stops here rather than inventing data. "
            "Check that this machine can reach the Overpass API, or try another Overpass "
            "endpoint with --overpass-endpoint-url."
        )

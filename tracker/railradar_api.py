"""Minimal RailRadar API client (https://railradar.in/docs). Standard library only.

The API key comes from the RAILRADAR_API_KEY environment variable, or from a `.env` file
in the working directory. Never commit the key; `.env` is in .gitignore.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

BASE_URL = "https://api.railradar.in"
ENV_VAR = "RAILRADAR_API_KEY"
TIMEOUT_SECONDS = 30


class RailRadarError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: str

    def json(self):
        return json.loads(self.body)

    @property
    def quota(self) -> dict[str, str]:
        return {k: v for k, v in self.headers.items() if k.lower().startswith("x-ratelimit")}


def env_value(name: str, env_file: str | Path = ".env") -> str:
    """A setting from the environment, else from the `.env` file; "" if unset or empty."""
    value = os.environ.get(name, "").strip()
    if not value:
        path = Path(env_file)
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                if key.strip() == name:
                    value = val.strip().strip('"').strip("'")
                    break
    return value


def load_api_key(env_file: str | Path = ".env") -> str:
    key = env_value(ENV_VAR, env_file)
    if not key:
        raise RailRadarError(f"No API key: set {ENV_VAR} in the environment or in .env")
    return key


class RailRadarClient:
    def __init__(self, api_key: str | None = None, base_url: str = BASE_URL):
        self.api_key = api_key or load_api_key()
        self.base_url = base_url

    def get(self, path: str, params: dict | None = None) -> Response:
        """GET a /v1 path. Returns the response for any HTTP status; raises only on network errors."""
        query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "train-punctuality-tracker/0.1",
        })
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as r:
                return Response(r.status, dict(r.headers.items()), r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return Response(e.code, dict(e.headers.items()), e.read().decode("utf-8", "replace"))
        except urllib.error.URLError as e:
            raise RailRadarError(f"network error: {e.reason}") from e

    def live(self, train_no: str, run_date: str | None = None) -> Response:
        return self.get(f"/v1/trains/{urllib.parse.quote(train_no)}/live", {"date": run_date})

    def schedule(self, train_no: str) -> Response:
        return self.get(f"/v1/trains/{urllib.parse.quote(train_no)}")

    def between(self, from_code: str, to_code: str) -> Response:
        return self.get(f"/v1/trains/between/{urllib.parse.quote(from_code)}/{urllib.parse.quote(to_code)}")

    def stations(self) -> Response:
        """Every Indian railway station as {code: name}, active stations first (one request)."""
        return self.get("/v1/lookup/stations")

    def delay(self, train_no: str) -> Response:
        """RailRadar's historical AVERAGE delay profile (window not documented)."""
        return self.get(f"/v1/trains/{urllib.parse.quote(train_no)}/delay")


def error_of(resp: Response) -> tuple[str | None, str]:
    """(error code, message) from a RailRadar error body, as far as it can be read."""
    try:
        err = resp.json().get("error") or {}
        if isinstance(err, dict):
            return err.get("code"), err.get("message") or resp.body[:300]
        return None, str(err)
    except (ValueError, AttributeError):
        return None, resp.body[:300]

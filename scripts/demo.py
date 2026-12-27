"""Run the paid-credential-free SLOShield alpha demo against Docker Compose."""

from __future__ import annotations

import argparse
import http.client
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).parents[1]


def request_json(
    url: str,
    body: dict[str, object] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, object]:
    request = Request(
        url,
        method="POST" if body is not None else "GET",
        headers={"content-type": "application/json", **(headers or {})},
        data=(
            json.dumps(body, separators=(",", ":")).encode()
            if body is not None
            else None
        ),
    )
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def body(*, stream: bool) -> dict[str, object]:
    return {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "SLOShield demo"}],
        "max_tokens": 8,
        "stream": stream,
    }


def wait_until_ready(base_url: str, timeout_seconds: float = 30.0) -> object:
    deadline = time.monotonic() + timeout_seconds
    last_result: object = "no response"
    while time.monotonic() < deadline:
        try:
            status, last_result = request_json(f"{base_url}/readyz")
            if status == 200:
                return last_result
        except (URLError, ConnectionError, http.client.RemoteDisconnected) as error:
            last_result = type(error).__name__
        time.sleep(0.5)
    raise SystemExit(f"gateway did not become ready: {last_result}")


def main() -> None:
    parser = argparse.ArgumentParser(description="SLOShield 90-second alpha demo")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")

    ready = wait_until_ready(base_url)
    print(f"1. readiness: {ready}")

    request_id = uuid4().hex
    status, response = request_json(
        f"{base_url}/v1/chat/completions",
        body(stream=False),
        headers={
            "x-tenant-id": "default",
            "idempotency-key": f"demo-normal-{request_id}",
        },
    )
    if status != 200:
        raise SystemExit(f"buffered request failed: {status} {response}")
    print(f"2. governed buffered request: HTTP {status}")

    stream_request = Request(
        f"{base_url}/v1/chat/completions",
        method="POST",
        headers={
            "content-type": "application/json",
            "x-tenant-id": "default",
            "idempotency-key": f"demo-stream-{request_id}",
        },
        data=json.dumps(body(stream=True)).encode(),
    )
    with urlopen(stream_request, timeout=10) as stream:
        first_event = stream.readline().decode(errors="replace").strip()
    print(f"3. first SSE event then client close: {first_event[:100]}")

    with urlopen(f"{base_url}/metrics", timeout=10) as metrics_response:
        metrics = metrics_response.read().decode()
    if "sloshield_requests_received_total" not in metrics:
        raise SystemExit("metrics endpoint lacks request counter")
    print("4. Prometheus lifecycle metrics: present")

    overload = json.loads(
        (ROOT / "experiments/uncontrolled_vs_bounded/results.json").read_text()
    )
    tenant = json.loads(
        (ROOT / "experiments/tenant_isolation/results.json").read_text()
    )
    budget = json.loads(
        (ROOT / "experiments/budget_overspend/http_results.json").read_text()
    )
    print(
        "5. saved overload result: "
        f"bounded max active={overload['bounded']['maximum_provider_active']}, "
        f"provider failures={overload['bounded']['provider_failed']}"
    )
    print(
        "6. saved quota isolation result: "
        f"noisy={tenant['noisy']['status_counts']}, "
        f"normal={tenant['normal']['status_counts']}"
    )
    print(
        "7. saved budget result: "
        f"statuses={budget['status_counts']}, "
        f"max internal overshoot={budget['maximum_internal_overshoot_microusd']}"
    )


if __name__ == "__main__":
    main()

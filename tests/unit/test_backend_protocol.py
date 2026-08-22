import subprocess
import sys


def test_fake_backend_can_implement_protocol_without_httpx() -> None:
    script = """
import sys
sys.modules['httpx'] = None
from sloshield.backends.base import Backend, UpstreamResponse

class FakeBackend:
    async def send(self, request):
        return UpstreamResponse.buffered(status_code=200, headers={}, body=b'{}')

assert isinstance(FakeBackend(), Backend)
"""

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr


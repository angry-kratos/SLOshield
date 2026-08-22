from collections.abc import AsyncIterator

from sloshield.usage import UsageCapturingStream


async def chunks(*values: bytes) -> AsyncIterator[bytes]:
    for value in values:
        yield value


async def test_usage_is_captured_across_arbitrary_chunk_boundaries() -> None:
    source = chunks(
        b'data: {"choices":[{"delta":{"content":"hello"}}]}\n',
        b'\ndata: {"choices":[],"usage":{"prompt_tokens":2,',
        b'"completion_tokens":3,"total_tokens":5}}\n\ndata: [DONE]\n\n',
    )
    capture = UsageCapturingStream(source)

    relayed = b"".join([piece async for piece in capture])

    assert b"hello" in relayed
    assert capture.usage is not None
    assert capture.usage.input_tokens == 2
    assert capture.usage.output_tokens == 3


async def test_malformed_sse_is_relayed_without_crashing_capture() -> None:
    source = chunks(b"data: {malformed-json}\n\n", b"data: [DONE]\n\n")
    capture = UsageCapturingStream(source)

    assert b"".join([piece async for piece in capture]) == (
        b"data: {malformed-json}\n\ndata: [DONE]\n\n"
    )
    assert capture.usage is None


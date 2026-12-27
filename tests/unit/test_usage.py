from collections.abc import AsyncIterator

from sloshield.usage import UsageCapturingStream, usage_from_json


def test_normal_json_usage_aliases_are_normalized() -> None:
    usage = usage_from_json(
        b'{"usage":{"input_tokens":7,"output_tokens":11,"total_tokens":18}}'
    )

    assert usage is not None
    assert usage.input_tokens == 7
    assert usage.output_tokens == 11


def test_invalid_or_missing_normal_usage_returns_none() -> None:
    assert usage_from_json(b"not-json") is None
    assert usage_from_json(b'{"usage":{"prompt_tokens":true}}') is None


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


async def test_usage_is_captured_from_crlf_framed_events() -> None:
    source = chunks(
        b'data: {"choices":[{"delta":{"content":"hello"}}]}\r\n\r',
        b'\ndata: {"choices":[],"usage":{"prompt_tokens":2,',
        b'"completion_tokens":3}}\r\n\r\ndata: [DONE]\r\n\r\n',
    )
    capture = UsageCapturingStream(source)

    relayed = b"".join([piece async for piece in capture])

    assert relayed.count(b"\r\n\r\n") == 3
    assert capture.usage is not None
    assert (capture.usage.input_tokens, capture.usage.output_tokens) == (2, 3)

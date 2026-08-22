from sloshield.quotas.token_bucket import TokenBucket


def test_token_bucket_refills_from_an_injected_monotonic_clock() -> None:
    bucket = TokenBucket(capacity=10, refill_per_second=2, now=0.0)

    bucket.commit(8)
    assert bucket.available(now=0.0) == 2
    assert bucket.available(now=1.5) == 5
    assert bucket.available(now=100.0) == 10


def test_token_bucket_reports_a_positive_retry_delay() -> None:
    bucket = TokenBucket(capacity=2, refill_per_second=1, now=0.0)
    bucket.commit(2)

    assert bucket.retry_after(amount=1, now=0.0) == 1


def test_token_bucket_rejects_a_commit_without_capacity() -> None:
    bucket = TokenBucket(capacity=1, refill_per_second=1, now=0.0)

    try:
        bucket.commit(2)
    except RuntimeError as error:
        assert str(error) == "token bucket commit exceeds available capacity"
    else:
        raise AssertionError("invalid commit unexpectedly succeeded")

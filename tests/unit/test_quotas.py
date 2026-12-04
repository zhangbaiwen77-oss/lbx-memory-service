from memory_service.policies.quotas import within_quota


def test_quota():
    assert within_quota(9, 10)
    assert not within_quota(10, 10)

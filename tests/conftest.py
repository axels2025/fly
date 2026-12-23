import pytest


@pytest.fixture(autouse=True)
def no_live_ignav(monkeypatch):
    """The real key may be in this Mac's Keychain. Tests must never spend requests."""
    from fly import ignav

    monkeypatch.setattr(ignav, "available", lambda settings: False)
    monkeypatch.setattr(ignav.httpx, "post", lambda *a, **k: pytest.fail("live request in a test"))

from fly import notify


def test_telegram_text_escapes_and_splits():
    parts = notify.telegram_text("💵 <HIGH>", "A&B <script>\n" + ("x" * 100 + "\n") * 100, "https://e.com/?a=1&b=2")
    assert parts[0].startswith("<b>💵 &lt;HIGH&gt;</b>") and "A&amp;B &lt;script&gt;" in parts[0]
    assert len(parts) > 1 and all(len(p) <= 4096 for p in parts)
    assert parts[-1].endswith('<a href="https://e.com/?a=1&amp;b=2">Open</a>')


def test_telegram_errors_never_contain_the_token(monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("https://api.telegram.org/botSECRET123/sendMessage failed")
    monkeypatch.setattr(notify.httpx, "post", boom)
    try:
        notify.telegram_api("sendMessage", {}, token="SECRET123")
    except notify.TelegramError as e:
        assert "SECRET123" not in str(e) and e.__cause__ is None and e.__suppress_context__
    else:
        raise AssertionError


class S:
    def __init__(self, n):
        self.notify = n


def test_providers_single_or_list():
    assert notify.providers(S({"provider": "ntfy"})) == ["ntfy"]
    assert notify.providers(S({"provider": "ntfy", "providers": ["ntfy", "telegram"]})) == ["ntfy", "telegram"]


def test_serpapi_errors_never_contain_the_key(monkeypatch):
    import httpx
    import pytest

    from fly import serpapi

    def fake(url, params, timeout):
        return httpx.Response(401, request=httpx.Request("GET", url, params=params))
    monkeypatch.setattr(serpapi.httpx, "get", fake)
    with pytest.raises(RuntimeError) as e:
        serpapi._get(serpapi.BASE, {"api_key": "SECRET123", "q": 1}, 5)
    assert "SECRET123" not in str(e.value) and "401" in str(e.value)

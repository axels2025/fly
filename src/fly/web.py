"""Fetch page text politely: RSS via feedparser, everything else via headless Chromium."""

from __future__ import annotations

import feedparser

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def page_text(url: str, max_chars: int = 20000, wait_ms: int = 2500) -> str:
    from playwright.sync_api import Error

    try:
        return _read_page(url, max_chars, wait_ms, [])
    except Error as exc:
        if "ERR_HTTP2_PROTOCOL_ERROR" not in str(exc):
            raise
        return _read_page(url, max_chars, wait_ms, ["--disable-http2"])


def _read_page(url, max_chars, wait_ms, args):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=args)
        try:
            page = browser.new_page(user_agent=UA, locale="en-AU")
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                if "Download is starting" in str(e):
                    return "[This URL is a file download (e.g. PDF), not a web page.]"
                raise
            if response and not response.ok:
                raise ValueError(f"Source returned HTTP {response.status}")
            page.wait_for_timeout(wait_ms)
            text = page.inner_text("body")
        finally:
            browser.close()
    return text[:max_chars]


def feed_text(url: str, max_items: int = 25) -> str:
    f = feedparser.parse(url, agent=UA)
    lines = []
    for e in f.entries[:max_items]:
        summary = (e.get("summary") or "")[:400]
        lines.append(f"- {e.get('published', '')} | {e.get('title', '')} | {e.get('link', '')}\n  {summary}")
    return "\n".join(lines)

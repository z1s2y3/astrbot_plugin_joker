"""Read public video metadata and public Bilibili subtitles for review."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

try:
    from ai_sources import source_url
except ImportError:
    from ..ai_sources import source_url


class _Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            data = dict(attrs)
            self.values[data.get("property", data.get("name", ""))] = data.get(
                "content", ""
            )


async def _read(client: httpx.AsyncClient, url: str, limit: int = 1200000) -> bytes:
    async with client.stream("GET", url) as response:
        if response.status_code != 200:
            raise ValueError("视频平台未提供公开内容，请填写视频要点后保存。")
        content = bytearray()
        async for part in response.aiter_bytes():
            content.extend(part)
            if len(content) > limit:
                raise ValueError("视频页面内容过大，请手动填写已核对要点。")
        return bytes(content)


_slots = asyncio.Semaphore(2)


async def inspect_source(value: object, *, transport=None) -> dict:
    source_url(value)
    try:
        await asyncio.wait_for(_slots.acquire(), timeout=0.1)
    except TimeoutError as exc:
        raise ValueError("已有视频资料正在读取，请稍后再试。") from exc
    try:
        return await _inspect_source(value, transport=transport)
    finally:
        _slots.release()


async def _inspect_source(value: object, *, transport=None) -> dict:
    platform, identity, url = source_url(value)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(5, connect=3),
        trust_env=False,
        follow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0"},
        transport=transport,
    ) as client:
        try:
            body = (await _read(client, url)).decode("utf-8", errors="replace")
            parser = _Metadata()
            parser.feed(body)
            result = {
                "url": url,
                "title": parser.values.get("og:title", "")[:150],
                "published_on": "",
                "notes": "",
                "description": "",
                "status": "metadata_only",
            }
            if platform == "bilibili":
                match = re.search(r"(?:window\.)?__INITIAL_STATE__\s*=\s*", body)
                data = {}
                if match:
                    try:
                        state, _ = json.JSONDecoder().raw_decode(body[match.end() :])
                        data = state.get("videoData", {})
                    except (ValueError, AttributeError):
                        pass
                result["title"] = str(data.get("title") or result["title"])[:150]
                result["description"] = str(data.get("desc", "") or "")[:2000]
                if data.get("pubdate"):
                    result["published_on"] = (
                        datetime.fromtimestamp(
                            int(data["pubdate"]), ZoneInfo("Asia/Shanghai")
                        )
                        .date()
                        .isoformat()
                    )
                cid = data.get("cid")
                if isinstance(cid, int) and cid > 0:
                    try:
                        player = json.loads(
                            await _read(
                                client,
                                f"https://api.bilibili.com/x/player/v2?bvid={identity}&cid={cid}",
                                300000,
                            )
                        )
                        tracks = (
                            player.get("data", {})
                            .get("subtitle", {})
                            .get("subtitles", [])
                        )
                        tracks.sort(
                            key=lambda item: (
                                not str(item.get("lan", "")).startswith("zh")
                            )
                        )
                        if tracks:
                            subtitle = str(tracks[0].get("subtitle_url", ""))
                            if subtitle.startswith("//"):
                                subtitle = "https:" + subtitle
                            parts = urlsplit(subtitle)
                            if (
                                parts.scheme == "https"
                                and not parts.username
                                and parts.port in (None, 443)
                                and (parts.hostname or "").endswith(".hdslb.com")
                            ):
                                transcript = json.loads(await _read(client, subtitle))
                                result["notes"] = "\n".join(
                                    str(item.get("content", ""))
                                    for item in transcript.get("body", [])
                                )[:6000]
                                if result["notes"]:
                                    result["status"] = "subtitle_available"
                    except (ValueError, httpx.HTTPError, TypeError, AttributeError):
                        pass
            elif not result["title"]:
                result["description"] = (
                    "抖音页面未提供可读取的公开字幕，请填写字幕或核对后的要点。"
                )
            result["message"] = (
                "已读取公开字幕，请核对内容和适用版本后启用。"
                if result["notes"]
                else "没有读取到公开字幕。标题和简介不作为玩法依据，请填写核对后的要点。"
            )
            return result
        except httpx.HTTPError as exc:
            raise ValueError(
                "暂时无法读取视频平台，请手动填写视频要点；未使用登录或绕过访问限制。"
            ) from exc

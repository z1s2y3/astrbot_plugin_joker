"""Reviewed, versioned community sources for group-specific AI grounding."""

from __future__ import annotations

import json
import re
from datetime import date
from urllib.parse import urlsplit


def source_url(value: object) -> tuple[str, str, str]:
    url = str(value or "").strip()
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise ValueError("请填写哔哩哔哩或抖音的 HTTPS 视频完整地址。")
    if parsed.hostname in {"www.bilibili.com", "bilibili.com"}:
        match = re.fullmatch(r"/video/(BV[A-Za-z0-9]{10})/?", parsed.path)
        if match:
            return "bilibili", match[1], f"https://www.bilibili.com/video/{match[1]}/"
    if parsed.hostname in {"www.douyin.com", "douyin.com"}:
        match = re.fullmatch(r"/video/(\d{15,24})/?", parsed.path)
        if match:
            return "douyin", match[1], f"https://www.douyin.com/video/{match[1]}"
    raise ValueError(
        "请打开视频后复制完整网址：bilibili.com/video/BV… 或 douyin.com/video/数字。"
    )


def validate_sources(value: object) -> list[dict]:
    if isinstance(value, str):
        if len(value) > 100000:
            raise ValueError("视频资料内容过长。")
        try:
            value = json.loads(value or "[]")
        except ValueError as exc:
            raise ValueError("视频资料格式无效。") from exc
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError("最多保存 12 条视频资料。")
    result, ids = [], set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("视频资料格式无效。")
        identity = str(item.get("id", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", identity) or identity in ids:
            raise ValueError("视频资料标识无效或重复。")
        _, _, url = source_url(item.get("url"))
        title = str(item.get("title", "") or "").strip()
        topics = str(item.get("topics", "") or "").strip()
        notes = str(item.get("notes", "") or "").strip()
        version = str(item.get("game_version", "") or "").strip()
        published = str(item.get("published_on", "") or "").strip()
        if (
            not title
            or len(title) > 150
            or not topics
            or len(topics) > 120
            or len(notes) > 6000
            or len(version) > 80
        ):
            raise ValueError(
                "视频资料需填写标题和匹配词；标题最多 150 字、匹配词 120 字、要点 6000 字。"
            )
        if published:
            try:
                date.fromisoformat(published)
            except ValueError as exc:
                raise ValueError("视频发布日期请填写 YYYY-MM-DD。") from exc
        enabled = item.get("enabled") is True
        if enabled and (not notes or not version):
            raise ValueError(
                f"启用“{title}”前，请填写已核对要点和适用游戏版本；只有链接或标题不能作为玩法依据。"
            )
        result.append(
            {
                "id": identity,
                "title": title,
                "url": url,
                "topics": topics,
                "notes": notes,
                "game_version": version,
                "published_on": published,
                "enabled": enabled,
            }
        )
        ids.add(identity)
    return result

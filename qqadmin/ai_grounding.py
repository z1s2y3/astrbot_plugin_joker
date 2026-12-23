"""Let models select relevant evidence without inventing gameplay claims."""

from __future__ import annotations

import json
import re


def evidence_sentences(content: str) -> list[str]:
    sentences = [
        part.strip() for part in re.split(r"(?<=[。！？])|\n+", content) if part.strip()
    ]
    return sentences[:40]


def evidence_answer(answer: str, sentences: list[str], max_chars: int = 4000) -> str:
    raw = answer.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw).strip()
    try:
        chosen = json.loads(raw).get("facts", [])
        if not isinstance(chosen, list) or not chosen or len(chosen) > 8:
            raise ValueError
        if any(
            type(index) is not int or index < 1 or index > len(sentences)
            for index in chosen
        ):
            raise ValueError
        selected = sorted(set(chosen))
    except (ValueError, AttributeError, TypeError):
        # A malformed model output must never turn into invented facts.
        selected = list(range(1, min(2, len(sentences)) + 1))
    result = "\n".join(sentences[index - 1] for index in selected)
    if len(result) > max_chars:
        return f"相关资料有 {len(result)} 字，超过本群攻略字数上限。请提高 AI 回复的攻略字数上限，或缩短视频资料中的段落后再问。"
    return result

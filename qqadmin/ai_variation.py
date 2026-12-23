"""Keep repeated model sentences out of the next chat turn."""

from __future__ import annotations

import re
from difflib import SequenceMatcher


def reply_quality_issue(answer: str, history: list[dict]) -> str:
    if re.search(
        r"用户可能(?:想|指|希望|要)|用户要求我|我(?:现在)?可以开始回答|我(?:需要|应该).{0,25}(?:回答|回复)|这(?:样|个回答)应该比较",
        answer,
    ):
        return "不要输出对用户意图的分析和准备回答的过程，只给对方看的回复正文。"
    if re.search(
        r"[（(][^）)\n]{0,24}(?:眨眼|眨眨眼|搓手|拍手|捂脸|翘起嘴角|挠头|眼睛一亮|笑容)[^）)\n]{0,24}[）)]",
        answer,
    ):
        return "不要写括号动作、表情表演，直接自然地说话。"
    memories = re.findall(
        r"(?:咱们|我们|你我|和你).{0,10}(?:上次|之前|一起开黑|一起玩过)|我刚(?:刚)?在群里.{0,12}(?:发了|看到|说过)",
        answer,
    )
    user_history = "\n".join(
        item["content"] for item in history if item["role"] == "user"
    )
    if memories and not any(memory in user_history for memory in memories):
        return "不要编造共同经历、群里发生过的事或你实际做过的事，紧扣用户最新一句。"
    return ""


def repeated_answer(answer: str, previous: list[str]) -> bool:
    normalized = "".join(char for char in answer.casefold() if char.isalnum())[:500]
    if len(normalized) < 16:
        return False
    for old in previous[-6:]:
        candidate = "".join(char for char in old.casefold() if char.isalnum())[:500]
        if (
            len(candidate) >= 16
            and SequenceMatcher(None, normalized, candidate, autojunk=False).ratio()
            >= 0.9
        ):
            return True
    return False


def distinct_history(history: list[dict]) -> list[dict]:
    result, answers, questions = [], [], set()
    for offset in range(0, len(history) - 1, 2):
        question, answer = history[offset : offset + 2]
        if question["content"] not in questions or not repeated_answer(
            answer["content"], answers
        ):
            result.extend((question, answer))
            answers.append(answer["content"])
            questions.add(question["content"])
    return result


def varied_messages(
    system: str,
    history: list[dict],
    prompt: str,
    recent: list[str],
    *,
    rewrite: bool = False,
) -> list[dict]:
    instruction = "本轮只回应最新消息，历史回复用于理解上下文。不要照抄历史中的长句、开场和自我介绍；在符合角色设定的前提下，使用贴合本轮话题的新表达。"
    if rewrite:
        instruction += "上一份草稿重复了旧回答，现已丢弃。请重新理解最新消息，直接给出不同且切题的回答，不提及重写过程。"
        # Preserve the member's information while removing the assistant's
        # repeated examples from a bounded local regeneration request.
        history = [item for item in history if item["role"] == "user"]
    if recent:
        instruction += "前面的自我介绍和开场已经说过。本轮换个贴合当前话题的表达，不要为了变化而编造事实。"
    return (
        [{"role": "system", "content": (system + "\n" + instruction).strip()}]
        + history
        + [{"role": "user", "content": prompt}]
    )


def shorten_answer(answer: str, max_chars: int) -> str:
    if len(answer) <= max_chars:
        return answer
    clipped = answer[: max_chars - 1]
    boundary = max((clipped.rfind(mark) for mark in "。！？!?\n"), default=-1)
    return (
        clipped[: boundary + 1]
        if boundary >= max_chars // 2
        else clipped.rstrip() + "…"
    )

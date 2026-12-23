"""Solve the entered two-column switch panel using exact arithmetic."""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from fractions import Fraction
from itertools import product


def _number(value: object) -> Fraction:
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?\d{1,7}(?:\.\d{1,6})?", text):
        raise ValueError("数字最多 7 位整数、6 位小数，不支持表达式。")
    return Fraction(text)


def _operation(value: object) -> tuple[str, Fraction]:
    text = str(value or "").strip().replace(" ", "")
    text = text.translate(
        str.maketrans({"×": "*", "÷": "/", "−": "-", "＋": "+", "＊": "*"})
    )
    if not text:
        return "+", Fraction(0)
    operator = text[0] if text[0] in "+-*/" else "+"
    operand = _number(text[1:] if text[0] in "+-*/" else text)
    if operator == "/" and operand == 0:
        raise ValueError("除数不能为 0。")
    return operator, operand


def _apply(value: Fraction, operation: tuple[str, Fraction]) -> Fraction:
    operator, operand = operation
    if operator == "+":
        return value + operand
    if operator == "-":
        return value - operand
    if operator == "*":
        return value * operand
    return value / operand


def _display(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else str(value)


def solve_panel(
    initial: object, target_a: object, target_b: object, rows: object
) -> dict:
    start, goal_a, goal_b = (_number(item) for item in (initial, target_a, target_b))
    if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
        raise ValueError("请按屏幕从上到下填写 1–8 行运算。")
    operations = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError("每行必须填写 A 列和 B 列。")
        try:
            left, right = _operation(row.get("a", "")), _operation(row.get("b", ""))
        except ValueError as exc:
            raise ValueError(f"第 {index} 行：{exc}") from exc
        operations.append((index, left, right))
    matches = []
    for switches in product((False, True), repeat=len(operations)):
        a, b = start, start
        steps = []
        for enabled, (index, left, right) in zip(switches, operations, strict=True):
            if enabled:
                a, b = _apply(a, left), _apply(b, right)
                steps.append({"row": index, "a": _display(a), "b": _display(b)})
        else:
            if a == goal_a and b == goal_b:
                matches.append(
                    (tuple(index + 1 for index, on in enumerate(switches) if on), steps)
                )
    matches.sort(key=lambda item: (len(item[0]), item[0]))
    if not matches:
        return {
            "solved": False,
            "solution_count": 0,
            "detail": "没有同时满足 A、B 目标的组合，请检查初始数、目标数、运算符和行顺序。",
        }
    enabled, steps = matches[0]
    return {
        "solved": True,
        "solution_count": len(matches),
        "enabled_rows": list(enabled),
        "disabled_rows": [i for i in range(1, len(rows) + 1) if i not in enabled],
        "initial": _display(start),
        "target_a": _display(goal_a),
        "target_b": _display(goal_b),
        "steps": steps,
    }


def command_result(argument: str) -> str:
    parts = argument.split()
    if len(parts) < 4:
        return "地堡计算 初始数 A目标 B目标 A列,B列 ...\n例：地堡计算 10 12 20 +2,*2 +3,-1\n每行用英文逗号分隔 A、B 运算，按屏幕从上到下填写。"
    rows = _chat_rows(" ".join(parts[3:]))
    result = solve_panel(*parts[:3], rows)
    if not result["solved"]:
        return result["detail"]
    on = "、".join(map(str, result["enabled_rows"])) or "无"
    off = "、".join(map(str, result["disabled_rows"])) or "无"
    return f"开启第 {on} 行；关闭第 {off} 行。\n结果：A = {result['target_a']}，B = {result['target_b']}\n按输入行从上到下运算，请核对游戏面板后操作。"


def _chat_rows(text: str) -> list[dict]:
    cells = [cell for cell in re.split(r"[,，;；\s]+", text.strip()) if cell]
    if not cells or len(cells) % 2 or len(cells) > 16:
        raise ValueError("每行填两个运算，例如 +2 *2；多行可换行一起发送。")
    rows = []
    for index in range(0, len(cells), 2):
        _operation(cells[index])
        _operation(cells[index + 1])
        rows.append({"a": cells[index], "b": cells[index + 1]})
    return rows


class BunkerCalculatorChat:
    """Short-lived guided input, isolated by platform/bot/group/member."""

    def __init__(self, *, clock=time.monotonic):
        self._sessions = OrderedDict()
        self._clock = clock
        self._image_serial = 0

    def _prune(self):
        now = self._clock()
        for key, session in list(self._sessions.items()):
            if now - session["at"] >= 300:
                self._sessions.pop(key, None)

    def pending(self, scope: tuple[str, ...]) -> bool:
        self._prune()
        return scope in self._sessions

    def accepts(self, scope: tuple[str, ...], text: str) -> bool:
        parts = str(text or "").strip().lstrip("/").split(maxsplit=1)
        if parts and parts[0] in {"地堡计算", "地堡计算器"}:
            return True
        return self.pending(scope) and (
            text
            in {
                "取消计算",
                "退出计算",
                "重来",
                "重新计算",
                "上一步",
                "计算",
                "完成",
                "确认",
                "确认计算",
                "查看计算",
            }
            or bool(re.match(r"改(?:初始|目标|\s*第?\s*[1-8])", text))
            or bool(re.fullmatch(r"[+\-*/×÷−＋＊\d.,，;；\s]+", text))
        )

    def begin_image(self, scope: tuple[str, ...]) -> int:
        self._prune()
        self._image_serial += 1
        if scope not in self._sessions and len(self._sessions) >= 256:
            self._sessions.popitem(last=False)
        self._sessions[scope] = {
            "at": self._clock(),
            "numbers": None,
            "rows": [],
            "image_token": self._image_serial,
        }
        self._sessions.move_to_end(scope)
        return self._image_serial

    def image_pending(self, scope: tuple[str, ...], token: int) -> bool:
        self._prune()
        return self._sessions.get(scope, {}).get("image_token") == token

    def receive_image(
        self, scope: tuple[str, ...], token: int, panel: dict, *, confirm: bool = False
    ) -> str | None:
        if not self.image_pending(scope, token):
            return None
        session = self._sessions[scope]
        session.update(
            numbers=list(panel["numbers"]),
            rows=[dict(row) for row in panel["rows"]],
            image=True,
            image_token=None,
            confirm_image=confirm,
            fast_result=not confirm,
            missing_input=bool(panel.get("missing_input")),
            at=self._clock(),
        )
        return self._image_reply(session)

    def image_failed(self, scope: tuple[str, ...], token: int) -> bool:
        if not self.image_pending(scope, token):
            return False
        self._sessions[scope].pop("image_token", None)
        return True

    @staticmethod
    def _image_reply(
        session: dict, *, calculate: bool = False, details: bool = False
    ) -> str:
        initial, a, b = session["numbers"]
        lines = [f"识别：初始 {initial or '?'} → A {a or '?'} / B {b or '?'}"]
        missing = []
        for index, label in enumerate(("初始数", "A目标", "B目标")):
            if session["numbers"][index] is None:
                missing.append(label)
        for index, row in enumerate(session["rows"], 1):
            lines.append(f"{index}：{row['a'] or '?'}　{row['b'] or '?'}")
            for column in ("a", "b"):
                if row[column] is None:
                    missing.append(f"第{index}行{column.upper()}列")
        if missing:
            if missing == ["初始数"]:
                return (
                    "\n".join(lines)
                    + "\n初始数未能确认，请直接回复该数字（或发 改初始 数字）。可查看左侧 INPUT，或尚未拨动开关时的底部数字。"
                )
            return (
                "\n".join(lines)
                + "\n未确认："
                + "、".join(missing)
                + "\n可发 改初始 10、改目标 12 20、改3A +2，或重发清晰截图。"
            )
        if session.get("fast_result") and not details:
            result = solve_panel(*session["numbers"], session["rows"])
            if not result["solved"]:
                return result["detail"] + "\n发 查看计算 核对数字，或重发截图。"
            on = "、".join(map(str, result["enabled_rows"])) or "无"
            off = "、".join(map(str, result["disabled_rows"])) or "无"
            return f"开启第 {on} 行\n关闭第 {off} 行\n初始 {initial} → A {a} / B {b}\n行号从上往下；发 查看计算 可核对全部数字。"
        if session.get("confirm_image", True) and not calculate:
            return (
                "\n".join(lines)
                + "\n核对后发 确认。识别有误可发 改3 +2 *2、改初始 10 或 改目标 12 20。"
            )
        argument = " ".join(
            session["numbers"] + [row["a"] + "," + row["b"] for row in session["rows"]]
        )
        answer = command_result(argument)
        session["confirmed"] = True
        return (
            "\n".join(lines)
            + "\n"
            + answer
            + "\n可改对应数字或运算后重新计算；发 取消计算 结束。"
        )

    def clear(self, scope: tuple[str, ...] | None = None):
        if scope is None:
            self._sessions.clear()
        else:
            self._sessions.pop(scope, None)

    def handle(self, scope: tuple[str, ...], text: str) -> str | None:
        self._prune()
        text = str(text or "").strip()
        parts = text.lstrip("/").split(maxsplit=1)
        requested = bool(parts and parts[0] in {"地堡计算", "地堡计算器"})
        if requested:
            argument = parts[1].strip() if len(parts) > 1 else ""
            if argument in {"帮助", "用法"}:
                return "发送 地堡计算 后发面板截图，直接按返回行号操作。\n发 查看计算 核对全部数字；也可按提示手动填数字。\n快捷：地堡计算 10 12 20 +2,*2 +3,-1\n取消计算：取消计算"
            if argument in {"取消", "退出"}:
                self.clear(scope)
                return "已取消地堡计算。"
            if argument and len(argument.split()) > 3:
                try:
                    answer = command_result(argument)
                except ValueError as exc:
                    return str(exc)
                self.clear(scope)
                return answer
            if len(self._sessions) >= 256 and scope not in self._sessions:
                self._sessions.popitem(last=False)
            self._sessions[scope] = {"at": self._clock(), "numbers": None, "rows": []}
            self._sessions.move_to_end(scope)
            if not argument:
                return "请发地堡运算面板截图，保留 INPUT 或未拨动开关时的底部数字。\n也可发 初始数 A目标 B目标，例如：10 12 20\n5分钟内有效，发送 取消计算 退出。"
            text = argument
        session = self._sessions.get(scope)
        if session is None:
            return None
        if text in {"取消计算", "退出计算"}:
            self.clear(scope)
            return "已取消地堡计算。"
        if text in {"重来", "重新计算"}:
            self._sessions[scope] = {"numbers": None, "rows": [], "at": self._clock()}
            return "请重新发面板截图，或发 初始数 A目标 B目标，例如：10 12 20"
        if session.get("image_token") is not None:
            return "正在识别截图，可发送 取消计算 退出，或重发截图。"
        if session.get("image"):
            if session["numbers"][0] is None and re.fullmatch(
                r"[+-]?\d+(?:\.\d+)?", text
            ):
                try:
                    _number(text)
                except ValueError as exc:
                    return str(exc)
                session["numbers"][0] = text
                session["at"] = self._clock()
                return self._image_reply(session)
            if text in {"确认", "确认计算", "计算", "完成"}:
                return self._image_reply(session, calculate=True)
            if text == "查看计算":
                return self._image_reply(session, details=True)
            try:
                if text.startswith("改初始 "):
                    value = text.split(maxsplit=1)[1].strip()
                    _number(value)
                    session["numbers"][0] = value
                elif text.startswith("改目标 "):
                    values = re.split(r"[,，\s]+", text.split(maxsplit=1)[1].strip())
                    if len(values) != 2:
                        raise ValueError("请发 改目标 A目标 B目标，例如 改目标 12 20。")
                    for value in values:
                        _number(value)
                    session["numbers"][1:] = values
                elif match := re.fullmatch(
                    r"改\s*第?\s*([1-8])行?\s*([ABab])?\s+(.+)", text
                ):
                    index, column, value = match.groups()
                    index = int(index) - 1
                    if index >= len(session["rows"]):
                        raise ValueError("该行不在识别结果中，请核对行号或重新发图。")
                    if column:
                        _operation(value)
                        session["rows"][index][column.lower()] = value.strip()
                    else:
                        rows = _chat_rows(value)
                        if len(rows) != 1:
                            raise ValueError("一次修改一行，例如 改3 +2 *2。")
                        session["rows"][index] = rows[0]
                else:
                    return "请发 确认 计算；要修改可发 改3 +2 *2、改初始 10、改目标 12 20。"
            except ValueError as exc:
                return str(exc)
            session["at"] = self._clock()
            return self._image_reply(session)
        if session.get("image") and text == "上一步":
            return "截图模式可直接修改对应格：改3A +2、改3 +2 *2、改初始 10、改目标 12 20。"
        if text == "上一步":
            if session["rows"]:
                session["rows"].pop()
                return f"已撤销一行。请发第 {len(session['rows']) + 1} 行 A、B 运算。"
            session["numbers"] = None
            return "请重新发 初始数 A目标 B目标，例如：10 12 20"
        if session["numbers"] is None:
            if not re.fullmatch(r"[+\-\d.,，\s]+", text):
                return "请填三个数字，例如：10 12 20" if requested else None
            cells = [cell for cell in re.split(r"[,，\s]+", text) if cell]
            try:
                if len(cells) != 3:
                    raise ValueError(
                        "请填三个数字：初始数 A目标 B目标，例如 10 12 20。"
                    )
                for cell in cells:
                    _number(cell)
            except ValueError as exc:
                return str(exc)
            session["numbers"] = cells
            session["at"] = self._clock()
            return "请发第1行 A、B 运算，例如：+2 *2\n可按屏幕顺序多行一起发；填完发送 计算，满8行自动算。"
        if text in {"计算", "完成"}:
            if not session["rows"]:
                return "请先发第1行 A、B 运算，例如：+2 *2"
        else:
            if not re.fullmatch(r"[+\-*/×÷−＋＊\d.,，;；\s]+", text):
                return None
            try:
                rows = _chat_rows(text)
            except ValueError as exc:
                return str(exc)
            if len(rows) + len(session["rows"]) > 8:
                return "最多8行；发送 上一步 撤销最后一行，或发送 重来。"
            session["rows"].extend(rows)
            session["at"] = self._clock()
            self._sessions.move_to_end(scope)
            if len(session["rows"]) < 8:
                return f"已记 {len(session['rows'])} 行。继续发下一行；填完发 计算。"
        initial, target_a, target_b = session["numbers"]
        argument = " ".join(
            [initial, target_a, target_b]
            + [row["a"] + "," + row["b"] for row in session["rows"]]
        )
        answer = command_result(argument)
        if "没有同时满足" in answer:
            return answer + "\n可发 上一步 撤销最后一行，或发 重来。"
        self.clear(scope)
        return answer

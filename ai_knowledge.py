"""Versioned SCUM references and independent, group-authored server notes."""

from __future__ import annotations

import re
from dataclasses import dataclass

try:
    from .ai_sources import validate_sources
except ImportError:
    from ai_sources import validate_sources

CHECKED_ON = "2026-11-30"
RELEASE_SOURCE = (
    "https://steamcommunity.com/games/513710/announcements/detail/508457312081412345"
)
KEYCARD_SOURCE = (
    "https://steamcommunity.com/games/513710/announcements/detail/675133527946166822"
)
NPC_SOURCE = (
    "https://steamcommunity.com/games/513710/announcements/detail/500593045099512738"
)
DOOR_SOURCE = (
    "https://steamcommunity.com/games/513710/announcements/detail/694277269707817996"
)
LATEST_SOURCE = (
    "https://steamcommunity.com/games/513710/announcements/detail/694278269818634936"
)


@dataclass(frozen=True)
class GameReference:
    title: str
    keywords: tuple[str, ...]
    content: str
    source: str = ""
    version: str = ""

    def render(self) -> str:
        note = f"\n\n{self.version}" if self.version else ""
        source = f"\n资料：{self.source}" if self.source else ""
        return (self.title + "\n" if self.title else "") + self.content + note + source


SCUM_REFERENCES = (
    GameReference(
        "SCUM 正式版：先区分地堡",
        (
            "秘密地堡",
            "secret bunker",
            "废弃地堡",
            "abandoned bunker",
        ),
        "1.0 已新增秘密地堡（Secret Bunker），官方说明它需要钥匙卡进入；同时减少了废弃地堡（Abandoned Bunker），后者定位为高风险、高收益的后期内容。两种地堡不能共用一套进入攻略。\n"
        "你说的如果明确是废弃地堡，请发地图格子、入口读卡器或门上的当前提示，以及服务器版本。我目前核对的正式版公告没有完整说明当前废弃地堡入场步骤，不能再套用 0.9 的读卡器算术、旧供电和固定激活流程。",
        RELEASE_SOURCE,
        "依据 1.0 正式版公告（2025-06-17）；核对至 2026-11-30，私服规则另行确认。",
    ),
    GameReference(
        "SCUM 正式版：钥匙卡有效期",
        (
            "钥匙卡",
            "绿卡",
            "蓝卡",
            "黄卡",
            "keycard",
        ),
        "2026-10-05 的 1.3.4.0 正式版更新把钥匙卡有效期统一为 24 小时，包括生成出来的钥匙卡。钥匙卡有效期不等于地堡开门后能停留的时间。\n"
        "该更新还修正了 #ListActiveAbandonedBunkers 显示激活或锁定后经过时间不正确的问题；这条管理员指令需要服务器管理权限。\n"
        "先核对卡片完整名称、卡面剩余时间和服务器版本；私服是否另改规则以服主配置为准，不再按旧版卡片来源套固定时长。",
        KEYCARD_SOURCE,
        "官方 1.3.4.0（2026-10-05）；核对至 2026-11-30。",
    ),
    GameReference(
        "SCUM 正式版：废弃地堡 NPC",
        ("敌人", "npc", "剃刀", "razor", "brenner", "怪物", "武器", "弓", "弩"),
        "1.2.0.0 正式更新说明，废弃地堡生成的这类 NPC 仅装备近战武器、弓或弩。该说明不是“地堡里只存在这些敌人”的完整清单，不能据此断言剃刀或其他威胁已移除。\n"
        "本服具体敌人数量、生成开关及刷新设置还要核对服务器配置，不能把旧攻略当成当前敌人分布。",
        NPC_SOURCE,
        "官方 1.2.0.0（2025-12-22）；核对至 2026-11-30。",
    ),
    GameReference(
        "SCUM 正式版：地堡门被挡住",
        (
            "门被挡",
            "空气墙",
            "卡门",
            "门口",
            "打不开",
            "进不去",
            "没电",
            "保险丝",
            "配电",
            "密码",
            "破解",
            "读卡器",
        ),
        "2026-11-11 的 1.3.6.0 更新修复了废弃地堡多处门口的隐形碰撞。门能打开却走不过去时，先确认客户端和服务器都已应用该修复；它与门禁、供电、密码错误是不同问题。\n"
        "请把地图格子和门上的准确提示发来。当前已核对的正式版资料不足以确认这道门的解法，不提供旧版保险丝、算术读卡器或磨损数字密码的固定步骤。",
        DOOR_SOURCE,
        "官方 1.3.6.0（2026-11-11）；核对至 2026-11-30。",
    ),
    GameReference(
        "SCUM 正式版版本核对",
        ("最新版本", "当前版本", "游戏版本"),
        "截至 2026-11-30 核对到的最新官方公告是 2026-11-23 的 1.3.6.3.180352。1.0 是正式版起点，并不代表当前游戏仍停留在 1.0。请同时确认你所玩服务器的实际版本。",
        LATEST_SOURCE,
        "核对日期：2026-11-30。后续更新需重新核对，不能视为实时版本查询。",
    ),
    GameReference(
        "读卡器面板计算",
        ("读卡器", "地堡计算", "运算面板", "算术", "计算器"),
        "如果当前门禁面板显示一个初始数、A/B 两个目标数和每行成对的运算，直接在群里发送 地堡计算 后发送面板截图，识别后回复 确认 即可计算；也可以按步骤手动填写。先发送初始数和两个目标数，再按屏幕顺序发送每行 A、B 运算，填完发送 计算，满8行自动计算。不需要打开网页。\n"
        "群内也可发送：地堡计算 10 12 20 +2,*2 +3,-1。这个例子是初始10，目标A=12、B=20，第1行两列是+2、*2，第2行是+3、-1；结果是只开第1行。实际使用要换成自己面板的值。\n"
        "如果面板是另一种密码锁，请先提供显示内容，不能把运算开关的结果用作通用门禁密码。",
        source="",
        version="按玩家输入的实际面板求解；计算器本身不假定地堡的开放时间、敌人或门禁版本。",
    ),
)

_QUESTION = re.compile(
    r"怎么|如何|攻略|教学|步骤|流程|机制|哪里|在哪|哪个|哪种|哪些|推荐|建议|多少|多久|区别|什么|为什么|能不能|可不可以|需要|进不去|打不开|没电|吗|么|是否|有没有|能否|会不会|要不要|最新版本|当前版本|游戏版本|[?？]|how\b|where\b",
    re.I,
)
_GAME = re.compile(
    r"scum|人渣|地堡|掩体|机甲|剃刀|brenner|razor|保险丝|读卡器|钥匙卡|绿卡|蓝卡|黄卡|配电|负二层|空投|开锁|造家|弹药|枪械|防弹|辐射区|核电站|商人|战壕|钓鱼|鱼竿|打猎|合成|木箱|急救|骨折|丧尸|技能|代谢|载具|子弹|建造|包扎|背包|修理|飞机",
    re.I,
)


def custom_references(notes: str) -> tuple[GameReference, ...]:
    if not notes.strip():
        return ()
    chunks = re.split(r"(?m)(?=^【[^】\n]+】)", notes.strip())
    result = []
    for chunk in chunks:
        if not chunk.strip():
            continue
        match = re.fullmatch(r"【([^】\n]{1,60})】\s*\n([\s\S]+)", chunk.strip())
        if not match:
            raise ValueError(
                "本服补充资料请按【主题】换行写内容；多条资料分别用【主题】开头。"
            )
        title, content = match.groups()
        keywords = tuple(
            word.strip() for word in re.split(r"[|、,，]", title) if word.strip()
        )
        if not keywords or len(content) > 2500:
            raise ValueError("每条本服资料的内容最多 2500 字，请缩短或拆分主题。")
        result.append(
            GameReference(
                title, keywords, content, source="", version="本群维护的服务器规则。"
            )
        )
    if len(result) > 30:
        raise ValueError("最多添加 30 条本服补充资料。")
    return tuple(result)


def scum_guide(prompt: str, settings: dict, role: str = "") -> GameReference | None:
    if not settings.get("game_knowledge_enabled", True):
        return None
    query = prompt.casefold().strip()
    is_question = bool(
        _QUESTION.search(query)
        or query in {word for ref in SCUM_REFERENCES for word in ref.keywords}
    )
    custom = custom_references(str(settings.get("knowledge_notes", "") or ""))
    # Explicit local topics take precedence over official references.
    for ref in sorted(
        custom, key=lambda item: max(map(len, item.keywords)), reverse=True
    ):
        if any(word.casefold() in query for word in ref.keywords) and (
            is_question or query in {word.casefold() for word in ref.keywords}
        ):
            return ref
    videos = validate_sources(settings.get("video_sources", []))
    for item in videos:
        keywords = [
            word.strip().casefold()
            for word in re.split(r"[|、,，]", item["topics"])
            if word.strip()
        ]
        if item["enabled"] and is_question and any(word in query for word in keywords):
            return GameReference(
                item["title"],
                tuple(keywords),
                item["notes"],
                item["url"],
                f"群管理员核对的视频要点；适用版本：{item['game_version']}；发布：{item['published_on'] or '未注明'}。",
            )
    game_context = bool(
        re.search(r"scum|人渣|地堡|abandoned bunker", query, re.I)
        or re.search(r"scum|人渣", role, re.I)
    )
    if re.fullmatch(
        r"你(?:是谁|是什么人|叫什么|叫什么名字|能做什么|可以做什么)[?？!！。\s]*", query
    ):
        return None
    if not game_context or not is_question:
        return None
    bunker_context = bool(
        re.search(r"地堡|bunker|剃刀|razor|brenner|保险丝|读卡器|配电", query, re.I)
    )
    matching = [
        ref
        for index, ref in enumerate(SCUM_REFERENCES)
        if any(word in query for word in ref.keywords)
        and (index not in {2, 3} or bunker_context)
    ]
    if matching:
        # Specific, verified topics take precedence over the bunker overview.
        return next(
            ref
            for index in (5, 4, 1, 2, 3, 0)
            if (ref := SCUM_REFERENCES[index]) in matching
        )
    if "地堡" in query or "bunker" in query:
        return GameReference(
            "先确认地堡类型",
            (),
            "你说的是普通地堡、废弃地堡，还是秘密地堡或研究设施？把地图格子、门上的提示和游戏版本发来，进入方式与门禁规则可能不同。",
            source="",
            version="",
        )
    if _GAME.search(query):
        return GameReference(
            "SCUM 玩法确认",
            (),
            "这项机制我还没有对应的已核对资料，不能把别的游戏玩法套过来。请补充游戏版本、物品/地点的完整名称和本服相关规则；也可以先查看游戏 TAB 菜单里的 Codex。服主可在网页 AI 回复里补充对应主题的本服说明。",
            source="",
            version="",
        )
    return None

"""Shared directory for the group sidebar and the feature overview."""

FEATURE_LABELS = {
    "stats": "签到设置",
    "sub_admin": "分群管理员",
    "timed_message": "定时任务",
    "entertainment": "娱乐总设置",
    "lottery": "抽奖设置",
    "message_cache": "消息缓存设置",
}

# Feature keys resolve against the live schema. Other entries name individual
# panels or subviews, which do not count as separate feature switches.
GROUP_SECTIONS = (
    ("群设置与指令", "settings", (
        "group_config", ("group-commands", "本群实际指令"),
        ("command-editor", "编辑指令名称"), ("clone-config", "复制配置"),
    )),
    ("成员与入群", "users", (
        ("member-management", "成员管理"), "sub_admin", "audit", "welcome",
    )),
    ("群安全与处置", "shield-check", (
        "keyword_filter", "recall", "mute", "kick", "blacklist", ("blacklist-data", "黑名单记录"),
    )),
    ("回复与自动化", "message-square", (
        "reply", "player_reply", "ai_reply", "timed_message", "text_to_image",
    )),
    ("SCUM 服务器", "plug", (
        "rcon", ("steam-binding", "SteamID 绑定设置"), ("steam-bindings", "SteamID 绑定列表"),
        "gift_stock", "bunker_calculator",
    )),
    ("签到与抽奖", "list", (
        "stats", ("signin-profiles", "签到方案"), ("signin-records", "签到记录"), ("stats-data", "签到数据"),
        "lottery", ("lottery-awards", "抽奖奖项"), ("lottery-campaigns", "抽奖活动"),
    )),
    ("互动游戏", "layout-dashboard", (
        "entertainment", ("entertainment-dice", "骰子"), ("entertainment-rps", "猜拳"),
        ("entertainment-random", "随机选择"), ("entertainment-coin", "抛硬币"),
    )),
    ("影音与日常", "music", (
        ("entertainment-music", "点歌"), ("entertainment-video", "视频搜索"),
        ("entertainment-like", "QQ 点赞"), ("entertainment-fortune", "今日运势"),
        ("entertainment-luck", "幸运数字"), ("entertainment-answer", "答案之书"),
        ("entertainment-time", "当前时间"),
    )),
    ("消息与记录", "history", (
        ("group-message-history", "聊天记录"), "message_cache",
        ("console-log", "群消息收发"), ("runtime-data", "群管运行记录"),
    )),
)


def group_navigation(features, can_view_console=False, clone_sources=(), *, global_only=False):
    remaining = {item["spec"].key: item for item in features}
    entertainment = remaining.get("entertainment")
    stats = remaining.get("stats")
    sections = []
    for title, icon, keys in GROUP_SECTIONS:
        entries = []
        for key in keys:
            if isinstance(key, str):
                item = remaining.pop(key, None)
                if item:
                    entries.append(("feature-" + key, FEATURE_LABELS.get(key, item["spec"].label), item))
                continue
            if global_only:
                continue
            target, label = key
            if target == "console-log" and not can_view_console:
                continue
            if target == "clone-config" and not clone_sources:
                continue
            if target.startswith("entertainment-") and not entertainment:
                continue
            if target in {"steam-binding", "steam-bindings", "signin-profiles", "signin-records", "stats-data"} and not stats:
                continue
            entries.append((target, label, None))
        if entries:
            sections.append((title, icon, entries))
    if remaining:
        sections.append(("其他功能", "settings", [
            ("feature-" + key, item["spec"].label, item) for key, item in remaining.items()
        ]))
    return sections

"""Shared, three-domain directory for group and global configuration pages."""

FEATURE_LABELS = {
    "stats": "本地签到设置",
    "sub_admin": "分群管理员",
    "timed_message": "定时任务",
    "entertainment": "娱乐总设置",
    "lottery": "抽奖设置",
    "message_cache": "消息缓存设置",
}

# Each domain contains sections, and each section contains feature switches or
# group-only panels. Keep this as the single source for both the sidebar and
# the searchable feature directory.
GROUP_DOMAINS = (
    (
        "group-management", "群管功能", "shield-check", (
            ("基础设置与指令", (
                "group_config", ("group-commands", "本群实际指令"),
                ("command-editor", "编辑指令名称"), ("clone-config", "复制配置"),
            )),
            ("成员与入群", (
                ("member-management", "成员管理"), "sub_admin", "audit", "welcome",
            )),
            ("安全与处置", (
                "keyword_filter", "recall", "mute", "kick", "blacklist",
                ("blacklist-data", "黑名单记录"),
            )),
            ("回复与自动化", (
                "reply", "player_reply", "ai_reply", "timed_message", "text_to_image",
            )),
            ("签到与积分", (
                "stats", ("signin-profiles", "签到方案"),
                ("signin-records", "签到记录"), ("stats-data", "签到数据"),
            )),
            ("群消息与记录", (
                ("group-message-history", "聊天记录"), "message_cache",
                ("console-log", "群消息收发"), ("runtime-data", "群管运行记录"),
            )),
        ),
    ),
    (
        "rcon-data", "RCON 数据", "plug", (
            ("服务器连接", ("rcon", ("rcon-commands", "游戏与绑定指令"), ("rcon-permissions", "发放与查单权限"), "bunker_calculator")),
            ("玩家与绑定", (
                ("steam-binding", "SteamID 绑定设置"),
                ("steam-bindings", "SteamID 绑定列表"),
            )),
            ("游戏奖励", (("rcon-signin", "游戏签到设置"), ("rcon-signin-records", "游戏签到记录"), ("rcon-draw", "抽奖"), "gift_stock")),
            ("操作与异常日志", (("rcon-logs", "RCON 与 SteamID 日志"),)),
        ),
    ),
    (
        "entertainment", "娱乐功能", "music", (
            ("互动游戏", (
                "entertainment", ("entertainment-dice", "骰子"),
                ("entertainment-rps", "猜拳"), ("entertainment-random", "随机选择"),
                ("entertainment-coin", "抛硬币"),
            )),
            ("抽奖活动", (
                "lottery", ("lottery-awards", "抽奖奖项"),
                ("lottery-campaigns", "抽奖活动"),
            )),
            ("影音与日常", (
                ("entertainment-music", "点歌"), ("entertainment-video", "视频搜索"),
                ("entertainment-like", "QQ 点赞"), ("entertainment-fortune", "今日运势"),
                ("entertainment-luck", "幸运数字"), ("entertainment-answer", "答案之书"),
                ("entertainment-time", "当前时间"),
            )),
        ),
    ),
)


def group_navigation(features, can_view_console=False, clone_sources=(), *, global_only=False):
    remaining = {item["spec"].key: item for item in features}
    entertainment = remaining.get("entertainment")
    stats = remaining.get("stats")
    rcon = remaining.get("rcon")
    domains = []
    for domain_key, title, icon, sections in GROUP_DOMAINS:
        visible_sections = []
        for section_title, keys in sections:
            entries = []
            for key in keys:
                if isinstance(key, str):
                    item = remaining.pop(key, None)
                    if item:
                        entries.append(("feature-" + key, FEATURE_LABELS.get(key, item["spec"].label), item))
                    continue
                if global_only:
                    if key[0] == "steam-binding" and stats:
                        entries.append((*key, stats))
                    continue
                target, label = key
                if target in {"rcon-commands", "rcon-permissions"} and not rcon:
                    continue
                if target.startswith(("rcon-signin", "rcon-draw")) and not (stats if target.endswith("records") else rcon):
                    continue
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
                visible_sections.append((section_title, entries))
        if visible_sections:
            domains.append((domain_key, title, icon, visible_sections))
    if remaining:
        domains.append(("other", "其他群管功能", "settings", [
            ("其他功能", [
                ("feature-" + key, item["spec"].label, item)
                for key, item in remaining.items()
            ])
        ]))
    return domains

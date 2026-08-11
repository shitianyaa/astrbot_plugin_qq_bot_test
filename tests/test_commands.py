"""端到端检查：用假 event 跑完整指令，验证最终发出的请求体。

不联网，所有网络调用落到 FakeHttp 上。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_bot_test.main import QQBotTestPlugin  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        failures.append(name)
        print(f"  FAIL  {name} {detail}")


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    async def request(self, route, json=None):
        self.calls.append((route.method, route.url, json or {}))
        return {"id": "MSGID_FAKE"}


class FakeBot:
    def __init__(self) -> None:
        self.api = SimpleNamespace(_http=FakeHttp())
        self.intents = 1107296256


class FakePlatform:
    def __init__(self, name: str, pid: str, bot: FakeBot) -> None:
        self._meta = SimpleNamespace(name=name, id=pid, description="")
        self.client = bot

    def meta(self):
        return self._meta


class FakeContext:
    def __init__(self, platforms: list[FakePlatform]) -> None:
        self.platform_manager = SimpleNamespace(platform_insts=platforms)

    def get_platform_inst(self, platform_id: str):
        for p in self.platform_manager.platform_insts:
            if p.meta().id == platform_id:
                return p
        return None


class FakeEvent:
    def __init__(self, *, group_id: str = "", platform: str = "qq_official") -> None:
        self._group = group_id
        self._platform = platform
        self.message_obj = SimpleNamespace(message_id="ROBOT1.0_SRCMSG")
        self.unified_msg_origin = f"{platform}:GroupMessage:{group_id or 'U1'}"
        self.stopped = False
        self.results: list[str] = []

    def stop_event(self) -> None:
        self.stopped = True

    def get_platform_name(self) -> str:
        return self._platform

    def get_platform_id(self) -> str:
        return "pid-1"

    def get_group_id(self) -> str:
        return self._group

    def get_sender_id(self) -> str:
        return "USER_OPENID_1"

    def get_message_type(self):
        return "GroupMessage" if self._group else "FriendMessage"

    def plain_result(self, text: str):
        self.results.append(text)
        return text


async def drain(agen) -> None:
    async for _ in agen:
        pass


def make_plugin(platform_name: str = "qq_official"):
    bot = FakeBot()
    platform = FakePlatform(platform_name, "pid-1", bot)
    plugin = QQBotTestPlugin(FakeContext([platform]), config=None)
    return plugin, bot


async def main() -> None:
    # ---------- 群聊 /qqbtn ----------
    print("\n[1] 群聊 /qqbtn 发出的请求体")
    plugin, bot = make_plugin()
    event = FakeEvent(group_id="GROUP_OPENID_1")
    await drain(plugin.cmd_buttons(event))

    check(
        "发出了一次请求", len(bot.api._http.calls) == 1, str(len(bot.api._http.calls))
    )
    method, url, payload = bot.api._http.calls[0]
    print(json.dumps(payload, ensure_ascii=False, indent=2))

    check("走群聊接口", url.endswith("/v2/groups/GROUP_OPENID_1/messages"), url)
    check("msg_type=2", payload["msg_type"] == 2)
    check("带 markdown", "content" in payload.get("markdown", {}))
    check("markdown 与 content 不共存", "content" not in payload)
    check("带 msg_id 作被动回复", payload["msg_id"] == "ROBOT1.0_SRCMSG")
    check("群聊未强塞 msg_seq", "msg_seq" not in payload)

    rows = payload["keyboard"]["content"]["rows"]
    check("两行按钮", len(rows) == 2)
    kinds = [b["action"]["type"] for r in rows for b in r["buttons"]]
    check("含回调/指令/跳转三类", sorted(kinds) == [0, 1, 2], str(kinds))
    labels = [b["render_data"]["label"] for r in rows for b in r["buttons"]]
    check("按钮文字均不超 10 字符", all(len(x) <= 10 for x in labels), str(labels))
    ids = [b["id"] for r in rows for b in r["buttons"]]
    check("按钮 id 唯一", len(ids) == len(set(ids)), str(ids))
    cmd_btn = next(b for r in rows for b in r["buttons"] if b["action"]["type"] == 2)
    check("群聊指令按钮 enter=False", cmd_btn["action"]["enter"] is False)
    check("未产生回复文本（成功时不提示）", event.results == [], str(event.results))
    check("事件已 stop", event.stopped is True)

    # ---------- 单聊 /qqbtn ----------
    print("\n[2] 单聊 /qqbtn")
    plugin, bot = make_plugin()
    event = FakeEvent(group_id="")
    await drain(plugin.cmd_buttons(event))
    _, url, payload = bot.api._http.calls[0]
    check("走单聊接口", url.endswith("/v2/users/USER_OPENID_1/messages"), url)
    check("单聊补了 msg_seq", payload.get("msg_seq") == 1)
    rows = payload["keyboard"]["content"]["rows"]
    cmd_btn = next(b for r in rows for b in r["buttons"] if b["action"]["type"] == 2)
    check("单聊指令按钮 enter=True", cmd_btn["action"]["enter"] is True)

    # ---------- /qqmd ----------
    print("\n[3] /qqmd")
    plugin, bot = make_plugin()
    event = FakeEvent(group_id="G1")
    await drain(plugin.cmd_markdown(event))
    _, _, payload = bot.api._http.calls[0]
    check("msg_type=2", payload["msg_type"] == 2)
    check("无 keyboard", "keyboard" not in payload)
    md = payload["markdown"]["content"]
    for token in ("# ", "## ", "**", "- ", "1. ", "> ", "***", "]("):
        check(f"markdown 含 {token!r}", token in md)

    # ---------- /qqesc ----------
    print("\n[4] /qqesc")
    plugin, bot = make_plugin()
    event = FakeEvent(group_id="G1")
    await drain(plugin.cmd_escape(event))
    _, _, payload = bot.api._http.calls[0]
    check("msg_type=2", payload["msg_type"] == 2)
    check("markdown 与 content 不共存", "content" not in payload)
    md = payload["markdown"]["content"]
    # 转义组与未转义组必须同时在场，否则真机上没有比对基准。
    check("含转义写法 \\*", "\\*星号\\*" in md)
    check("含未转义对照 *", "*星号*" in md.replace("\\*星号\\*", ""))
    check("含行首转义 \\#", "\\# 井号" in md)
    check("含缩进转义标记", "    \\- 缩进减号" in md)
    check("含尖括号自动链接", "<https://www.qq.com>" in md)
    check("含方括号候选组", "全角括号 ［方括号］" in md)
    check("方括号候选各写法齐全", md.count("方括号") >= 5, str(md.count("方括号")))
    check("含判读说明", "转义生效" in md)

    # ---------- /qqtex ----------
    print("\n[5] /qqtex")
    plugin, bot = make_plugin()
    event = FakeEvent(group_id="G1")
    await drain(plugin.cmd_latex(event))
    _, _, payload = bot.api._http.calls[0]
    check("msg_type=2", payload["msg_type"] == 2)
    check("markdown 与 content 不共存", "content" not in payload)
    md = payload["markdown"]["content"]
    # 转义组与裸括号对照组必须同时在场，否则真机上没有比对基准。
    check("含转义圆括号", "转义 \\(圆括号\\)" in md)
    check("含裸括号对照", "对照 (圆括号)" in md)
    check("含双美元分隔符", "$$双美元$$" in md)
    check("含单美元分隔符", "$单美元$" in md)
    check("含 environment 分隔符", "\\begin{equation}" in md)
    check("含已知生效的正控组", "\\[方括号\\]" in md)

    # ---------- /qqbtnstyle ----------
    print("\n[6] /qqbtnstyle")
    plugin, bot = make_plugin()
    event = FakeEvent(group_id="G1")
    await drain(plugin.cmd_button_styles(event))
    _, _, payload = bot.api._http.calls[0]
    rows = payload["keyboard"]["content"]["rows"]
    styles = [b["render_data"]["style"] for b in rows[0]["buttons"]]
    check("四种 style 齐全", sorted(styles) == [0, 1, 2, 3], str(styles))
    perms = [b["action"]["permission"] for b in rows[1]["buttons"]]
    check("含指定用户权限", {"type": 0, "specify_user_ids": ["USER_OPENID_1"]} in perms)
    check("含管理员权限", {"type": 1} in perms)

    # ---------- 非官方平台守卫 ----------
    print("\n[7] 非官方平台")
    plugin, bot = make_plugin(platform_name="aiocqhttp")
    event = FakeEvent(group_id="G1", platform="aiocqhttp")
    await drain(plugin.cmd_buttons(event))
    check("未发起任何请求", bot.api._http.calls == [])
    check("给出了提示", any("仅支持" in r for r in event.results), str(event.results))

    # ---------- 互动回调链路 ----------
    print("\n[8] 按钮点击 -> ack -> event_id 回复")
    plugin, bot = make_plugin()
    acks: list[tuple[str, int]] = []

    async def fake_ack(interaction_id: str, code: int):
        acks.append((interaction_id, code))
        return {}

    bot.api.on_interaction_result = fake_ack
    plugin._install_bridges()
    check("handler 已挂载", callable(bot.on_interaction_create))

    interaction = SimpleNamespace(
        id="INTER_ID_1",
        event_id="OUTER_EVT_1",
        type=11,
        scene="group",
        chat_type=1,
        group_openid="GROUP_OPENID_1",
        group_member_openid="MEMBER_1",
        user_openid=None,
        data=SimpleNamespace(
            type=11,
            resolved=SimpleNamespace(
                button_id="btn_callback", button_data="qqtest:callback"
            ),
        ),
    )
    await bot.on_interaction_create(interaction)

    check("已回应互动", acks == [("INTER_ID_1", 0)], str(acks))
    check("回应用的是 d.id 而非外层 id", acks and acks[0][0] == "INTER_ID_1")
    check(
        "回复了一条消息", len(bot.api._http.calls) == 1, str(len(bot.api._http.calls))
    )
    _, url, payload = bot.api._http.calls[0]
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    check("回复走群聊接口", url.endswith("/v2/groups/GROUP_OPENID_1/messages"), url)
    check("回复用 event_id 而非 msg_id", payload.get("event_id") == "OUTER_EVT_1")
    check("回复不带 msg_id", "msg_id" not in payload)
    check("回复为纯文本", payload["msg_type"] == 0)
    check("回显了 button_data", "qqtest:callback" in payload["content"])
    check("记录了最近互动", plugin.last_interaction is not None)

    # ---------- /qqinter 状态面板 ----------
    print("\n[9] /qqinter")
    ev = FakeEvent(group_id="G1")
    await drain(plugin.cmd_interaction_status(ev))
    check("有输出", bool(ev.results))
    status = ev.results[0] if ev.results else ""
    print(status)
    check("列出了官方平台", "qq_official" in status)
    check("显示 handler 已挂载", "已挂载" in status)
    check("显示 intent 已开", "intent=开" in status, status)
    check("提示需重启适配器", "需重启适配器" in status)
    check("回显了最近点击的按钮", "btn_callback" in status)

    # 未收到任何互动时的分支
    plugin2, bot2 = make_plugin()
    plugin2._install_bridges()
    ev2 = FakeEvent(group_id="G1")
    await drain(plugin2.cmd_interaction_status(ev2))
    check(
        "无互动时给出引导",
        "尚未收到互动事件" in (ev2.results[0] if ev2.results else ""),
    )
    plugin2.bridge.uninstall_all()

    plugin.bridge.uninstall_all()


asyncio.run(main())

print()
if failures:
    print(f"FAILED: {len(failures)} 项")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("ALL PASSED")

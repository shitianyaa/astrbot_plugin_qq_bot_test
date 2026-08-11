"""离线验证 payload 结构与互动桥接逻辑，不联网。

对照文档：
- references/messages/autogen_api_v2_groups_group_openid_messages.post.md
- references/events/autogen_event_interaction_create.md
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_bot_test import qq_api  # noqa: E402
from astrbot_plugin_qq_bot_test.interaction_bridge import (  # noqa: E402
    INTERACTION_INTENT_BIT,
    InteractionBridge,
    InteractionInfo,
    ensure_interaction_intent,
)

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
        return {"id": "MSGID_FAKE", "timestamp": "2026-08-11T00:00:00+08:00"}


class FakeApi:
    def __init__(self) -> None:
        self._http = FakeHttp()
        self.acks: list[tuple[str, int]] = []

    async def on_interaction_result(self, interaction_id: str, code: int):
        self.acks.append((interaction_id, code))
        return {}


class FakeBot:
    def __init__(self, intents: int = 0) -> None:
        self.api = FakeApi()
        self.intents = intents


# ---------- 1. 按钮结构对照文档 ----------
print("\n[1] Button / Keyboard 结构")

btn = qq_api.button(
    "btn_signin",
    "签到",
    action_type=qq_api.ACTION_COMMAND,
    data="/签到",
    enter=True,
    style=qq_api.STYLE_BLUE,
)
check("button.id", btn["id"] == "btn_signin")
check("render_data.label", btn["render_data"]["label"] == "签到")
check("render_data.style=1", btn["render_data"]["style"] == 1)
check("action.type=2 指令按钮", btn["action"]["type"] == 2)
check("action.data", btn["action"]["data"] == "/签到")
check("action.enter", btn["action"]["enter"] is True)
check("permission.type=2 所有人", btn["action"]["permission"]["type"] == 2)
check(
    "未传 visited_label 时不出现该键",
    "visited_label" not in btn["render_data"],
)
check("未传 reply 时不出现该键", "reply" not in btn["action"])

spec = qq_api.button(
    "b", "限定", permission_type=qq_api.PERM_SPECIFY_USER, specify_user_ids=["U1"]
)
check(
    "指定用户权限带 specify_user_ids",
    spec["action"]["permission"] == {"type": 0, "specify_user_ids": ["U1"]},
)
check(
    "非指定用户权限不带 specify_user_ids",
    "specify_user_ids" not in btn["action"]["permission"],
)

kb = qq_api.keyboard([btn], [spec])
check("keyboard 两行", len(kb["content"]["rows"]) == 2)
check("行内 buttons 结构", kb["content"]["rows"][0]["buttons"][0] is btn)
check("keyboard 不含模板 id", "id" not in kb)

# ---------- 2. 消息 payload 对照文档示例 ----------
print("\n[2] 消息 payload")

payload = qq_api.build_message_payload(
    msg_type=qq_api.MSG_TYPE_MARKDOWN,
    markdown={"content": "## 每日签到"},
    kb=kb,
    msg_id="ROBOT1.0_xxx",
    msg_seq=1,
)
check("msg_type=2", payload["msg_type"] == 2)
check("markdown.content", payload["markdown"]["content"] == "## 每日签到")
check("keyboard 存在", "keyboard" in payload)
check("msg_id 存在", payload["msg_id"] == "ROBOT1.0_xxx")
check("msg_seq 存在", payload["msg_seq"] == 1)
check("markdown 模式下不带 content 字段", "content" not in payload)
check(
    "payload 键集合与文档一致",
    set(payload) == {"msg_type", "markdown", "keyboard", "msg_id", "msg_seq"},
    str(sorted(payload)),
)

text_payload = qq_api.build_message_payload(
    msg_type=qq_api.MSG_TYPE_TEXT, content="hi", event_id="EVT_1"
)
check("文本消息带 content", text_payload["content"] == "hi")
check("event_id 生效", text_payload["event_id"] == "EVT_1")
check("未传 msg_id 时不出现该键", "msg_id" not in text_payload)

both = qq_api.build_message_payload(msg_type=0, content="x", msg_id="M1", event_id="E1")
check("msg_id 与 event_id 互斥，优先 msg_id", "event_id" not in both)

empty = qq_api.build_message_payload(msg_type=0)
check("空字段全部省略", set(empty) == {"msg_type"}, str(sorted(empty)))

# ---------- 3. 发送路由 ----------
print("\n[3] 发送路由")


async def route_checks() -> None:
    bot = FakeBot()
    await qq_api.send_raw_message(bot, payload={"msg_type": 0}, group_openid="G1")
    method, url, _ = bot.api._http.calls[-1]
    check("群聊走 POST", method == "POST")
    check("群聊路由", url.endswith("/v2/groups/G1/messages"), url)

    await qq_api.send_raw_message(bot, payload={"msg_type": 0}, user_openid="U1")
    _, url, _ = bot.api._http.calls[-1]
    check("单聊路由", url.endswith("/v2/users/U1/messages"), url)

    try:
        await qq_api.send_raw_message(bot, payload={})
    except ValueError:
        check("两个 openid 都缺时报错", True)
    else:
        check("两个 openid 都缺时报错", False)

    await qq_api.ack_interaction(bot, "INTER_1", qq_api.INTERACTION_OK)
    check(
        "ack 调用 botpy 官方方法", bot.api.acks == [("INTER_1", 0)], str(bot.api.acks)
    )


asyncio.run(route_checks())

# ---------- 4. 互动事件解析 ----------
print("\n[4] 互动事件解析")

# 结构照抄文档示例2（群聊按钮点击）
fake_interaction = SimpleNamespace(
    id="06915133-7aef-46ed-94f7-c50939e285ae",
    event_id="OUTER_EVENT_ID",
    type=11,
    scene="group",
    chat_type=1,
    group_openid="B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4E5",
    group_member_openid="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
    user_openid=None,
    data=SimpleNamespace(
        type=11,
        resolved=SimpleNamespace(
            button_id="btn_callback", button_data="qqtest:callback"
        ),
    ),
)
info = InteractionInfo(fake_interaction)
check("interaction_id 取 d.id", info.interaction_id == fake_interaction.id)
check("event_id 取外层 id", info.event_id == "OUTER_EVENT_ID")
check("button_id", info.button_id == "btn_callback")
check("button_data", info.button_data == "qqtest:callback")
check("group_openid", info.group_openid == fake_interaction.group_openid)
check("type=11 需要回应", info.needs_ack is True)

check(
    "type=12 需要回应",
    InteractionInfo(SimpleNamespace(type=12, data=None)).needs_ack is True,
)
for t in (13, 14, 15, 16, 18, 19):
    check(
        f"type={t} 无需回应",
        InteractionInfo(SimpleNamespace(type=t, data=None)).needs_ack is False,
    )

# ---------- 5. 桥接安装/还原 ----------
print("\n[5] 互动桥接")


async def bridge_checks() -> None:
    received: list[InteractionInfo] = []

    async def handler(i: InteractionInfo) -> None:
        received.append(i)

    bot = FakeBot()
    bridge = InteractionBridge(handler)

    check("原本没有 handler", not hasattr(bot, "on_interaction_create"))
    check("首次安装返回 True", bridge.install(bot) is True)
    check("已挂载 handler", callable(bot.on_interaction_create))
    check("重复安装返回 False", bridge.install(bot) is False)

    await bot.on_interaction_create(fake_interaction)
    check("回调收到事件", len(received) == 1)
    check("回调解析正确", received and received[0].button_id == "btn_callback")

    bridge.uninstall_all()
    check("卸载后属性移除", "on_interaction_create" not in bot.__dict__)

    # handler 抛异常不能冒泡到 botpy
    async def boom(i: InteractionInfo) -> None:
        raise RuntimeError("boom")

    bot2 = FakeBot()
    b2 = InteractionBridge(boom)
    b2.install(bot2)
    try:
        await bot2.on_interaction_create(fake_interaction)
    except Exception as e:
        check("handler 异常被吞掉", False, repr(e))
    else:
        check("handler 异常被吞掉", True)
    b2.uninstall_all()


asyncio.run(bridge_checks())

# ---------- 6. intent 补位 ----------
print("\n[6] WS intent 补位")

base = 1107296256  # AstrBot 实际使用的 intents 值
bot_ws = FakeBot(intents=base)
check("补位前未开 interaction", not (base & INTERACTION_INTENT_BIT))
check("首次补位返回 True", ensure_interaction_intent(bot_ws) is True)
check("补位后 bit 已置", bool(bot_ws.intents & INTERACTION_INTENT_BIT))
check("其余 bit 不变", bot_ws.intents & base == base)
check("重复补位返回 False", ensure_interaction_intent(bot_ws) is False)
check(
    "intents 非 int 时安全返回",
    ensure_interaction_intent(FakeBot(intents=None)) is False,
)  # type: ignore[arg-type]

print()
if failures:
    print(f"FAILED: {len(failures)} 项")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("ALL PASSED")

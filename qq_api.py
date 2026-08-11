"""QQ 官方 API 协议层封装。

只做两件事：按文档拼 payload、走 botpy 的 http 通道发出去。
不依赖 AstrBot 的 MessageChain，便于单独测试。

字段依据官方文档：
- 发送消息 POST /v2/{users|groups}/{openid}/messages
- 互动响应 PUT /interactions/{interaction_id}
"""

from __future__ import annotations

from typing import Any

from botpy.http import Route

# msg_type（发送时）
MSG_TYPE_TEXT = 0
MSG_TYPE_MARKDOWN = 2
MSG_TYPE_MEDIA = 7

# Action.type：按钮点击行为
ACTION_LINK = 0  # 跳转按钮：http 或小程序
ACTION_CALLBACK = 1  # 回调按钮：触发 INTERACTION_CREATE
ACTION_COMMAND = 2  # 指令按钮：在输入框插入 @bot data

# RenderData.style
STYLE_GREY = 0
STYLE_BLUE = 1
STYLE_WHITE_TEXT = 2
STYLE_BLUE_FILL = 3

# Permission.type
PERM_SPECIFY_USER = 0
PERM_ADMIN = 1
PERM_EVERYONE = 2

# PUT /interactions/{id} 的 code
INTERACTION_OK = 0
INTERACTION_FAILED = 1
INTERACTION_BUSY = 2
INTERACTION_DUPLICATE = 3
INTERACTION_NO_PERMISSION = 4
INTERACTION_ADMIN_ONLY = 5

# 需要 PUT 回应的互动类型，其余类型回应也不报错但没必要
INTERACTION_TYPE_INLINE_KEYBOARD = 11
INTERACTION_TYPE_CALLBACK_COMMAND = 12
INTERACTION_TYPES_NEED_ACK = (
    INTERACTION_TYPE_INLINE_KEYBOARD,
    INTERACTION_TYPE_CALLBACK_COMMAND,
)


def button(
    button_id: str,
    label: str,
    *,
    action_type: int = ACTION_CALLBACK,
    data: str = "",
    visited_label: str | None = None,
    style: int = STYLE_BLUE,
    permission_type: int = PERM_EVERYONE,
    specify_user_ids: list[str] | None = None,
    enter: bool | None = None,
    reply: bool | None = None,
    unsupport_tips: str | None = None,
) -> dict[str, Any]:
    """构造单个 Button。

    label 最多 10 字符（文档 RenderData.label）；
    data 在 action_type=1/2 时必填，type=0 时为跳转 URL。
    """
    render_data: dict[str, Any] = {"label": label, "style": style}
    if visited_label is not None:
        render_data["visited_label"] = visited_label

    permission: dict[str, Any] = {"type": permission_type}
    if permission_type == PERM_SPECIFY_USER:
        permission["specify_user_ids"] = specify_user_ids or []

    action: dict[str, Any] = {
        "type": action_type,
        "permission": permission,
        "data": data,
    }
    # enter / reply 仅指令按钮有效，不传则用平台默认 false
    if enter is not None:
        action["enter"] = enter
    if reply is not None:
        action["reply"] = reply
    if unsupport_tips is not None:
        action["unsupport_tips"] = unsupport_tips

    return {"id": button_id, "render_data": render_data, "action": action}


def keyboard(*rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把若干行按钮组成自定义 keyboard（与模板 keyboard.id 互斥）。"""
    return {"content": {"rows": [{"buttons": buttons} for buttons in rows]}}


def build_message_payload(
    *,
    msg_type: int,
    content: str | None = None,
    markdown: dict[str, Any] | None = None,
    kb: dict[str, Any] | None = None,
    msg_id: str | None = None,
    event_id: str | None = None,
    msg_seq: int | None = None,
) -> dict[str, Any]:
    """按文档拼装消息请求体，省略所有空字段。

    markdown 与 content 互斥：传了 markdown 后 content 必须为空。
    msg_id 与 event_id 二选一，都不传则为主动消息（占用频控额度）。
    """
    payload: dict[str, Any] = {"msg_type": msg_type}

    if markdown is not None:
        payload["markdown"] = markdown
    elif content is not None:
        payload["content"] = content

    if kb is not None:
        payload["keyboard"] = kb
    if msg_id is not None:
        payload["msg_id"] = msg_id
    elif event_id is not None:
        payload["event_id"] = event_id
    if msg_seq is not None:
        payload["msg_seq"] = msg_seq

    return payload


async def send_raw_message(
    bot: Any,
    *,
    payload: dict[str, Any],
    group_openid: str | None = None,
    user_openid: str | None = None,
) -> Any:
    """直接调 v2 发送接口，绕过 AstrBot 的消息链转换。

    走 botpy 的 _http.request 是因为 AstrBot 适配器不暴露 keyboard 参数。
    """
    if group_openid:
        route = Route(
            "POST", "/v2/groups/{group_openid}/messages", group_openid=group_openid
        )
    elif user_openid:
        route = Route("POST", "/v2/users/{openid}/messages", openid=user_openid)
    else:
        raise ValueError("需要 group_openid 或 user_openid 之一")

    return await bot.api._http.request(route, json=payload)


async def ack_interaction(
    bot: Any, interaction_id: str, code: int = INTERACTION_OK
) -> Any:
    """回应互动事件，指令回调场景需在 3 秒内完成。

    同一 interaction_id 只能回应一次，超时后失效。
    botpy 的 on_interaction_result 名字像事件回调，实际就是 PUT /interactions/{id}。
    """
    return await bot.api.on_interaction_result(interaction_id, code)

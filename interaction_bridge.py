"""接管 INTERACTION_CREATE 事件。

背景：AstrBot 的两个官方适配器都不处理互动事件。
- qq_official（WS）：Intents 未开 interaction 位（1<<26），网关根本不推送
- qq_official_webhook：intent 由平台后台配置，但 botpy 的 ws_dispatch 找不到
  Client.on_interaction_create 就只打一条 debug 日志丢弃

所以这里在运行时给 botpy Client 实例挂上 on_interaction_create，
让按钮回调能进到插件里。WS 模式还需要补开 intent 位并重连才会收到事件。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from astrbot.api import logger

from .qq_api import INTERACTION_TYPES_NEED_ACK, INTERACTION_OK, ack_interaction

LOG_PREFIX = "[QQBotTest]"

# botpy Intents 的互动事件位，见 botpy/flags.py 的 interaction 属性
INTERACTION_INTENT_BIT = 1 << 26

InteractionHandler = Callable[["InteractionInfo"], Awaitable[None]]


class InteractionInfo:
    """从 botpy Interaction 对象里取出常用字段。

    botpy 的 Interaction 只解析了 button_id/button_data/message_id/user_id/
    feature_id 五个 resolved 字段，其余（feedback_opt、authorize_data 等）
    需要时再从 raw 上取。
    """

    __slots__ = (
        "raw",
        "interaction_id",
        "event_id",
        "type",
        "scene",
        "chat_type",
        "button_id",
        "button_data",
        "user_openid",
        "group_openid",
        "group_member_openid",
    )

    def __init__(self, interaction: Any) -> None:
        self.raw = interaction
        self.interaction_id: str | None = getattr(interaction, "id", None)
        # botpy 把外层 payload.id 存进 event_id，用于被动消息的 event_id 字段；
        # interaction_id（d.id）才是 PUT /interactions/{id} 的路径参数
        self.event_id: str | None = getattr(interaction, "event_id", None)
        self.type: int | None = getattr(interaction, "type", None)
        self.scene: str | None = getattr(interaction, "scene", None)
        self.chat_type: int | None = getattr(interaction, "chat_type", None)
        self.user_openid: str | None = getattr(interaction, "user_openid", None)
        self.group_openid: str | None = getattr(interaction, "group_openid", None)
        self.group_member_openid: str | None = getattr(
            interaction, "group_member_openid", None
        )

        resolved = getattr(getattr(interaction, "data", None), "resolved", None)
        self.button_id: str | None = getattr(resolved, "button_id", None)
        self.button_data: str | None = getattr(resolved, "button_data", None)

    @property
    def needs_ack(self) -> bool:
        """仅 type=11（消息按钮）和 12（快捷菜单）需要 PUT 回应。"""
        return self.type in INTERACTION_TYPES_NEED_ACK

    def describe(self) -> str:
        return (
            f"interaction_id={self.interaction_id} type={self.type} "
            f"scene={self.scene} button_id={self.button_id} "
            f"button_data={self.button_data}"
        )


class InteractionBridge:
    """把 botpy 的互动事件桥接到插件回调。

    同一个 botpy Client 可能被多个插件实例共享，所以 install 时保存原
    handler，terminate 时还原，避免热重载后留下悬挂引用。
    """

    _ATTR = "_qqbottest_bridge"

    def __init__(self, handler: InteractionHandler) -> None:
        self.handler = handler
        self._installed: list[tuple[Any, Any]] = []

    def install(self, bot: Any) -> bool:
        """给 botpy Client 实例挂 on_interaction_create。

        返回 True 表示本次安装成功，False 表示已被本插件安装过。
        """
        if getattr(bot, self._ATTR, None) is self:
            return False

        previous = getattr(bot, "on_interaction_create", None)
        # 只保存不属于任何 bridge 的原始 handler，避免重复安装时套娃
        if getattr(bot, self._ATTR, None) is not None:
            previous = None

        async def on_interaction_create(interaction: Any) -> None:
            info = InteractionInfo(interaction)
            logger.debug(f"{LOG_PREFIX} 收到互动事件: {info.describe()}")
            try:
                await self.handler(info)
            except Exception:
                logger.exception(f"{LOG_PREFIX} 处理互动事件失败")
            if previous is not None:
                try:
                    await previous(interaction)
                except Exception:
                    logger.exception(f"{LOG_PREFIX} 转发互动事件给原 handler 失败")

        bot.on_interaction_create = on_interaction_create
        setattr(bot, self._ATTR, self)
        self._installed.append((bot, previous))
        return True

    def uninstall_all(self) -> None:
        for bot, previous in self._installed:
            try:
                if previous is not None:
                    bot.on_interaction_create = previous
                else:
                    # 实例属性删掉即可，类上本来就没有这个方法
                    bot.__dict__.pop("on_interaction_create", None)
                if getattr(bot, self._ATTR, None) is self:
                    delattr(bot, self._ATTR)
            except Exception:
                logger.debug(
                    f"{LOG_PREFIX} 还原 on_interaction_create 失败", exc_info=True
                )
        self._installed.clear()


def ensure_interaction_intent(bot: Any) -> bool:
    """给 WS 客户端补开 interaction intent 位。

    Client.intents 是 int，在下次网关鉴权时生效，所以对已建立的连接无效，
    需要重启适配器。返回 True 表示本次确实补上了这个位。
    """
    intents = getattr(bot, "intents", None)
    if not isinstance(intents, int) or intents & INTERACTION_INTENT_BIT:
        return False
    bot.intents = intents | INTERACTION_INTENT_BIT
    return True


async def ack(bot: Any, info: InteractionInfo, code: int = INTERACTION_OK) -> bool:
    """回应互动事件，失败只记日志不抛出。"""
    if not info.interaction_id:
        return False
    try:
        await ack_interaction(bot, info.interaction_id, code)
        return True
    except Exception as e:
        logger.warning(f"{LOG_PREFIX} 回应互动事件失败: {e}")
        return False

"""QQ 官方机器人功能测试插件。

当前覆盖：
- /qqtest        环境自检，回显平台与会话信息
- /qqmd          自定义 Markdown 消息（msg_type=2）
- /qqesc         反斜杠转义是否生效（官方文档未定义）
- /qqtex         LaTeX 分隔符判定（\\[ \\] 已确认生效，查 \\( \\) 等其余三组）
- /qqbtn         Markdown + keyboard，含回调 / 指令 / 跳转三类按钮
- /qqbtnstyle    四种按钮样式与权限限制
- /qqinter       互动事件桥接状态

按钮回调走 interaction_bridge：AstrBot 官方适配器不派发 INTERACTION_CREATE，
需要插件自己挂 botpy 的 on_interaction_create。
"""

from __future__ import annotations

from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

from . import qq_api
from .interaction_bridge import (
    InteractionBridge,
    InteractionInfo,
    ack,
    ensure_interaction_intent,
)

PLUGIN_NAME = "astrbot_plugin_qq_bot_test"
LOG_PREFIX = "[QQBotTest]"

QQ_OFFICIAL_PLATFORMS = ("qq_official", "qq_official_webhook")


class QQBotTestPlugin(Star):
    """QQ 官方机器人能力测试插件。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.context = context
        self.config = config
        self.bridge = InteractionBridge(self._on_interaction)
        # 记录最近一次收到的互动事件，供 /qqinter 查看
        self.last_interaction: InteractionInfo | None = None
        self._intent_patched_platforms: list[str] = []

    async def initialize(self) -> None:
        self._install_bridges()
        logger.info(f"{LOG_PREFIX} 已加载")

    async def terminate(self) -> None:
        self.bridge.uninstall_all()
        logger.info(f"{LOG_PREFIX} 已停止")

    # ---------- 基础设施 ----------

    def _enabled(self) -> bool:
        if self.config is None:
            return True
        return bool(self.config.get("enabled", True))

    def _conf_bool(self, key: str, default: bool) -> bool:
        if self.config is None:
            return default
        return bool(self.config.get(key, default))

    def _conf_int(self, key: str, default: int) -> int:
        if self.config is None:
            return default
        try:
            return int(self.config.get(key, default))
        except (TypeError, ValueError):
            return default

    def _install_bridges(self) -> None:
        """给所有已加载的官方适配器挂互动事件 handler。"""
        for platform in self.context.platform_manager.platform_insts:
            meta = platform.meta()
            if meta.name not in QQ_OFFICIAL_PLATFORMS:
                continue
            bot = getattr(platform, "client", None)
            if bot is None:
                continue
            if self.bridge.install(bot):
                logger.info(f"{LOG_PREFIX} 已接管 {meta.name} 的互动事件")
            # WS 模式的 intent 要自己补，webhook 模式由平台后台配置决定
            if meta.name == "qq_official" and ensure_interaction_intent(bot):
                self._intent_patched_platforms.append(meta.id or meta.name)
                logger.warning(
                    f"{LOG_PREFIX} 已为 {meta.name} 补开 interaction intent，"
                    "需重启该适配器后网关才会推送按钮回调事件。"
                )

    def _get_bot(self, event: AstrMessageEvent) -> Any | None:
        platform = self.context.get_platform_inst(event.get_platform_id())
        return getattr(platform, "client", None) if platform else None

    def _is_official(self, event: AstrMessageEvent) -> bool:
        return event.get_platform_name() in QQ_OFFICIAL_PLATFORMS

    async def _send_raw(
        self, event: AstrMessageEvent, payload: dict[str, Any]
    ) -> tuple[bool, str]:
        """用被动回复的方式直发 v2 接口，返回 (是否成功, 说明)。"""
        bot = self._get_bot(event)
        if bot is None:
            return False, "拿不到 botpy client，请确认适配器已启动"

        payload = dict(payload)
        payload.setdefault("msg_id", event.message_obj.message_id)
        group_openid = event.get_group_id()
        if not group_openid:
            payload.setdefault("msg_seq", 1)

        try:
            ret = await qq_api.send_raw_message(
                bot,
                payload=payload,
                group_openid=group_openid or None,
                user_openid=None if group_openid else event.get_sender_id(),
            )
        except Exception as e:
            logger.error(f"{LOG_PREFIX} 发送失败: {e}", exc_info=True)
            return False, f"发送失败: {type(e).__name__}: {e}"

        msg_id = ret.get("id") if isinstance(ret, dict) else None
        return True, f"已发送 (id={msg_id})"

    # ---------- 互动事件回调 ----------

    async def _on_interaction(self, info: InteractionInfo) -> None:
        """收到按钮点击：先在 3 秒内回应，再按 button_data 做业务。"""
        self.last_interaction = info
        logger.info(f"{LOG_PREFIX} 互动事件 {info.describe()}")

        if not info.needs_ack:
            return

        bot = self._interaction_bot()
        if bot is None:
            logger.warning(f"{LOG_PREFIX} 无可用 botpy client，无法回应互动事件")
            return

        # 指令回调超时 3 秒，先回应再干活
        if self._conf_bool("auto_ack", True):
            await ack(bot, info, self._conf_int("ack_code", qq_api.INTERACTION_OK))

        if self._conf_bool("reply_after_click", True):
            await self._reply_to_interaction(bot, info)

    async def _reply_to_interaction(self, bot: Any, info: InteractionInfo) -> None:
        """用 event_id 被动回一条消息，验证 INTERACTION_CREATE 可作回复凭据。"""
        if not info.event_id:
            logger.warning(f"{LOG_PREFIX} 互动事件缺少 event_id，跳过回复")
            return

        payload = qq_api.build_message_payload(
            msg_type=qq_api.MSG_TYPE_TEXT,
            content=(
                f"收到按钮点击\nbutton_id={info.button_id}\n"
                f"button_data={info.button_data}"
            ),
            event_id=info.event_id,
        )
        try:
            await qq_api.send_raw_message(
                bot,
                payload=payload,
                group_openid=info.group_openid,
                user_openid=info.user_openid,
            )
        except Exception as e:
            logger.warning(f"{LOG_PREFIX} 互动事件回复失败: {type(e).__name__}: {e}")

    def _interaction_bot(self) -> Any | None:
        for platform in self.context.platform_manager.platform_insts:
            if platform.meta().name in QQ_OFFICIAL_PLATFORMS:
                bot = getattr(platform, "client", None)
                if bot is not None:
                    return bot
        return None

    # ---------- 测试指令 ----------

    @filter.command("qqtest", alias={"官测"})
    async def cmd_qqtest(self, event: AstrMessageEvent):
        """回显当前平台、会话与消息 ID，确认插件工作正常。"""

        event.stop_event()
        if not self._enabled():
            return

        lines = [
            "QQ 官方机器人测试插件已就绪",
            f"平台: {event.get_platform_name()} (id={event.get_platform_id()})",
            f"会话: {event.unified_msg_origin}",
            f"消息类型: {event.get_message_type()}",
            f"发送者: {event.get_sender_id()}",
            f"群: {event.get_group_id() or '（单聊）'}",
            "",
            "测试指令: /qqmd /qqesc /qqtex /qqbtn /qqbtnstyle /qqinter",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.command("qqmd", alias={"官测md"})
    async def cmd_markdown(self, event: AstrMessageEvent):
        """发送自定义 Markdown 消息，覆盖文档列出的各种语法。"""

        event.stop_event()
        if not self._enabled():
            return
        if not self._is_official(event):
            yield event.plain_result("该指令仅支持 QQ 官方机器人平台。")
            return

        # 图片必须用公网可访问 URL，平台会下载转存
        md = "\n".join(
            [
                "# 一号标题",
                "## 二号标题",
                "**加粗** _斜体_ ~~删除线~~",
                "",
                "- 无序列表项一",
                "- 无序列表项二",
                "",
                "1. 有序列表项一",
                "2. 有序列表项二",
                "",
                "> 块引用：青青子衿，悠悠我心",
                "",
                "***",
                "链接 [🔗腾讯网](https://www.qq.com)",
            ]
        )
        payload = qq_api.build_message_payload(
            msg_type=qq_api.MSG_TYPE_MARKDOWN,
            markdown={"content": md},
        )
        ok, detail = await self._send_raw(event, payload)
        if not ok:
            yield event.plain_result(f"Markdown 测试失败\n{detail}")

    @filter.command("qqesc", alias={"官测转义"})
    async def cmd_escape(self, event: AstrMessageEvent):
        """验证 QQ 是否支持反斜杠转义。

        官方 Markdown 文档只列了支持的语法，全文未提转义。插件侧要不要用
        `\\*` 这类转义来保护用户内容，取决于这条消息在客户端的实际显示。
        """

        event.stop_event()
        if not self._enabled():
            return
        if not self._is_official(event):
            yield event.plain_result("该指令仅支持 QQ 官方机器人平台。")
            return

        # 每组都是「转义写法 / 未转义对照」成对出现，方便一眼比对。
        md = "\n".join(
            [
                "## 转义验证",
                "",
                "**1 反斜杠转义**",
                "\\*星号\\* \\_下划线\\_ \\~波浪\\~ \\[方括号\\] \\`反引号\\`",
                "",
                "**2 未转义对照**",
                "*星号* _下划线_ ~~波浪~~",
                "",
                "**3 行首标记**",
                "\\# 井号",
                "\\> 大于号",
                "\\- 减号",
                "1\\. 数字点",
                "",
                "**4 缩进标记（4 空格）**",
                "    \\- 缩进减号",
                "    \\> 缩进大于号",
                "",
                "**5 尖括号自动链接**",
                "<https://www.qq.com>",
                "",
                "**6 方括号替代写法**",
                # 实机验证 \[ 不生效：方括号被静默吞掉，只剩中间文字。
                # 逐个试候选写法，找一种能原样显示且不触发链接解析的。
                "a 反斜杠转义 \\[方括号\\]",
                "b 全角括号 ［方括号］",
                "c 零宽空格 [​方括号]​",
                "d 双反斜杠 \\\\[方括号\\\\]",
                "e 单独左括号 \\[ 与右括号 \\]",
                "",
                "***",
                "判读：第 1 组若显示 `*星号*` 等裸符号 → 转义生效；",
                "若显示 `\\*星号\\*` 带反斜杠 → QQ 不支持转义。",
                "第 2 组应为斜体/斜体/删除线，用来确认 Markdown 本身已生效。",
                "第 6 组挑一个方括号完整显示、且没多出反斜杠的写法。",
            ]
        )
        payload = qq_api.build_message_payload(
            msg_type=qq_api.MSG_TYPE_MARKDOWN,
            markdown={"content": md},
        )
        ok, detail = await self._send_raw(event, payload)
        if not ok:
            yield event.plain_result(f"转义验证失败\n{detail}")

    @filter.command("qqtex", alias={"官测公式"})
    async def cmd_latex(self, event: AstrMessageEvent):
        """判定 QQ 渲染器启用了哪些 LaTeX 分隔符。

        /qqesc 第 6 组已证实 ``\\[…\\]`` 是行间公式：夹在中间的普通文字会被
        抽出来居中成独立一行，方括号消失，且双写反斜杠也挡不住。KaTeX
        auto-render 的默认分隔符是一组四个，所以 ``\\(…\\)``（行内）多半也生效
        ——而插件恰好给每个圆括号都加了反斜杠转义，必须确认。
        """

        event.stop_event()
        if not self._enabled():
            return
        if not self._is_official(event):
            yield event.plain_result("该指令仅支持 QQ 官方机器人平台。")
            return

        md = "\n".join(
            [
                "## LaTeX 分隔符判定",
                "",
                "**1 圆括号（关键）**",
                # 转义组与对照组必须显示一致，否则 \( \) 就是行内公式
                "转义 \\(圆括号\\)",
                "对照 (圆括号)",
                "",
                "**2 美元符号**",
                "双美元 $$双美元$$",
                "单美元 $单美元$",
                "",
                "**3 environment 分隔符**",
                "\\begin{equation}方程\\end{equation}",
                "",
                "**4 正控组**",
                # 已知会居中，用来确认这条消息确实走了 LaTeX 渲染
                "\\[方括号\\]",
                "",
                "***",
                "判读：",
                "1 组两行显示不一致 → `\\(` `\\)` 是行内公式，"
                "插件必须停用圆括号的反斜杠转义。",
                "2 组文字消失或变形 → 该美元分隔符生效，推文里的 $AAPL 需处理。",
                "4 组应居中成独立一行；若它正常显示，说明本条没走 LaTeX，"
                "则 1~3 组结论无效。",
            ]
        )
        payload = qq_api.build_message_payload(
            msg_type=qq_api.MSG_TYPE_MARKDOWN,
            markdown={"content": md},
        )
        ok, detail = await self._send_raw(event, payload)
        if not ok:
            yield event.plain_result(f"LaTeX 判定失败\n{detail}")

    @filter.command("qqbtn", alias={"官测按钮"})
    async def cmd_buttons(self, event: AstrMessageEvent):
        """Markdown + keyboard，三类 action 各一个。"""

        event.stop_event()
        if not self._enabled():
            return
        if not self._is_official(event):
            yield event.plain_result("该指令仅支持 QQ 官方机器人平台。")
            return

        is_group = bool(event.get_group_id())
        kb = qq_api.keyboard(
            [
                qq_api.button(
                    "btn_callback",
                    "回调按钮",
                    action_type=qq_api.ACTION_CALLBACK,
                    data="qqtest:callback",
                    visited_label="已回调",
                ),
                qq_api.button(
                    "btn_command",
                    "指令按钮",
                    action_type=qq_api.ACTION_COMMAND,
                    data="/qqtest",
                    # enter 仅单聊可用，群聊传了也不生效
                    enter=not is_group,
                    reply=True,
                    style=qq_api.STYLE_BLUE_FILL,
                ),
            ],
            [
                qq_api.button(
                    "btn_link",
                    "跳转按钮",
                    action_type=qq_api.ACTION_LINK,
                    data="https://bot.q.qq.com/wiki/",
                    style=qq_api.STYLE_GREY,
                ),
            ],
        )
        payload = qq_api.build_message_payload(
            msg_type=qq_api.MSG_TYPE_MARKDOWN,
            markdown={
                "content": "## 按钮交互测试\n点击下方按钮，观察客户端与日志表现。"
            },
            kb=kb,
        )
        ok, detail = await self._send_raw(event, payload)
        if not ok:
            yield event.plain_result(f"按钮测试失败\n{detail}")

    @filter.command("qqbtnstyle", alias={"官测按钮样式"})
    async def cmd_button_styles(self, event: AstrMessageEvent):
        """四种 style 与权限限制按钮。"""

        event.stop_event()
        if not self._enabled():
            return
        if not self._is_official(event):
            yield event.plain_result("该指令仅支持 QQ 官方机器人平台。")
            return

        styles = [
            (qq_api.STYLE_GREY, "灰线框"),
            (qq_api.STYLE_BLUE, "蓝线框"),
            (qq_api.STYLE_WHITE_TEXT, "白字"),
            (qq_api.STYLE_BLUE_FILL, "蓝底白字"),
        ]
        kb = qq_api.keyboard(
            [
                qq_api.button(
                    f"btn_style_{style}",
                    label,
                    data=f"qqtest:style:{style}",
                    style=style,
                )
                for style, label in styles
            ],
            [
                # 只有发起者本人能点，用于验证 permission 生效
                qq_api.button(
                    "btn_self_only",
                    "仅我可点",
                    data="qqtest:self_only",
                    permission_type=qq_api.PERM_SPECIFY_USER,
                    specify_user_ids=[event.get_sender_id()],
                ),
                qq_api.button(
                    "btn_admin_only",
                    "仅管理可点",
                    data="qqtest:admin_only",
                    permission_type=qq_api.PERM_ADMIN,
                ),
            ],
        )
        payload = qq_api.build_message_payload(
            msg_type=qq_api.MSG_TYPE_MARKDOWN,
            markdown={
                "content": "## 按钮样式与权限\n上排为四种 style，下排验证 permission。"
            },
            kb=kb,
        )
        ok, detail = await self._send_raw(event, payload)
        if not ok:
            yield event.plain_result(f"按钮样式测试失败\n{detail}")

    @filter.command("qqinter", alias={"官测互动"})
    async def cmd_interaction_status(self, event: AstrMessageEvent):
        """查看互动事件桥接状态与最近一次回调内容。"""

        event.stop_event()
        if not self._enabled():
            return

        lines = ["互动事件桥接状态"]
        for platform in self.context.platform_manager.platform_insts:
            meta = platform.meta()
            if meta.name not in QQ_OFFICIAL_PLATFORMS:
                continue
            bot = getattr(platform, "client", None)
            hooked = bot is not None and "on_interaction_create" in getattr(
                bot, "__dict__", {}
            )
            intents = getattr(bot, "intents", None)
            intent_on = bool(intents & (1 << 26)) if isinstance(intents, int) else None
            lines.append(
                f"- {meta.name}: handler={'已挂载' if hooked else '未挂载'}"
                + (
                    f", intent={'开' if intent_on else '关'}"
                    if intent_on is not None
                    else ""
                )
            )

        if self._intent_patched_platforms:
            lines.append("")
            lines.append(
                "已补开 intent 但需重启适配器才生效: "
                + ", ".join(self._intent_patched_platforms)
            )

        info = self.last_interaction
        lines.append("")
        if info is None:
            lines.append("尚未收到互动事件。先发 /qqbtn 再点回调按钮。")
        else:
            lines.append("最近一次互动事件:")
            lines.append(f"  type={info.type} scene={info.scene}")
            lines.append(f"  button_id={info.button_id}")
            lines.append(f"  button_data={info.button_data}")
            lines.append(f"  需要回应={info.needs_ack}")

        yield event.plain_result("\n".join(lines))

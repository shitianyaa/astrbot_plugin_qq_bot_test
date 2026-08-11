<h1 align="center">astrbot_plugin_qq_bot_test</h1>

<p align="center">
  <img src="https://img.shields.io/github/license/shitianyaa/astrbot_plugin_qq_bot_test?style=flat-square&color=blue" alt="license">
  <img src="https://img.shields.io/github/v/release/shitianyaa/astrbot_plugin_qq_bot_test?style=flat-square&color=green" alt="release">
  <img src="https://img.shields.io/badge/AstrBot-%3E%3D4.26-purple?style=flat-square" alt="astrbot version">
  <img src="https://komarev.com/ghpvc/?username=shitianyaa&repo=astrbot_plugin_qq_bot_test&style=flat-square&label=visitors" alt="visitors">
  <img src="https://img.shields.io/github/stars/shitianyaa/astrbot_plugin_qq_bot_test?style=flat-square" alt="stars">
  <img src="https://img.shields.io/github/issues/shitianyaa/astrbot_plugin_qq_bot_test?style=flat-square" alt="issues">
</p>

<p align="center">
  <b>QQ 官方机器人（QQ 开放平台，非 OneBot）能力测试插件</b><br>
  在真机上逐项验证官方接口的实际表现，覆盖 AstrBot 适配器没有封装的部分。
</p>

---

## 支持平台

`qq_official`（WebSocket） · `qq_official_webhook`

## 指令

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/qqtest` | `/官测` | 环境自检，回显平台名、平台 ID、会话、发送者、群 openid |
| `/qqmd` | `/官测md` | 自定义 Markdown 消息（`msg_type=2`），覆盖标题、加粗、列表、引用、分割线、链接 |
| `/qqesc` | `/官测转义` | 反斜杠转义是否生效 + 方括号替代写法对比，转义组与未转义组对照发送 |
| `/qqtex` | `/官测公式` | LaTeX 分隔符判定，查 `\(…\)` / `$…$` / `\begin{}` 是否与 `\[…\]` 一样被解析 |
| `/qqbtn` | `/官测按钮` | Markdown + keyboard，回调 / 指令 / 跳转三类按钮各一个 |
| `/qqbtnstyle` | `/官测按钮样式` | 四种按钮样式，以及所有人 / 指定用户 / 管理员三种权限 |
| `/qqinter` | `/官测互动` | 查看互动事件桥接状态与最近一次收到的点击事件 |

## 按钮回调为什么要插件自己接

AstrBot 两个官方适配器都不会把 `INTERACTION_CREATE` 交到插件手上：

- `qq_official`（WS）：`Intents` 里没开 interaction 位（`1<<26`），网关根本不推送该事件
- `qq_official_webhook`：intent 由平台后台配置决定，但 botpy 的 `ws_dispatch` 找不到
  `Client.on_interaction_create`，只打一条 debug 日志就丢弃

所以 `interaction_bridge.py` 在运行时给 botpy `Client` 实例挂上 `on_interaction_create`，
并在 `terminate()` 时还原，避免热重载留下悬挂引用。

> **WS 模式额外一步**：插件会自动补开 interaction intent 位，但 `intents` 只在网关鉴权时读取，
> 所以要**重启该适配器**（或重启 AstrBot）才会真正收到按钮回调。启动日志里有对应 WARN 提示。

## 真机测试要点

| 要点 | 说明 |
| --- | --- |
| 回调按钮 | `action.type=1`，点击触发 `INTERACTION_CREATE`，先 `PUT /interactions/{id}` 再用 `event_id` 被动回消息 |
| 指令按钮 | `action.type=2`，在输入框插入 `@机器人 data`；`enter=true` 直接发送 |
| 互动超时 | **3 秒**，超时客户端一直转圈。关掉 `auto_ack` 可观察此表现 |
| ack_code | 改非 0 看客户端失败提示：1 失败 / 2 频繁 / 3 重复 / 4 无权限 / 5 仅管理员 |
| markdown vs content | **互斥**，同时传会被平台拒绝 |
| msg_id vs event_id | 二选一，都不传 = 主动消息，占用主动推送额度 |
| Markdown 图片 | 必须是公网可访问 URL，平台会下载转存 |

## 配置

| 配置项 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `enabled` | bool | `true` | 总开关 |
| `auto_ack` | bool | `true` | 收到按钮点击后自动 PUT 回应 |
| `ack_code` | int | `0` | 回应结果码，改非 0 测客户端提示 |
| `reply_after_click` | bool | `true` | 点击后用 `event_id` 回一条消息 |

## 离线测试

不联网，所有 HTTP 调用打到假 client 上：

```bash
python tests/test_payloads.py   # payload 结构、事件解析、桥接、intent
python tests/test_commands.py   # 端到端跑指令，比对最终请求体
```

`test_payloads.py` 里 `RuntimeError: boom` 是故意的，验证 handler 抛异常不冒泡回 botpy。

## 文件结构

```
qq_api.py              协议层：按文档拼 payload、走 botpy http 通道，不依赖 MessageChain
interaction_bridge.py  接管 INTERACTION_CREATE，含 intent 补位与 handler 还原
main.py                指令与业务逻辑
_conf_schema.json      插件配置 schema
metadata.yaml          AstrBot 插件元数据
tests/
  test_payloads.py     payload 结构、事件解析、桥接、intent 位操作
  test_commands.py     端到端指令 → 请求体断言
```

## 已知问题

- **Markdown 反斜杠转义**：QQ 官方文档未提及转义支持，实测 `*` / `_` / `~` / `` ` `` 反斜杠转义**生效**，行首 `#` `>` `-` `1.` 含缩进形式也生效。
- **渲染器带 LaTeX 解析（文档完全未提）**：`\[…\]` 会被当作**行间公式**——方括号消失，夹在中间的普通文字被抽出来居中成独立一行，双写反斜杠也挡不住，说明 LaTeX 扫描发生在 Markdown 转义之前。所以方括号**只能裸写** `[]`（实测原样显示），全角 `［］` 亦可。KaTeX 默认分隔符是一组四个，`\(…\)` 等其余三组待 `/qqtex` 判定。
- **`<url>` 自动链接**：尖括号内的 URL 会被解析为可点击链接，不在官方 Markdown 语法清单内。
- **AstrBot 群 UMO 主动推送**：缺少缓存 `msg_id` 时 AstrBot 静默跳过发送但不抛异常，Nitter 侧已知但暂无绕过方案。

## 待补测试项

富媒体上传（整文件 / 分片）、模板 Markdown（`custom_template_id` + `params`）、
流式消息、消息撤回、Markdown 内嵌图片尺寸表现。

## 许可

MIT License © 2026 [Sham1k0](https://github.com/shitianyaa)

# BrainStorm

多智能体头脑风暴会话：把一个问题丢进群聊，由多位使用不同模型的讨论者依次发言，主持人根据讨论进程决定下一位接话的人。

- 角色不区分专业身份：一个主持人（负责调度，不参与讨论）+ 其余全是讨论者；所有讨论者共用同一套发言规则，不预设产品 / 技术 / 风险等立场
- 每个 agent 独立绑定 `provider + model`：可以接任意 OpenAI 兼容服务，也支持 Anthropic Messages 协议，让不同厂商的模型参加同一场讨论
- 讨论规则：基于议题独立表达看法，区分事实与假设；被反驳时给出依据，反驳他人时说明具体理由
- 主持人负责调度；讨论收敛后输出总结陈词：结论先行、最有价值的发现、建议下一步，再附共识/分歧/未验证假设
- 总结以独立报告页呈现：聊天里是可点击的报告卡片，点开查看完整报告（元信息、总结正文、参与情况、完整讨论记录、导出）
- 本轮参与面板：显示每位成员的发言次数，未发言的成员明确标注为主持人未点名；点击可直接 @ 邀请
- 自由讨论支持 @ 点名优先：消息里 @ 某位成员，主持人会优先让 TA 发言
- 会话卡片带状态：未开始 / 讨论中 / 讨论完毕
- 两种协作模式：自由讨论（主持人调度）/ 点名发言；旧的顺序轮询仍兼容已有会话，但新建界面不再提供
- 流式输出（SSE），逐字显示，随时可停
- 会话与消息落 SQLite，可导出 Markdown
- 支持 mock provider（仅测试/离线演示用）

## 快速开始

需要 Python ≥ 3.10 和 [uv](https://docs.astral.sh/uv/)。

```bash
cd brain-storm
cp .env.example .env
cp config/brain-storm.real.yaml.example config/brain-storm.yaml
uv sync
uv run python run.py
```

打开 http://127.0.0.1:8765 即可。

示例配置里有 4 位成员，分别接 DeepSeek、通义千问、OpenAI 和 Kimi。把要用的 API Key 填进 `.env`；没填 Key 的成员会在界面上标为未就绪，可以在「成员与配置」里停用、删除，或换成你自己的服务。

下面这些只留在本机，已在 `.gitignore` 里排除：

| 路径 | 内容 |
| --- | --- |
| `.env` | API Key |
| `config/brain-storm.yaml` | 你自己的成员和 provider 配置 |
| `data/` | 会话历史（SQLite） |
| `uv.lock` | 依赖锁文件，`uv sync` 时在本机生成 |

## 模型配置：每个 agent 用不同的模型

成员和 provider 可以直接在界面里维护：点左下角的「成员与配置」，在「成员」和「Provider」两个页签里增删改，Provider 还能用指定模型测一次连接。

- 界面保存的就是 `config/brain-storm.yaml`，手动改这个文件同样有效，保存后下一次请求即生效。
- **从界面保存会重写整份文件，手写的注释不会保留。** 第一次保存前的原文件会备份成 `config/brain-storm.yaml.bak`。
- 在界面里填的 API Key 写进项目根目录的 `.env`，YAML 里只留 `${变量名}` 引用；Key 不会回传给浏览器。多个 provider 引用同一个变量时，改其中一个的 Key 等于同时改了它们。
- 改配置的接口只接受本页面发起的请求（校验 `Origin`），其它网页不能替你改 provider 地址。

所有模型绑定都在 `config/brain-storm.yaml`。provider 有两种协议类型：

| `type` | 协议 | 适用 |
| --- | --- | --- |
| `openai` | Chat Completions（`/chat/completions`） | 任何 OpenAI 兼容服务：OpenAI、DeepSeek、通义千问、Kimi、ollama、vLLM、自建网关等 |
| `anthropic` | Anthropic Messages（`/v1/messages`） | 只提供 Messages 协议的 Claude 服务或反代 |

```yaml
providers:
  deepseek:
    type: openai
    base_url: https://api.deepseek.com/v1
    api_key: ${DEEPSEEK_API_KEY}
  my-claude:
    type: anthropic
    base_url: https://claude-gateway.example.com   # 不用带 /v1/messages，程序会自己拼
    api_key: ${MY_CLAUDE_API_KEY}

agents:
  - id: siyuan
    name: 思远
    provider: deepseek
    model: deepseek-chat
```

> `type: anthropic` 只是一个协议适配器，不是另一家 provider。如果同一个网关把 Chat Completions 和 Messages 分成两个入口，就配两个 provider，引用同一个 Key 变量即可。

换模型只改 `agents[].model`，保存即生效，不需要重启。需要接其它厂商时，在 `providers` 加一个条目，再把 agent 的 `provider` 指过去。

角色上只保留一个主持人负责调度，所有讨论者完全平等，使用同一套 `system_prompt`：基于议题独立表达看法、保持客观、被反驳时给出依据、反驳他人时说明具体理由。不预设任何专业身份或固定立场，讨论中的判断只来自议题本身和彼此给出的论据。

消息里的「主持人」标签按**当前会话的 `moderator_id`** 判断，不是按全局配置；同一个成员在 A 会话是主持人、在 B 会话可能是讨论者。

API Key 放在项目根目录 `.env`（参考 `.env.example`），不要写进 YAML 再提交。`${VAR}` 展开不到时会视为未配置，界面上该成员标红提示，调用时直接报「缺少 API Key」，不会静默回退到 mock。

改完 YAML 保存即生效，不需要重启（配置按文件 mtime 自动重载；进行中的会话不受影响）。

新增一个模型/成员只需两步：在 `providers` 加一个 base_url + key，在 `agents` 里写 `provider` / `model`。

## 协作模式

```mermaid
flowchart LR
  U[用户提问] --> M{模式}
  M -->|moderator| R[主持人自由点名]
  R --> S[被点名成员发言]
  S --> R
  R -->|没人有新观点 / 达到每人上限| Z[总结陈词]
  M -->|mention| T[只让 @ 到的成员回复]
```

| 模式 | 谁发言 | 适合 |
| --- | --- | --- |
| `moderator` | 自由讨论：主持人按讨论进程自由点名，每位成员最多 `max_per_agent` 次；**首轮优先保证每位成员都发言一次**，有未发言成员时不能结束；没有人还有新观点时输出 `{"next": null}` 并做总结陈词 | 开放式问题、需要控节奏 |
| `mention` | 只有消息里 `@名字` 的成员回复 | 定向追问某位成员 |

> `round_robin`（固定顺序轮询）仍保留在后端以兼容已有会话，但新建会话界面不再提供——讨论默认由主持人自由调度，不再固定顺序。

主持人本身不参与发言，只做调度。它的决策以一条浅色「阿蓝 → 阿岚 · 理由」的提示展示，方便判断为什么是这个人接话。

**讨论什么时候结束**：主持人判断「没有人还有新的观点、也没有人提出新的不认同」时，输出 `{"next": null}` 结束讨论；但**只要还有成员本轮没发过言，主持人就不能结束**，只能从没发言的成员里选，保证每个人至少有一次表达机会（成员确实没新观点时可以直接说明）。如果所有成员都达到了每人 `max_per_agent` 次的上限，也会收尾。随后主持人基于完整记录做总结陈词（`kind=summary`，界面上带「总结」标记），结构是：第一行「结论」直接回答议题，然后「最有价值的发现」「建议下一步」，最后再附共识、分歧与依据、未验证假设。报告页支持「重新生成总结」，旧报告可以用这个新结构重做。

总结在聊天里渲染成可点击的报告卡片；点击后打开报告页，包含会话元信息、总结正文、完整讨论记录和导出入口。会话状态会随流式过程变化：创建后是「未开始」，发送消息进入「讨论中」，本轮结束变为「讨论完毕」。

**总结之后可以继续追问**：直接在输入框发新消息即可，会话会回到「讨论中」，主持人会把上一轮总结当作上下文（在提示词里标记为「上一轮总结」），重新点名讨论；本轮结束后再生成一份新总结，报告页展示最新一份，之前的总结仍保留在时间线里。

**怎么知道谁没参与**：聊天上方的「本轮参与」面板会列出每位参与者的发言次数，没被点名的成员显示「未发言」。未发言只说明主持人本轮没有选 TA，不代表 TA 没有观点——想听某位成员，直接点击该成员（会插入 `@名字`）或手动 @，下一条消息会优先让 TA 发言。报告页同样有「参与情况」区块。

## 架构

```
web/                   单页前端（原生 JS，无构建步骤）
  index.html
  styles.css
  app.js               SSE 解析、流式气泡、会话/成员面板
brainstorm/
  config.py            YAML 解析、环境变量展开、mtime 热重载
  providers.py         模型网关：OpenAI 兼容 + Anthropic Messages 流式 + mock
  orchestrator.py      三种模式的发言调度、prompt 组装
  store.py             SQLite：sessions / messages
  server.py            FastAPI：REST + SSE
config/
  brain-storm.real.yaml.example   示例配置，复制为 brain-storm.yaml 使用
  brain-storm.yaml                本机配置（不入库）
data/brain-storm.db               会话历史（不入库）
run.py
```

一次提问的流程：

1. `POST /api/sessions/{id}/chat` 保存用户消息，返回 `text/event-stream`
2. 编排器按模式决定发言者，为每个成员拼「角色提示词 + 群聊规则 + 最近对话记录」
3. 模型网关按该成员的 `provider/model` 发起流式请求，逐块下发 `delta`
4. 每轮结束把成员回复落库（带 `model` 字段，便于追溯是哪家模型说的）
5. 前端用 fetch 读取流，实时渲染气泡和主持人点名结果

SSE 事件：

| event | 含义 |
| --- | --- |
| `user_message` | 用户消息已保存 |
| `route` | 主持人决定下一位（含理由、轮次） |
| `turn_start` | 某成员开始发言（含角色、模型） |
| `delta` | 文本增量 |
| `turn_end` | 该成员发言完成，附落库后的消息；`closing: true` 表示主持人总结陈词 |
| `notice` / `error` | 提示与失败原因 |
| `done` | 本轮结束，返回最新会话元信息 |

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/bootstrap` | 成员、模式、模型就绪状态、默认值 |
| GET | `/api/health` | 各成员 provider 是否可用 |
| GET | `/api/admin/config` | 管理视图：全部成员（含已停用）与 provider，不含 Key 的值 |
| POST / PUT / DELETE | `/api/admin/agents[/{id}]` | 成员增、改、删 |
| POST / PUT / DELETE | `/api/admin/providers[/{name}]` | provider 增、改、删（仍有成员使用时不能删） |
| POST | `/api/admin/providers/{name}/test` | 用指定模型发一次最小请求，测试连通性 |
| GET | `/api/sessions` | 会话列表 |
| POST | `/api/sessions` | 新建会话（`agent_ids`、`mode`、`max_per_agent`、`moderator_id`…） |
| GET | `/api/sessions/{id}` | 会话详情 + 消息 + 成员 |
| PATCH | `/api/sessions/{id}` | 重命名 |
| DELETE | `/api/sessions/{id}` | 删除 |
| GET | `/api/sessions/{id}/export` | 导出 Markdown |
| GET | `/api/sessions/{id}/report` | 总结报告数据（无总结时 404） |
| POST | `/api/sessions/{id}/summary` | 为已有讨论补生成总结（幂等，已有则直接返回） |
| POST | `/api/sessions/{id}/chat` | 发送消息，SSE 流式返回 |

会话对象里的 `status` 取值为 `idle`（未开始）、`discussing`（讨论中）、`done`（讨论完毕）。

历史会话如果没有总结（例如总结功能上线前创建的），打开后会在时间线末尾显示「生成总结报告」按钮，点击后由主持人基于已有记录补一份，无需重新讨论。

## 测试

```bash
uv run pytest -q
```

覆盖：配置校验与环境变量、三种编排模式、模型路由（断言请求里用的是该成员自己的 model）、API Key 缺失快速失败、SSE 事件与落库、导出与删除。

## 扩展方向

- **新 provider 类型**：在 `providers.py` 的 `ModelGateway.stream` 里按 `provider.type` 分派；OpenAI 兼容之外（如 Anthropic Messages API）单独实现一个流式解析器即可
- **工具调用**：给 agent 加 `tools` 配置，在 `orchestrator._speak` 里多轮「调用 → 回填结果」
- **并行征求多视角**：自由讨论模式下可以并行预取多位成员的观点，再由主持人按需采纳
- **长期记忆**：把历史消息做摘要或向量检索后拼进系统提示词
- **鉴权与多用户**：目前是单机单人使用，接入登录后给 `sessions` 加 `owner_id` 即可

## 已知边界

- mock provider 只用于演示/测试，输出是模板文本，不代表真实模型质量
- 没有鉴权，默认只监听 `127.0.0.1`；部署到内网前请加登录和反向代理
- 上下文只带最近 `history_limit` 条消息，长会话不会做摘要压缩
- 客户端中断流时，本轮未完成的发言不会落库（已完成的轮次保留）

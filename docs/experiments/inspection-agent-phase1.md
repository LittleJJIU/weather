Weather 巡检 Agent 阶段一实验报告

当前安装说明：测试依赖现已并入 `backend/weather-api/requirements.txt`；下文 `requirements-test.txt` 仅保留为历史记录。

分支：`feat/inspection-agent`。日期：2026-10-30（Asia/Shanghai）。

代码、Mock 工具闭环和自动化验证已完成；真实 Spring 数据联调未成功。当前 Qwen 普通问答可用，但工具请求被 vLLM 拒绝，且本机 Spring 的 8081 端口没有监听。下文所有成功告警数量和成功调用轨迹均为明确标识的 Mock 数据，不能视为生产告警或真实模型的工具输出。

1. 修改文件

- `backend/inspection-api/.env.example`
- `backend/inspection-api/README.md`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/config/security/AlarmAuthConfig.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/controller/CrackAlarmController.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/service/CrackAlarmService.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/service/impl/CrackAlarmServiceImpl.java`
- `backend/inspection-api/inspection-main/src/test/java/com/swjtu/inspection/config/security/AlarmAuthConfigTest.java`
- `backend/inspection-api/inspection-main/src/test/java/com/swjtu/inspection/service/CrackAlarmQueryTest.java`
- `backend/weather-api/.env.example`
- `backend/weather-api/README.md`
- `backend/weather-api/app/api/v1/inspection_agent.py`
- `backend/weather-api/app/services/inspection_agent/__init__.py`
- `backend/weather-api/app/services/inspection_agent/orchestrator.py`
- `backend/weather-api/app/services/inspection_agent/time_ranges.py`
- `backend/weather-api/app/services/inspection_agent/tool_registry.py`
- `backend/weather-api/app/services/inspection_agent/tools/__init__.py`
- `backend/weather-api/app/services/inspection_agent/tools/alarms.py`
- `backend/weather-api/app/services/inspection_llm.py`
- `backend/weather-api/scripts/maintenance/inspection_agent_experiment.py`
- `backend/weather-api/tests/test_inspection_agent_tools.py`
- `docs/experiments/inspection-agent-phase1-live-probes.json`
- `docs/experiments/inspection-agent-phase1-mock-traces.json`
- `docs/experiments/inspection-agent-phase1.md`
- `frontend/src/components/agent/README.md`

2. Agentic Loop 实际实现与参考设计

`inspection_agent.py` 保留请求/响应字段及历史校验，先通过 `get_current_user()` 验证 Weather JWT 并查询数据库中的当前用户身份，再将可信用户和同一 Bearer Token 传给请求内编排器。客户端不能指定身份、模型配置、系统消息或工具消息。

`orchestrator.py` 每次请求最多进行 3 次模型请求。每轮发送 OpenAI function tools 和 `tool_choice=auto`。普通问题可直接回答；需要数据的请求若模型只追问而未查询，会在剩余轮次内提示执行查询。模型返回 `tool_calls` 后，依次验证协议、ID、白名单、JSON、字段、类型、范围和用户时间来源。仅调用已注册 Python handler；无 eval、动态导入、任意 URL/SQL 或写入工具。

每个调用（包括无权限、参数错误、未知工具和业务错误）都会构造相同 ID 的 `role=tool` 消息，内容为 JSON 结果；assistant 的 `tool_calls` 先于对应 tool 消息发送给下一轮模型。禁止重复 ID；每轮最多 4 个调用。第三轮若仍要求调用工具，会生成明确失败结果并以 `agent_round_limit` 结束，不执行第三轮业务查询，也不发起第四次模型请求。

模型收到真实工具结果后生成最终文字。为保证默认范围的句序和业务事实，阶段一对工具查询回复采用服务端确定性渲染：保留原始模型回答在显式启用的实验 trace 中，用户可见的数量、范围和明细只取验证后的工具数据；普通聊天仍使用模型原文。成功修正的工具调用可覆盖此前参数错误。工具异常绝不转换为 `total=0`。

参考并已读取：

- [EchoMind agents/tools.py](https://github.com/Jiyoungxx/EchoMind/blob/main/agents/tools.py)，blob `b93a9289e257a49e312644f9649e72570d207ad7`：借鉴不可变 `AgentToolSpec`、`make_tool()` 和工具定义与 handler 分离。
- [EchoMind agents/agent_orchestrator.py](https://github.com/Jiyoungxx/EchoMind/blob/main/agents/agent_orchestrator.py)，blob `d3bd6f78b27e9bc8a8b29fd1bb5cb07c0149d76f`：读取 `get_tools()`、`_call_llm()`、`_validate_tool_input()`；借鉴白名单、三轮限制、参数校验和调用 trace。
- [EchoMind tooling/tool_manager.py](https://github.com/Jiyoungxx/EchoMind/blob/main/tooling/tool_manager.py)，blob `6a05a4afaeeb80f2fb35bafeb8ef4f14a7213ca1`：借鉴注册表查找、执行前校验和显式成功/失败结果。未引入其缓存、熔断、RAG 或多 Agent。

Weather 继续采用 OpenAI `tool_calls` / `tool_call_id` / `role=tool`，没有复制 Anthropic 的 `tool_use` / `tool_result` 消息结构。

3. 工具 JSON Schema、默认值与权限

定义位置：`app/services/inspection_agent/tool_registry.py`。模型可见完整静态定义如下；实际请求会在工具说明追加请求当刻的上海时间。

```json
{
  "type": "function",
  "function": {
    "name": "get_recent_alarms",
    "description": "只读查询授权的真实裂缝告警。没有时间要求时省略时间参数，后端默认最近7天；不可猜测日期。",
    "parameters": {
      "type": "object",
      "properties": {
        "days": {
          "type": "integer",
          "description": "用户明确要求的最近天数；未指定时间则省略",
          "minimum": 1,
          "maximum": 90
        },
        "start_time": {
          "type": "string",
          "description": "用户指定的起始日期或时间，YYYY-MM-DD 或 YYYY-MM-DD HH:mm:ss，上海时区"
        },
        "end_time": {
          "type": "string",
          "description": "用户指定的结束日期或时间；日期包含当天23:59:59，须与start_time一起使用"
        },
        "limit": {
          "type": "integer",
          "description": "返回的明细条数，默认5，总数另见total",
          "minimum": 1,
          "maximum": 20
        }
      },
      "additionalProperties": false
    }
  }
}
```
所有参数可省略。严格整数校验拒绝 bool、float 和数字字符串；JSON 拒绝重复键、NaN、Infinity、非对象、未知字段及非法语法。模型返回 arguments 必须为 JSON 字符串，不接受字典对象。每个原始 arguments 最多 2000 字符。

`time_ranges.py::normalize_range()` 负责默认值和来源校验：

- 未给时间：Python 采用 `days=7`，`default_time_range_applied=true`；最近 7 天定义为请求时刻向前连续 7×24 小时。
- 明确最近三天/15天/一周：后端根据当前用户消息校验对应天数；明确一周为 7 天，但默认标记为 false。即使模型漏传时间，也保留用户的明确要求。
- 模型擅自补上用户未给出的 days 或日期会被拒绝，可在下一轮修正；不会把这些时间视为用户指定。
- 起止日期采用 `YYYY-MM-DD`，分别扩展为上海时间 00:00:00 和 23:59:59；同一天的单个日期表示整天。完整时间支持 `YYYY-MM-DD HH:mm:ss` 或中间使用 `T`，秒精度，不带 offset。今天/昨天也按上海日历边界展开。
- days 与起止时间互斥；起止必须同时提供。拒绝无效日期、不完整时间、反向范围及超过 90 天的范围；无法可靠识别的时间表达要求澄清。
- `limit` 默认 5，范围 1–20，仅影响明细数量。实际开始/结束时间、时区和默认标记由 handler 一同返回。

默认答案固定以“你想查询哪个时间范围的裂缝告警？”开头，第二句为“我先按最近 7 天为你查询。”，随后说明范围和数据。明确时间时不加这两句。成功空结果说明未查到记录；失败说明无法取得实时数据。

权限链：Python 读取 `get_current_user()` 返回的数据库角色，默认只允许 admin；Spring 新增 `AlarmAuthConfig`，对解析后的 `CrackAlarmController.getAll` handler 进行检查，覆盖尾斜杠等映射形式。Spring 用转发的用户 Token 调用 Weather `/api/v1/auth/me` 验证，再按相同角色列表授权。没有机器人服务 Token 豁免。未登录为 401，已登录无权限为 403，身份服务不可用时拒绝查询。

两端需保持相同 `INSPECTION_ALARM_ALLOWED_ROLES=admin`；Python 配置 `INSPECTION_ALARM_BASE_URL=http://127.0.0.1:8081`，Spring 配置 `WEATHER_AUTH_URL=http://127.0.0.1:8002/api/v1/auth/me`。URL 由部署配置固定，模型参数不能改变地址、身份或 SQL。

4. 未指定时间的完整调用轨迹（Mock，非真实告警）

下面包含原始 arguments、Python 最终参数、handler 结果、模型原始最终回答及用户可见回答。该示例故意让模拟模型漏掉追问句，用于展示服务端句序规则。

```json
{
  "scenario": "default",
  "user_message": "查一下裂缝告警。",
  "spring_response": {
    "code": 200,
    "message": "OK",
    "data": {
      "total": 12,
      "size": 5,
      "current": 1,
      "pages": 3,
      "records": [
        {
          "id": 42,
          "type": "危险裂缝",
          "createTime": "2026-10-30 16:29:26",
          "position": "12米",
          "size": 3.2,
          "handle": 0,
          "picSrc": "excluded-from-tool.png"
        }
      ]
    }
  },
  "model": "synthetic-qwen",
  "trace": [
    {
      "event": "model",
      "round": 1,
      "message": {
        "role": "assistant",
        "content": null,
        "tool_calls": [
          {
            "id": "call-default",
            "type": "function",
            "function": {
              "name": "get_recent_alarms",
              "arguments": "{}"
            }
          }
        ]
      }
    },
    {
      "event": "tool",
      "tool_call_id": "call-default",
      "name": "get_recent_alarms",
      "raw_arguments": "{}",
      "validated_arguments": {
        "days": 7,
        "start_time": "2026-10-23 16:29:26",
        "end_time": "2026-10-30 16:29:26",
        "timezone": "Asia/Shanghai",
        "limit": 5,
        "default_time_range_applied": true
      },
      "result": {
        "success": true,
        "source": "inspection-api /api/getAlarms",
        "days": 7,
        "start_time": "2026-10-23 16:29:26",
        "end_time": "2026-10-30 16:29:26",
        "timezone": "Asia/Shanghai",
        "limit": 5,
        "default_time_range_applied": true,
        "total": 12,
        "returned_count": 1,
        "records": [
          {
            "id": 42,
            "type": "危险裂缝",
            "createTime": "2026-10-30 16:29:26",
            "position": "12米",
            "size": 3.2,
            "handle": 0
          }
        ]
      }
    },
    {
      "event": "model",
      "round": 2,
      "message": {
        "role": "assistant",
        "content": "根据巡检系统返回的数据，最近7天共有12条裂缝告警。"
      }
    },
    {
      "event": "final",
      "model_final_answer": "根据巡检系统返回的数据，最近7天共有12条裂缝告警。",
      "final_answer": "你想查询哪个时间范围的裂缝告警？我先按最近 7 天为你查询。\n\n查询范围：2026-10-23 16:29:26 至 2026-10-30 16:29:26（Asia/Shanghai）。根据巡检系统返回的数据，共有 12 条裂缝告警，以下为最近 1 条明细：\n- 告警 42：2026-10-30 16:29:26，危险裂缝。"
    }
  ],
  "answer": "你想查询哪个时间范围的裂缝告警？我先按最近 7 天为你查询。\n\n查询范围：2026-10-23 16:29:26 至 2026-10-30 16:29:26（Asia/Shanghai）。根据巡检系统返回的数据，共有 12 条裂缝告警，以下为最近 1 条明细：\n- 告警 42：2026-10-30 16:29:26，危险裂缝。"
}
```
对应的工具回传消息使用 `role="tool"`，`tool_call_id="call-default"`，`content` 为上述 `result` 的 JSON 字符串。下一轮模型先看到 assistant 的 tool_calls，再看到该 tool 消息。该成功流程共 2 次模型请求、1 次 Spring handler 查询（HTTP 已 Mock）。

5. 明确最近三天的完整调用轨迹（Mock，非真实告警）

```json
{
  "scenario": "explicit",
  "user_message": "查询最近三天的裂缝告警。",
  "spring_response": {
    "code": 200,
    "message": "OK",
    "data": {
      "total": 12,
      "size": 5,
      "current": 1,
      "pages": 3,
      "records": [
        {
          "id": 42,
          "type": "危险裂缝",
          "createTime": "2026-10-30 16:29:26",
          "position": "12米",
          "size": 3.2,
          "handle": 0,
          "picSrc": "excluded-from-tool.png"
        }
      ]
    }
  },
  "model": "synthetic-qwen",
  "trace": [
    {
      "event": "model",
      "round": 1,
      "message": {
        "role": "assistant",
        "content": null,
        "tool_calls": [
          {
            "id": "call-explicit",
            "type": "function",
            "function": {
              "name": "get_recent_alarms",
              "arguments": "{\"days\":3}"
            }
          }
        ]
      }
    },
    {
      "event": "tool",
      "tool_call_id": "call-explicit",
      "name": "get_recent_alarms",
      "raw_arguments": "{\"days\":3}",
      "validated_arguments": {
        "days": 3,
        "start_time": "2026-10-27 16:29:26",
        "end_time": "2026-10-30 16:29:26",
        "timezone": "Asia/Shanghai",
        "limit": 5,
        "default_time_range_applied": false
      },
      "result": {
        "success": true,
        "source": "inspection-api /api/getAlarms",
        "days": 3,
        "start_time": "2026-10-27 16:29:26",
        "end_time": "2026-10-30 16:29:26",
        "timezone": "Asia/Shanghai",
        "limit": 5,
        "default_time_range_applied": false,
        "total": 12,
        "returned_count": 1,
        "records": [
          {
            "id": 42,
            "type": "危险裂缝",
            "createTime": "2026-10-30 16:29:26",
            "position": "12米",
            "size": 3.2,
            "handle": 0
          }
        ]
      }
    },
    {
      "event": "model",
      "round": 2,
      "message": {
        "role": "assistant",
        "content": "根据巡检系统返回的数据，最近3天共有12条裂缝告警。"
      }
    },
    {
      "event": "final",
      "model_final_answer": "根据巡检系统返回的数据，最近3天共有12条裂缝告警。",
      "final_answer": "查询范围：2026-10-27 16:29:26 至 2026-10-30 16:29:26（Asia/Shanghai）。根据巡检系统返回的数据，共有 12 条裂缝告警，以下为最近 1 条明细：\n- 告警 42：2026-10-30 16:29:26，危险裂缝。"
    }
  ],
  "answer": "查询范围：2026-10-27 16:29:26 至 2026-10-30 16:29:26（Asia/Shanghai）。根据巡检系统返回的数据，共有 12 条裂缝告警，以下为最近 1 条明细：\n- 告警 42：2026-10-30 16:29:26，危险裂缝。"
}
```
此处同样采用正确的 `role=tool`，ID 为 `call-explicit`。`days=3` 来自用户明确要求，默认标记为 false，最终没有再次追问时间。

两份原始 trace 也可单独查看：[Mock 轨迹 JSON](inspection-agent-phase1-mock-traces.json)。

6. Spring 数据与回答的对应关系

实际接口源码为 `GET /api/getAlarms`，成功包装为 `ResultVO {code:200,message:"OK",data:PageVO}`；数据库异常可能在 HTTP 200 下返回 `code=400`，因此 Python 同时检查 HTTP 状态与业务 code。没有真实成功返回可展示，以上 `spring_response` 明确是 Mock。

| Spring 字段 | 工具/回答含义 |
| --- | --- |
| `startTime` / `endTime` | Python 计算出的实际上海本地时间边界，传入 MyBatis ge/le 查询 |
| `page=1` / `size=limit` | 获取时间降序的最新一页 |
| `cracksOnly=true` | 新增可选筛选，只纳入普通裂缝、危险裂缝；总数和明细使用同一个条件 |
| `data.total=12`（Mock） | 工具 total=12，回答“共有 12 条”，不会用明细长度替代 |
| `data.records` 长度为 1（Mock） | 工具 returned_count=1，只表示当前返回的明细条数 |
| `id/type/createTime` | 回答中的告警编号、裂缝类型和时间 |
| `position/size/handle` | 允许提供给模型的必要告警属性，校验类型和长度；当前固定摘要仅展示编号、类型、时间 |
| `picSrc/mediaType/minWidth/maxWidth` 等其他字段 | 未传入模型；不携带媒体路径或多余字段 |
| HTTP 401/403、超时、连接失败、业务 code 非 200 或结构错误 | `success=false`，不带虚构 total，不报告为空结果 |

原 `getAlarms` 没有被 `PatrolAuthConfig` 保护。本次新增专门鉴权，且必须部署更新后的 Spring 才具备此访问控制及 `cracksOnly` 语义。原有不带 `cracksOnly` 的已授权查询保持原筛选口径。

7. 自动化验证结果

执行环境：Python 使用已有 conda `weather` 环境；安装原有 `requirements-test.txt` 的 httpx 兼容依赖，没有新增运行依赖。首次清华镜像 TLS 失败，改用 PyPI 官方源成功安装。Java 使用已有 `robot-dog-java` 环境和仓库 Maven Wrapper；Node/npm 使用已有 weather 环境。

| 验证 | 结果 |
| --- | --- |
| `python -m unittest discover -s tests -p 'test_inspection_agent*.py' -v` | 36 项通过，包含原有 12 项聊天接口测试 |
| `JAVA_HOME=…/envs/robot-dog-java ./mvnw -q test`（在 backend/inspection-api） | 19 项通过：新增鉴权 5 项、查询条件 1 项，原有 13 项 |
| `npm run build`（在 frontend） | 通过，Vite 5.4.21，2154 modules；仍有大于 500 kB 的包体积提示 |
| `git diff --check` | 通过 |
| 真实 Qwen 普通文本请求 | 成功，返回“你好。” |

Python 新测试覆盖普通聊天不执行工具、缺省 7 天与句序、明确一周/三天/15天、日期与秒级边界、动态时钟、分页 total、空结果、业务 code 错误、HTTP 错误及超时、无登录、无权限、非法 JSON/参数/未知工具、多个 ID 对应关系、错误调用修正、三轮上限、模型只追问时继续查询、未查询不报告数量，以及 vLLM 未启用工具时的错误与普通问答回退。Java 测试不连接业务数据库，使用 Mock 身份服务/Mapper；原有隔离 H2 测试保持通过。

8. 真实联调结果与复现步骤

真实探测时间、响应和诊断如下；这里只进行了模型能力与无凭证 Spring 连通性探测，没有借用或生成用户身份读取业务数据。

```json
{
  "requested_at": "2026-10-30T16:30:17+08:00",
  "real_business_query_succeeded": false,
  "model_tool_probe": {
    "status": 503,
    "error": {
      "code": "model_tools_unavailable",
      "message": "巡检模型尚未启用工具调用，请联系管理员配置 vLLM。",
      "requestId": "phase1-capability-probe"
    },
    "diagnosis": "Upstream HTTP 400 explicitly required --enable-auto-tool-choice / --tool-call-parser; mapped to 503 model_tools_unavailable."
  },
  "plain_chat_probe": {
    "success": true,
    "model": "inspection-qwen3-8b",
    "answer": "你好。"
  },
  "spring_probe": {
    "error": "ConnectionError",
    "authenticated": false,
    "diagnosis": "No listener at configured local port 8081."
  }
}
```
结论：真实告警闭环尚未成功，也没有真实模型生成的 tool arguments 或真实 Spring 告警数量可提交。阻塞分别为 vLLM 工具解析配置缺失、Spring 8081 未启动；普通问答成功不能代替工具闭环验收。

vLLM 服务需在保留既有模型、Key、端口、GPU 配置的基础上配置 `--enable-auto-tool-choice --tool-call-parser hermes`，这与 [vLLM 官方 Tool Calling 文档](https://docs.vllm.ai/en/stable/features/tool_calling/) 对 Qwen/Hermes 的说明一致。本次未重启或修改正在运行的模型服务，也未启动会触碰业务数据库的后端进程。

完成运行环境配置并部署本分支的 Spring/Weather 后，可使用已有授权账号登录的 Token 执行下列只读实验。Token 放在当前 shell 的环境变量 `INSPECTION_EXPERIMENT_TOKEN`，不要写入源码、命令行参数或报告。

```bash
cd backend/weather-api
python -m scripts.maintenance.inspection_agent_experiment --mode mock   --output /tmp/inspection-agent-mock.json
# INSPECTION_EXPERIMENT_TOKEN 已安全设置为现有登录凭证后：
python -m scripts.maintenance.inspection_agent_experiment --mode live   --output /tmp/inspection-agent-live.json
```

Mock 模式不调用真实模型或业务接口，时间基准仍取实际执行时刻。Live 模式先用 Token 调用 Weather `/auth/me`，只使用该响应作为用户身份；再分别测试默认范围和明确三天，并保存 raw arguments、校验后的参数、工具结果、模型原始最终回答及最终显示结果。任何场景未成功得到工具数据时退出码为 1；输出不包含 Token 或模型 Key。真实模式产物可能包含获授权的业务明细，应由实验执行者保管。

9. 当前限制

- 成功数据流程目前仅用 Mock 验证；真实模型和 Spring 数据闭环仍需上述运行环境修复及授权登录凭证。
- 时间识别采用当前用户消息的保守规则，支持最近 N 天/周/星期、今天/昨天及 ISO 日期/完整时间。上周、本月等表达、只有一个时间戳、跨轮继承日期或时区偏移需明确重述/澄清；不会从 assistant 历史推导用户时间要求。
- 每次请求的相对范围固定以请求开始时刻为基准，秒精度；上海本地起止与 Spring 现有无时区 DATETIME 契约保持一致。
- 告警回复采用固定事实摘要以保证真实性；模型原文不直接替代业务数据摘要，复杂跨范围分析与自由形式报告不在此阶段。
- 最多返回 20 条明细，不拉取后续分页；总数仍为整个授权范围的 total。默认仅管理员可读全局告警，无租户/个人归属细分；需要额外角色时须由部署者在两端显式配置。
- 既有前端单请求超时为 120 秒，模型单轮读取超时仍为 100 秒；三轮慢请求可能超过前端等待窗口。8192-token 模型的字符预算也不等于精确 token 预算，大历史/多工具调用可能被上游拒绝，不会因此产生伪造结果。
- 本次鉴权范围是 getAlarms；未扩展到所有旧业务接口。未新增 Redis、ChromaDB、RAG、多 Agent 或数据库表，也没有执行数据库写入、机器狗控制、自动提交、推送或合并。

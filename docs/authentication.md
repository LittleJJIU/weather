# Weather 登录、静默续期和部署

2026-11-04：替代阶段二步骤七的“JWT 到期直接退出”。不修改 admin/user 权限，不开放注册，不删除聊天记录或长期记忆。

## 有效期与数据

| 后端配置 | 默认值 | 含义 |
| --- | --- | --- |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | Access JWT 有效期，保留 HS256 签名和严格 exp 校验 |
| `REFRESH_SESSION_IDLE_DAYS` | `30` | 自上次成功续期起的滑动有效期 |
| `REFRESH_SESSION_MAX_DAYS` | `90` | 自密码登录起的最长生命周期，续期不能突破 |
| `REFRESH_ROTATION_GRACE_SECONDS` | `10` | 并发旧凭据的冲突窗口，允许配置 0–30 秒 |
| `AUTH_COOKIE_SECURE` | `true` | 生产必须 HTTPS；仅明确的本地 HTTP 开发可设 false |
| `AUTH_ALLOWED_ORIGINS` | localhost/127.0.0.1:5173 | 必须改为实际浏览器 Origin，逗号分隔，包含协议和端口，不允许通配符或路径 |

Refresh Cookie 是 `weather_refresh`：Secure（默认）、HttpOnly、SameSite=Strict、Path=/api/v1/auth，不设置 Domain；有持久化 Max-Age，因此浏览器关闭后仍可恢复。浏览器必须允许该站点持久 Cookie；隐私模式或清除 Cookie 后需要重新登录。

MySQL 新增 InnoDB 表 `auth_refresh_sessions`、`auth_refresh_credentials`；后者只保存 SHA-256 哈希及使用时间。原始凭据包含随机会话选择器和 48 字节安全随机秘密，仅通过 Cookie 交付。`users.is_active` 新增为 true，不改变既有账号、密码或角色。认证完全不依赖 Redis TTL。

## 流程

1. `/api/v1/auth/login` 校验服务端账号密码和启用状态，撤销浏览器之前的会话，建立新会话、Cookie 和 Access JWT。客户端不能提供身份或角色。
2. 初始化先 `POST /api/v1/auth/refresh`，再 `/auth/me` 获取数据库身份。仅有本地 Token 不视为已验证登录。
3. 临近到期 60 秒时及页面恢复焦点时静默续期（带 iat 的短期测试 Token 使用其生命周期 20% 的提前窗口，最少 1 秒）；业务请求发送前也检查。临时网络错误保留状态，定时器 30 秒后重试。
4. 业务 401 先续期，再带新 Bearer 重试原请求一次；保留原 body、clientRequestId、取消信号和客户端响应解包方式。只处理 401，不重试网络错误或 5xx；重试仍 401 才终止当前会话，避免循环。
5. 同标签页 Promise single-flight；支持 Web Locks 的浏览器在刷新、登录、退出间使用同一跨标签页锁。拿到锁后复用其他标签页刚取得的 Access Token。storage 事件同步轮换和退出。
6. `POST /api/v1/auth/logout` 通过 Cookie 撤销当前会话并删除 Cookie。前端等待服务端成功后清理和跳转；网络错误显示“退出未完成，请检查网络后重试”，不虚报撤销成功。密码修改撤销该用户所有 Refresh Session。

Access Token 保留原来的 localStorage `token` 槽位，使 Weather 与 Spring 请求链路继续读取当前 Bearer。**Refresh Token 从不暴露给 JavaScript，也不进入 localStorage。** JWT 中的 sid 只用于会话隔离，前端不据此决定身份或权限；`/auth/me` 仍为权威。Inspection/Traffic 只在稳定会话改变时清界面，同会话轮换不会终止聊天；旧请求的会话标识和登录 epoch 不匹配时不能重试到新账号，也不能清除新账号。

## 轮换、撤销与安全边界

刷新先锁定 MySQL 会话行（SELECT FOR UPDATE），再检查哈希、撤销、滑动/绝对到期和账号状态；成功时原凭据标为已消费并保存新随机凭据哈希，原子提交。保留消费记录以识别旧凭据重放。窗口内的重复旧凭据只返回 **409**，不返回后继凭据、不写 Cookie、不撤销会话；前端等待共享 Cookie/Access 更新后最多再尝试三次。窗口外重放撤销整个会话，返回 **401**。不支持 Web Locks 的浏览器依靠这个有界冲突协议协调刷新；完整登录/退出跨标签页互斥要求现代浏览器及安全上下文。

轮换方案参考 [RFC 9700 §4.14](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14)。窗口内无法把合法并发和凭据盗用完全区分，但不向已消费凭据持有者交付新 Token。若成功响应连同新 Cookie 丢失且没有其他标签页收到新 Cookie，需要重新密码登录；不会为恢复体验而再次接受旧凭据。认证表中消费记录应保留至其会话绝对到期，之后可由运维清理到期会话及其凭据，不能清理仍活跃会话的轮换历史。

刷新/退出要求明确匹配的 Origin 和 `X-Weather-CSRF: 1` 自定义头，并拒绝 Sec-Fetch-Site=cross-site；CORS 改为相同明确 allowlist。跨站表单、缺少 Origin/CSRF 头或 Origin=null 都无法使用 Cookie。浏览器登录也验证 Origin；无 Origin 且无 Fetch Metadata 的命令行密码登录保持兼容。自定义头与严格 Origin 校验共同构成 CSRF 防护，并不把静态头值视为秘密。

生产推荐浏览器与 API 同源反向代理，保持 `/api/v1/auth` Cookie 路径；不同源但同站部署须配置明确 Origin、允许凭据并保留 Origin 请求头。跨站部署不受 Strict Cookie 支持。代理应正确终止 TLS、避免缓存认证响应（成功响应已设 no-store）。不要允许代理伪造/删除浏览器 Origin 来绕过校验。Web Locks 需要 HTTPS 安全上下文。

带 sid 的 JWT 每次认证额外检查服务端会话状态，所以撤销也使已签发 JWT 在 Weather 和通过 `/auth/me` 验证的 Spring 链路失效。既有无 sid 的 JWT 继续按原签名、exp、数据库用户与角色校验；它们没有可恢复的 Refresh Cookie，前端升级后首次恢复需要重新密码登录，不旋转 SECRET_KEY、不修改既有密码。

退出和续期不会调用删除聊天/记忆接口：MySQL 完整历史、Redis 工作记忆 86400 秒 TTL、Chroma 摘要/checkpoint/画像、四层上下文和 TokenBudgetManager 均保持原实现。对已被认证接受的长请求，Spring 只读告警工具发起调用前会检查 Bearer 到期：仅原签名有效且带 sid 的过期 Token 可以在内部重新核验 MySQL 会话、账号启用状态与当前角色后换取业务调用 Token。此路径不对浏览器开放，不轮换 Cookie，也不延长会话期限；退出/撤销后不再签发。未到期 Token 和旧认证链路保持原传递方式。

## 部署和迁移

在 `backend/weather-api/.env` 显式配置上述项，特别是 HTTPS Cookie 和实际 Origin。旧 `.env` 若有 `ACCESS_TOKEN_EXPIRE_MINUTES=480`，仍覆盖新默认值，需要改为 60。根 `.env.example` 只作配置位置提示，真正加载的是后端环境。

从 `backend/weather-api` 执行：

```bash
PYTHONPATH=. python scripts/admin/migrate_refresh_sessions.py
```

迁移可重复执行，只创建缺少的认证表并新增缺少的账号启用字段；正常 `init_db()` 启动也做相同升级。先迁移，再部署后端/前端；保留已有用户和全部业务表。此轮没有对现有业务数据库执行迁移或清理，没有重启现有服务，也没有 commit/push。

## 验证命令与结果

使用现有 weather Conda 环境（将其 bin 加入 PATH），前端命令在 `frontend`，Python 命令在 `backend/weather-api`。

```bash
python -m unittest discover -s tests -p 'test_refresh_sessions.py' -v
python -m unittest discover -s tests -p 'test_inspection*.py'
python -m unittest discover -s tests -p 'test_agent*.py'
PYTHONPATH=.:tests INSPECTION_TEST_MYSQL_URL='<隔离测试服务器 URL>' python tests/verify_refresh_mysql.py --run
PYTHONPATH=. python tests/verify_inspection_redis.py --run
PYTHONPATH=. python tests/verify_inspection_chroma.py --run
```

```bash
node --test tests/auth-session.test.cjs tests/inspection-server.test.cjs tests/traffic-agent.test.cjs tests/alarm-contract.test.cjs tests/system-settings.test.cjs
WEATHER_TEST_PYTHON='<weather环境python绝对路径>' PLAYWRIGHT_BROWSERS_PATH='<Chromium目录>' npm run test:auth-browser
npm run build
```

Spring：在 `backend/inspection-api` 配置既有 Java 环境后执行 `./mvnw test`。

实测结果与详细变更清单见 [阶段二续期交付记录](inspection-agent-phase2.md#refresh-token-与静默续期2026-11-04)。认证到期用已签名短期/过期 JWT 与可控服务器时钟验证，不等待 30 天。浏览器脚本自动生成临时 TLS 证书、账号、SQLite 数据库和持久浏览器目录并清理；实际 Vue/Pinia/请求模块与真实 FastAPI/JWT/SQLAlchemy 路由共同运行，LLM 使用 fixture。MySQL 专用脚本只建/删随机新测试库，绝不回退业务库。

未验证：生产 TLS/反向代理配置、全部浏览器版本、不支持 Web Locks 时的真实多标签页回退竞态、真实大模型超长思考的线上表现，以及真实 Spring→部署中的 Weather `/auth/me` 全链路。新的 Bearer 传递与幂等由 Python 集成测试验证，Spring 使用现有真实组件合同测试；不将 Mock Spring/LLM 描述为线上联调。内部过期业务 Bearer 的续签与撤销检查有自动化覆盖，不以重放聊天来恢复工具调用。

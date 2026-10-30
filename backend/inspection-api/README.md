# Inspection backend

本服务已纳入 weather/backend/inspection-api，默认端口 8081。
从 weather 根目录执行 `./deploy/scripts/start-inspection-backend.sh` 即可加载本目录 .env、构建并启动。

`.env.example` 使用本机共享 MySQL `127.0.0.1:13306` 和 `weather` 账号连接 `crack`。
需先由数据库管理员授予该账号 `crack.*` 权限并导入巡检 SQL，再在 `.env` 填写该账号的密码。
其他部署环境（如 Docker MySQL 3306）请按实际连接信息调整；已有 `.env` 不会自动随示例更新。

Spring Boot 多模块后端，仅保留当前智能巡检系统使用的数据与业务：

- `inspection-main`：裂缝告警、裂缝类型、首页统计、用户接口和应用入口。
- `inspection-common`：`ResultVO`、`MessageEnum`、用户等级与 Swagger 配置。
- `inspection-data`：`Alarm`、`CrackType`、`SysUser` 及其 MyBatis Mapper。

配置全部位于 `inspection-main/src/main/resources/application.yml`，运行值由环境变量覆盖。复制 `.env.example` 后，通过 shell 导入环境变量再启动：

```bash
cp .env.example .env
set -a
source .env
set +a
./mvnw clean package -DskipTests
java -jar inspection-main/target/inspection-main-1.0.jar
```

上传结果保存在 `APP_UPLOAD_DIR`，并通过 `/uploads/**` 暴露；日志目录由 `APP_LOG_DIR` 指定；业务接口统一位于 `/api/**`。

阶段一巡检 Agent 复用 `GET /api/getAlarms`，新增可选 `cracksOnly=true`，只统计普通/危险裂缝，默认保留原查询口径。
该查询现在必须携带 Weather 登录 Bearer Token；Spring 通过 `WEATHER_AUTH_URL` 实时验证身份，
按 `INSPECTION_ALARM_ALLOWED_ROLES` 授权（默认 `admin`，需与 Weather 配置一致）。机器人服务 Token 不能绕过此检查。
查询范围仍使用上海本地时间 `yyyy-MM-dd HH:mm:ss` 的闭区间，分页总数来自 `data.total`。
实验过程及尚未完成的真实联调见 [阶段一报告](../../docs/experiments/inspection-agent-phase1.md)。

视频告警使用 `POST /api/save_segmented_video`，multipart 字段为 `file`（分割 MP4）、
`average_width`（平均裂缝宽度，px）、`type`（算法按平均宽度给出的普通/危险裂缝）、
`location_desc`（可选文字位置）和 `distance_m`（可选，明确的距起点米数）。
旧 HTTP 参数 size/position 仅在上传端点作为兼容别名接收，不再是数据库列；position 不会自动转成距离。返回标准 `ResultVO`；无裂缝视频不提交告警。
默认单文件上限为 200MB，已有环境若配置 `APP_MAX_FILE_SIZE`，需同步调整。
媒体路径复用 `alarm.pic_src`，平均宽度由 `avg_width_px` 存储，最大/最小宽度独立存储，数据库不再包含 `size/position`。
`getAlarms` 新增 `mediaType`（image/video），视频支持 `/uploads/**` 的 Range 请求用于拖动进度。

图片、批量图片和视频同步接口均支持 `min_width`、`max_width`（px），
保存至 `alarm.min_width`、`alarm.max_width`，告警查询返回 `minWidth`、`maxWidth`。
已有数据库需在部署新后端前执行 `database/inspection/migrations/20261014_alarm_width_range.sql`。
旧客户端可同时省略两项；历史缺失值保持 NULL，重新分析后才能补齐。

告警新契约增加 `avgWidthPx/widthUnit/locationDesc/distanceM/typeCode`，保留中文显示字段 `type`，已移除 `size/position` 的数据库映射和查询响应。
部署前必须人工增加数据库新字段；完整升级顺序、历史数据审核和回滚见
[告警契约部署文档](../../docs/inspection-alarm-contract.md)。

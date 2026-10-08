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

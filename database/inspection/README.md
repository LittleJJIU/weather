# MySQL initialization

`minimal_crack.sql` 只包含当前巡检闭环需要的 `alarm`、`crack_type` 和 `sys_user`，不含旧隧道设备表。

从仓库根目录启动本地数据库：

```bash
cp .env.example .env
docker compose --env-file .env -f database/inspection/docker-compose.yml up -d
```

初始化脚本具备幂等性。Docker 只会在数据卷首次创建时自动运行 `/docker-entrypoint-initdb.d`；对已有容器手工重新执行脚本时，请从 shell 环境提供密码，不要把密码写进命令或脚本。

SQL 挂载 `./minimal_crack.sql` 相对本 Compose 文件所在目录解析。根目录 .env
会被 Compose 自动读取，所以也可使用 `docker compose -f database/inspection/docker-compose.yml up -d`。
根 .env.example 的 COMPOSE_PROJECT_NAME=database 保持迁移前的默认数据卷名称；
若原环境使用了自定义项目名，请填写原值。复用已有数据，不重新初始化或删除数据卷。

已有数据库升级告警宽度范围时，先选中巡检数据库，执行
`migrations/20261014_alarm_width_range.sql`，再启动新版后端。
脚本可重复执行，仅新增可为空的 `min_width`、`max_width` 两列，保留原有告警记录。
`minimal_crack.sql` 已包含这两列；对已有表重复运行初始化脚本不会自动增加列，仍需执行迁移。

告警类型编码、平均宽度和位置字段的兼容升级见
[完整部署与回滚说明](../../docs/inspection-alarm-contract.md)。
当前初始化表已不含 size/position 两列。对当前无旧列结构，使用该目录的
`06_verify_without_legacy_columns.sql` 做只读核查；02–05 是保留旧列时的历史迁移工具，不能用于当前结构。
SQL 不会随应用自动执行；不要用初始化脚本代替已有库迁移。

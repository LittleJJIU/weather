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

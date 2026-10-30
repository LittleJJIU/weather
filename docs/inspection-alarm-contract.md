Weather 当前巡检告警契约（已移除 size / position）

当前 `alarm` 不再需要数据库列 `size`、`position`。Java 实体、Mapper 列表、业务 Service、查询 VO、前端告警类型和显示、Agent 结果均不读写或返回这两列。分页 `PageVO.size`、文件 Blob.size、摄像头方位 position 是不同概念，保持不变。

1. 当前字段

| 数据库字段 | Spring 查询字段 | Agent 字段 | 含义 |
| --- | --- | --- | --- |
| type_code | typeCode + type | type_code + type | NONE/NORMAL/DANGER 编码及中文名称 |
| min_width | minWidth | min_width_px | 最小宽度，px |
| max_width | maxWidth | max_width_px | 最大宽度，px |
| avg_width_px | avgWidthPx | avg_width_px | 平均宽度，px |
| location_desc | locationDesc | location_desc | 原样文字描述 |
| distance_m | distanceM | distance_m | 明确的距巡检起点米数 |

显式宽度的 widthUnit/width_unit 为 px；缺失宽度保持 NULL，不根据文件名补平均或最大值。没有位置描述和距离时显示未知位置，不推测距离、不追加单位。旧列删除前的历史内容只能从你自己的备份核对恢复到明确的新字段，代码不会制造已删除的值。

2. 上传与读取

新图片上传只发送 file、type、min_width、max_width、可选 location_desc/distance_m；写 max_width，avg_width_px 保持 NULL。新视频上传发送 file、type、min_width、max_width、average_width、可选 location_desc/distance_m；average_width 写 avg_width_px。前端不再发送 size/position。

上传端点暂时接受旧 HTTP 参数 `size/position` 作为兼容别名，**它们不是实体/数据库字段**：图片 size 明确映射最大宽度，视频 size 明确映射平均宽度；与新参数冲突时拒绝。旧 position 只按原文作为 location_desc，绝不解析成 distance_m，显式 location_desc 优先。新版通用 addAlarm 使用明确 minWidth/maxWidth/avgWidthPx/locationDesc/distanceM 参数，不再接受含糊的旧写入契约。

查询仍保留分页 size 参数。类型筛选匹配稳定编码和历史中文名称，分类数量使用相同过滤条件下的 total。Agent 的时间、JWT、角色鉴权、工具白名单、成功状态和三轮限制保持；成功后直接返回 LLM content。

3. 当前库如何部署

当前库已经删除 size/position，且已有 min_width/max_width/avg_width_px/location_desc/distance_m，因此**无需再执行恢复旧列或删除列的 SQL**。本次代码调整没有执行数据库写操作，也没有自动重启任何服务。

1. 可先人工运行只读检查 `database/inspection/migrations/20261030_alarm_contract/06_verify_without_legacy_columns.sql`；确认旧列不存在、新列齐全、分类计数及测量异常情况。
2. Java 必须重新构建并重启。仅重新加载 Python 或刷新页面不能替换已运行的 JAR。停止当前 Inspection API 后，从仓库根目录运行 `bash deploy/scripts/start-inspection-backend.sh`，该脚本会重新打包后启动。不要同时启动两个进程争用8081端口。
3. Weather 重载新 Python 适配器；前端开发服务加载修改，生产则重新构建并部署前端产物。
4. 用已有授权用户重新查询最近一周危险裂缝，核对 time/type/total；在获授权的测试环境验证图片与视频上传。

新的初始化脚本 minimal_crack.sql 直接创建无 size/position 的表；它不会自动删除已有库中的旧列。对仍保留旧列的其他环境，先备份、核对历史信息、部署已不依赖旧列的版本，确认所有外部写入端切换后再单独批准删列。不要重新执行初始化脚本来改造已有数据库。

4. 旧迁移脚本边界

`00_inspect.sql`、`02_backup.sql`、`03_backfill.sql`、`04_validate.sql`、`05_rollback.sql` 是旧字段过渡阶段的历史工具；其中涉及原始 size/position 的审核和快照，不能在当前无旧列结构使用。相关写入脚本已增加缺少旧列就拒绝的检查。`01_schema.sql` 只负责新增明确字段并保留备份确认检查；当前新列已存在无需重复执行。

原有分阶段迁移、外部备份和字段级回滚方案保存在 [历史迁移归档](inspection-alarm-contract-legacy-migration.md)，仅用于审计已保存的旧表备份；不得拿旧回填或回滚脚本强行恢复当前删列结构。任何数据库 DDL/DML 仍需要人工确认后执行。

5. 回归验证

Java 的 AlarmContractTest 在明确没有 size/position 的 H2 内存表上执行真正的 MyBatis 插入、分页和统计，防止 Mapper 隐式生成旧列。Controller 覆盖新上传参数和旧 HTTP 别名。Python 验证已移除字段不进入工具结果，也不被用来推测指标；前端验证上传和展示只使用新字段。

```bash
cd backend/inspection-api
JAVA_HOME=/path/to/robot-dog-java ./mvnw -q test
cd ../weather-api
python -m unittest discover -s tests -p 'test_inspection_agent*.py' -v
cd ../../frontend
npm run test:alarms
npm run test:agent
npm run build
```

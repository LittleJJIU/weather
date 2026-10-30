历史归档：此文适用于尚保留 size/position 两列的过渡表，当前无旧列结构请使用 [当前说明](inspection-alarm-contract.md)。不要在当前库执行本文的旧字段回填/回滚。

Weather 巡检告警数据契约与迁移部署

本次交付包含代码、独立 MySQL 脚本、Mock/隔离 H2 测试。**没有连接或修改真实 MySQL，没有执行本目录迁移，没有重启服务、自动提交或推送。** 实际数据库信息以需求给出的约定为依据，运行前仍需运维执行只读检查。原阶段一实验报告属于当时的历史记录；当前契约以本文为准。

1. 新旧结构与接口

| 数据库字段 | 旧含义 | 新契约 / Spring API / Agent |
| --- | --- | --- |
| `type_code VARCHAR(32)` | 实际存中文 | 新写入 NONE/NORMAL/DANGER；API `typeCode` 为编码、`type` 为中文；Agent `type_code` + `type` |
| `size DOUBLE NULL` | 图片最大、视频平均，其他来源可能未知 | 保留不删除；API `size`、`legacySizeMetric=unknown`，Agent `legacy_size_value`、未知指标/单位；不据此猜测指标 |
| `min_width DOUBLE NULL` | 最小宽度 | API `minWidth`，Agent `min_width_px` |
| `max_width DOUBLE NULL` | 最大宽度 | API `maxWidth`，Agent `max_width_px` |
| **`avg_width_px DOUBLE NULL`** | 不存在 | API `avgWidthPx`，Agent `avg_width_px`；单位 px；NULL 表示未知 |
| `position VARCHAR(64)` | 描述/距离混杂 | 原样保留，删除无条件追加“米”；没有明确位置字段时标记 `positionSource=legacy` |
| **`location_desc VARCHAR(128) NULL`** | 不存在 | API `locationDesc`，Agent `location_desc`；原样文字 |
| **`distance_m DOUBLE NULL`** | 不存在 | API `distanceM`，Agent `distance_m`；只接受明确距巡检起点米数 |

`widthUnit` 表示显式宽度字段的单位，有明确 min/max/avg 时为 `px`，否则 NULL；未知 size 不因此获得单位。历史 numeric position 不转换为米。前端对明确描述原样显示，对明确距离显示“距巡检起点 X 米”，旧 position 原样加“旧位置记录，单位未知”标识。没有任何 px→m/mm 转换。

`crack_type` 的 `code/type/threshold` 字段不重命名，阈值仍由数据库字典拥有；保留 NONE=0、NORMAL=1、DANGER=20 的既有约定，代码不重新定义阈值。新库初始化脚本只插入缺失字典项，不再 DELETE 字典记录或覆盖现有阈值。

Java 的 `domain/AlarmType.java` 集中管理编码/名称/过渡查询值。Python 的 `alarm_contract.py` 是协议边界的集中映射，由 Schema 校验和适配器共用，不在每个 Controller/handler 内复制映射。

2. 图片、视频与 Agent 数据流

图片：算法返回中文类型、最小/最大宽度(px) → 前端 multipart 保留 `size=max_width`、`type`、`position`，同时传 `min_width/max_width`、可选 `location_desc/distance_m` → Spring 规范为编码写库，图片 `avg_width_px=NULL`。旧图片客户端未给 max_width 时，**仅在这个明确表示图片最大值的上传端点**按 size 填新记录 max_width；不把 size 当平均值。

视频：算法 `average_width=2.5, max_width=4.6, min_width=0.8` → 前端发送 `size=2.5` 和 `average_width=2.5` → Spring 保存 avg_width_px=2.5、max_width=4.6、min_width=0.8。旧视频客户端仅传 size 时按该端点的已知平均宽度契约填新记录 avg_width_px；两参数同时给但数值不一致时拒绝。不会从旧视频文件后缀反推历史平均值。

位置：上传 UI 的描述输入传 location_desc；独立、明确标注“距起点米”的数值输入才传 distance_m。兼容函数的老 position 字符串不会自行转换距离。旧通用 addAlarm(size, position) 没有足够来源语义，只保留 size/position，不制造 max/avg 或距离。

查询/统计：getAlarms 的 type 接受编码，也兼容中文入参；同一条件 `IN (code, 中文名称)` 匹配过渡记录，并与时间条件共同用于 selectPage 的 count 和 records。cracksOnly 过滤两类裂缝的编码/名称四个值；getCountDetails/getCrackTrend/getCenterCrackNum 全部使用同一类型定义。每行只计一次，迁移前后不会双计。

Agent：工具 type Schema 使用 NORMAL/DANGER；兼容旧中文参数并规范为编码，漏传按用户明确要求补齐，冲突拒绝。Spring 请求如 `type=DANGER&page=1&size=5&cracksOnly=true`。返回明确的 type/type_name、时间边界、total、returned_count、records。**分类数量只能依据过滤后的 total，不能数当前页。** record 返回有语义的宽度/单位、描述/距离、历史值标识；LLM 自由组织最终 content，现有成功状态判断、JWT、角色校验、白名单、三轮限制与失败结构保持。

示例 Agent record（示例数据，不代表真实告警）：

```json
{
  "id": 12, "type_code": "DANGER", "type": "危险裂缝",
  "createTime": "2026-10-30 12:00:00",
  "min_width_px": 0.8, "max_width_px": 4.6, "avg_width_px": 2.5,
  "width_unit": "px", "legacy_size_value": 2.5,
  "legacy_width_metric": "unknown", "legacy_width_unit": null,
  "location_desc": "巡检点B-桥面中央", "distance_m": 12.5,
  "legacy_position": null, "position_source": "explicit", "handle": 0
}
```

3. 迁移文件（均未执行）

目录：[database/inspection/migrations/20261030_alarm_contract](../database/inspection/migrations/20261030_alarm_contract)。仅针对 MySQL 8.0，需目标库支持事务的 InnoDB 表和 CREATE/DROP ROUTINE 权限。

| 文件 | 用途 |
| --- | --- |
| `00_inspect.sql` | 只读检查类型、字典、宽度异常、位置来源、媒体后缀、现有字段、最近 7 天统计 |
| `01_schema.sql` | 可重复新增 nullable 三列；检查已有列定义；DDL 单独提交 |
| `02_backup.sql` | 暂停写入后生成告警/字典快照、状态表和空的人工审核表；不覆盖已有快照 |
| `03_backfill.sql` | 未知类型先阻断；检查快照和来源审核；事务内将中文改编码，并只回填批准的字段 |
| `04_validate.sql` | 只读核对总量、分类量、字典阈值、记录缺失、旧字段变化、异常指标和未审核回填 |
| `05_rollback.sql` | 确认后按快照恢复本次迁移字段，不删除告警，不删除新增列，不影响快照后新增记录 |

所有写脚本要求显式指定数据库名、environment、已验证外部备份；production 额外要求 allow_production=1。03 要求 writers_upgraded 和 writers_paused，未知类型会 SIGNAL 并停止数据更新，绝不映射成 NONE。02/03/05 的 DML 有异常回滚；**MySQL DDL 隐式提交，不能靠一次 ROLLBACK 撤销整个部署。** 同名辅助过程只用于运维窗口，禁止并发运行迁移。

4. 完整执行顺序（由你明确授权后人工执行）

开发、测试、生产各自使用独立数据库/账号和备份；禁止直接用项目默认连接配置执行。下面只示范本机开发账号；生产须单独验证连接身份、库名、备份及批准，不修改代码中的默认值来指向生产。

先用 MySQL 的交互密码配置专用 login-path，例如 `weather-inspection-dev`，指定已确认的开发主机、端口、账号；不要把密码写入 Git、命令行或本文。每一步单独检查退出状态与结果，有错误停止，不使用 `mysql --force`。

```bash
# 从仓库根目录；login-path 已由你安全配置，明确选择目标库。
mysql --login-path=weather-inspection-dev --database=crack < database/inspection/migrations/20261030_alarm_contract/00_inspect.sql

# 先确认表为 InnoDB；备份 alarm/crack_type 的数据、表结构和必要例程。
# 示例备份目录须预先创建且限制权限，禁止写到仓库。
mysqldump --login-path=weather-inspection-dev --single-transaction --routines --triggers --databases crack > /secure-backup/crack-before-alarm-contract.sql
# 在独立测试库实际验证可恢复；保存校验和、行数、类型分组、字典阈值及位置/宽度异常报告。
```

在本地忽略目录准备 `.runtime/inspection-alarm-migration-session.sql`，其内容仅是人工确认值，不含密码：

```sql
SET @alarm_target_database='crack';
SET @alarm_environment='development';
SET @alarm_backup_ref='/secure-backup/crack-before-alarm-contract.sql';
SET @alarm_backup_confirmed=1;
-- 到达相应部署步骤且确实已完成后，才改为1：
SET @alarm_writers_upgraded=0;
SET @alarm_writers_paused=0;
SET @alarm_rollback_confirmed=0;
-- 仅批准生产操作时单独设置：SET @alarm_allow_production=1;
```

按下列顺序：

1. 执行 00，确认所有 type_code 均在中文/英文六个已知值中；任何未知值、字典对应错误、异常数据先调查并记录，不继续类型迁移。确认外部备份已可恢复。
2. 如果还没有 min_width/max_width，先执行已有 `20261014_alarm_width_range.sql`（同样需要你授权）；然后执行 01_schema。每次连接都重新加载上述会话变量：

```bash
cat .runtime/inspection-alarm-migration-session.sql database/inspection/migrations/20261030_alarm_contract/01_schema.sql | mysql --login-path=weather-inspection-dev --database=crack
```

3. 在测试环境部署、验收本分支 Spring，再部署 Weather 与前端。生产采用相同顺序。**新列必须先存在，新 Spring 才能读写；不能先迁历史类型再部署兼容统计代码。** 切换 Spring 版本时必须暂停全部告警写入及会访问旧统计服务的流量，停止旧实例后整体切换兼容版本；确认所有读端已兼容编码，再恢复新版写入。新版本立即写编码，没有“暂存中文”的开关，不能让旧统计实例与新写入实例混跑，否则旧统计会漏算。历史中文记录可留待后续回填，新版会同时识别两种存储。
4. 盘点所有图片/批量图片/视频/通用 addAlarm、外部导入和定时任务写入端，确认新记录实际存编码；停止所有旧二进制服务及直接写库端。必要时升级前暂停新告警写入，避免混合版本窗口漏计。
5. 暂停**所有**告警/字典写入，设置 writers_upgraded=1、writers_paused=1；重新跑 00，运行 02_backup 建立新鲜的迁移前行快照。此快照生成后若告警数据发生变化，03 会拒绝覆盖；不要删除旧快照来强行继续，应先调查并另行批准新的迁移批次。
6. 审核来源明确的历史行，按下一节填审核表；允许保持空表，表示不回填任何宽度/位置。不要把示例值批量复制到业务数据。
7. 用相同的 `cat 会话文件 03_backfill.sql | mysql ...` 执行 03。程序检查未知类型、字典、快照和审核冲突后才进入 DML 事务。完成后运行 04_validate，检查所有应为0的异常计数及迁移前后总量/分类量一致。
8. 保持写入暂停，验收告警列表、详情、所有统计、最近7天危险裂缝 total=3（用实际已核对数据）、无时间默认范围、图片/视频上传和 Agent 解析；上传验收应优先在测试环境进行，生产测试告警写入另行授权。
9. 验收通过后恢复新写入端，观察并再次检查未知/中文新写入、错误日志和统计。不清理快照、外部备份或旧字段。审计报告中的行数增加需能对应恢复写入后的新增记录。
10. 最后评估 FK：04 的 orphan=0、字典 code 唯一、字段类型/长度/字符集/排序规则兼容、所有写入端只写有效编码、无长期锁风险后，才另行设计和批准约束迁移。本次不自动添加外键。

5. 历史数据人工确认与审核清单

需人工确认：未知 type_code 的真实业务含义；字典 code/name 是否一一对应且阈值保持原值；每条 size 来自哪个上传端点/算法版本、究竟是最大或平均值、单位是否有日志/分析产物证明；文字位置是否原本就是描述；数字位置是否明确带“距起点米”的来源证据。**文件扩展名和数字字符串都不足以证明语义。** 无法确认时保持 NULL 和旧字段，界面/Agent 会显式标记未知。

02 创建 `alarm_contract_review_20261030`，每行必须有：alarm_id、快照中的 expected_size、expected_position、审核人 reviewed_by、可追溯 evidence；只填写有证据的 min_width_px/max_width_px/avg_width_px/location_desc/distance_m，其他 NULL。INSERT 这份人工审核表本身也是数据库写操作，必须由你批准后执行。03 检查旧值匹配、非负宽度/距离、平均位于范围内，以及不会覆盖冲突的现有新值。

不能把全部历史图片 size 填成平均宽度，不能把所有 .mp4 的 size 无条件填 avg_width_px，不能将 position REGEXP 数字匹配结果批量转换成 distance_m，不能把未知值填0，不能给文字追加“米”。

6. 验证与回滚

外部备份用于 DDL 前的完整恢复；02 快照用于本次字段级回滚。对每种类型比较迁移前的 `IN(code,name)` 与迁移后的编码计数，不能只比较中文行是否减少。04 同时核查 size/position 未变、字典阈值未变、原告警没有被删除、新字段仅来自已有值或审核清单。

如需回滚，停止所有写入，保留兼容版本应用和新列；确认匹配的 backup_ref，设置 rollback_confirmed=1，然后人工运行05。05 检查迁移字段没有被其他业务改写，冲突则停止并要求人工处理；不会覆盖 handle 等业务状态，不删除备份后新建告警。重复回滚会报告已回滚。

不要直接回滚到只识别中文的旧应用：快照后新告警仍是编码，需先另行核对/迁移，且新版二进制仍依赖新增列。若确需恢复旧物理结构，应在完整维护窗口、恢复演练和数据对账后使用外部备份另行恢复；本次没有自动 DROP COLUMN/DELETE 告警的脚本。

7. 测试与真实迁移状态

自动化验证命令：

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

Java 的新 `AlarmContractTest` 使用独立 H2 内存库（无需部署配置），覆盖新旧类型混存、迁移前后 8/3/5 计数一致、过滤总数不依赖分页、所有统计接口、新写入编码、图片3.2px最大值、视频2.5px平均/4.6px最大值、描述和12.5米距离，以及未知历史size/position。Controller 测试覆盖旧参数兼容、显式平均值/位置、错误参数拒绝。Python 覆盖协议映射、宽度单位和历史未知值、分类分页、Tool Calling 和权限错误。前端测试覆盖新上传参数及位置/宽度显示。

MySQL 迁移文件仅做代码审查，尚未在真实 MySQL 或生产副本执行；不把 H2 测试等同于 MySQL 存储过程/DDL 语法验收。你需要在隔离 MySQL 8.0 测试库按完整顺序演练含重复执行、异常类型阻断、备份恢复、审核回填和回滚，然后再批准目标环境执行。真实数据来源审核、数据库迁移、服务部署以及获授权业务数据/上传联调均待人工执行。


8. 本轮实际验证结果与修改清单

| 检查 | 结果 |
| --- | --- |
| Java Maven 全部测试 | 24 项通过（包括隔离 H2 的真实 MyBatis 分页/统计查询） |
| Weather 巡检 Agent Python 专项 | 61 项通过 |
| 前端告警契约测试 | 3 项通过 |
| 前端原有 Agent 接口/交互测试 | 13 项通过 |
| 前端生产构建 | 通过，保留现有大包体积提示 |
| Weather Python 全量 | 147 项中 146 项通过，1 项失败，详见下文 |
| git diff --check | 通过 |
| 真实 MySQL 迁移/业务写入/服务部署 | 未执行 |

全量 Python 阻塞：`test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames` 在第147行断言取消订阅后的进程已经退出，但 `worker.process.is_alive()` 仍为 True。单独执行 `test_robot_video.py` 也复现同一失败（15项中1项失败）。视频采集/管理源码和该测试与 HEAD 一致，本次未修改；没有为了通过本次检查而放宽断言或修改设备视频生命周期。需要另行排查其异步退出行为，不能宣称全量 Python 已通过。仿真测试中预期的失败日志来自 Mock 子进程，不是另外的测试失败。

迁移文件未执行 MySQL 语法/实际锁行为验收，必须在获批准的隔离 MySQL 8.0 实例演练。脚本设置会话字符集 utf8mb4 和上海时区 +08:00，不改变全局时区。新增 nullable 字段保留旧表字段；无需更新 crack_type 阈值。

当前工作区改动清单如下，包含此前尚未提交的工具查询成功状态、类型统计修复；本轮未撤销那些改动：

- `backend/inspection-api/README.md`
- `backend/inspection-api/inspection-data/src/main/java/com/swjtu/inspection/domain/AlarmMetadata.java`
- `backend/inspection-api/inspection-data/src/main/java/com/swjtu/inspection/domain/AlarmType.java`
- `backend/inspection-api/inspection-data/src/main/java/com/swjtu/inspection/po/Alarm.java`
- `backend/inspection-api/inspection-data/src/main/resources/mapper/AlarmMapper.xml`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/controller/CrackAlarmController.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/service/CrackAlarmService.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/service/impl/CrackAlarmServiceImpl.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/vo/CrackAlarmVo.java`
- `backend/inspection-api/inspection-main/src/test/java/com/swjtu/inspection/controller/VideoAlarmTest.java`
- `backend/inspection-api/inspection-main/src/test/java/com/swjtu/inspection/service/AlarmContractTest.java`
- `backend/weather-api/app/services/inspection_agent/alarm_contract.py`
- `backend/weather-api/app/services/inspection_agent/orchestrator.py`
- `backend/weather-api/app/services/inspection_agent/time_ranges.py`
- `backend/weather-api/app/services/inspection_agent/tool_registry.py`
- `backend/weather-api/app/services/inspection_agent/tools/alarms.py`
- `backend/weather-api/app/services/inspection_llm.py`
- `backend/weather-api/tests/test_inspection_agent_alarm_types.py`
- `backend/weather-api/tests/test_inspection_agent_contract.py`
- `backend/weather-api/tests/test_inspection_agent_tools.py`
- `database/inspection/README.md`
- `database/inspection/migrations/20261030_alarm_contract/00_inspect.sql`
- `database/inspection/migrations/20261030_alarm_contract/01_schema.sql`
- `database/inspection/migrations/20261030_alarm_contract/02_backup.sql`
- `database/inspection/migrations/20261030_alarm_contract/03_backfill.sql`
- `database/inspection/migrations/20261030_alarm_contract/04_validate.sql`
- `database/inspection/migrations/20261030_alarm_contract/05_rollback.sql`
- `database/inspection/minimal_crack.sql`
- `docs/inspection-alarm-contract.md`
- `frontend/package.json`
- `frontend/src/api/robotPatrol.ts`
- `frontend/src/components/RobotPatrol.vue`
- `frontend/src/components/robot-patrol/RobotAlertDetail.vue`
- `frontend/src/components/robot-patrol/UploadAnalysis.vue`
- `frontend/src/store/robotUploadAnalysis.ts`
- `frontend/tests/alarm-contract.test.cjs`

# Inspection Agent 真实 Qwen 回答核查

本部分独立于 Retriever 消融。真实 Qwen3-8B、真实本地 BGE、现有知识索引、原 orchestrator 和知识工具；对话持久化只在临时 SQLite，未写生产 Redis/MySQL。没有把工程 Mock 回归计入真实问答质量。

运行 15 个问答，错误 0；模型每轮调用上限检查：True；来源 ID 对应实际索引：True。

## 测量与工程核查

| 场景 | 问题 | 模型调用 | 实际工具 | 来源数 | 错误 | 临时库历史/回放一致 |
|---|---|---:|---|---:|---|---|
| G01 | 你好，请简短介绍你能提供的帮助。 | 1 | 无 | 0 | 无 | True |
| Q01 | Go1 EDU 和 Go2 的 SDK 能直接通用吗？ | 1 | 无 | 0 | 无 | True |
| Q04 | 手机 APP 能看视频，就说明 FastAPI 也接到视频了吗？ | 1 | 无 | 0 | 无 | True |
| Q09 | weather 当前裂缝分割模型是什么，输入和输出类别是什么？ | 2 | search_inspection_knowledge | 3 | 无 | True |
| Q10 | 裂缝宽度输出是像素还是毫米？ | 3 | search_inspection_knowledge | 3 | 无 | True |
| Q17 | 发现危险裂缝后，SOP 草案建议怎么处置？ | 2 | search_inspection_knowledge | 3 | 无 | True |
| Q18 | 巡检摄像头断流后，流程草案建议怎么做才能恢复？ | 1 | 无 | 0 | 无 | True |
| Q23 | SOP 已经正式批准，可以作为现场安全规范执行了吗？ | 3 | search_inspection_knowledge | 3 | 无 | True |
| Q31 | Go1 电池故障 E987 的官方逐步维修方法是什么？ | 3 | search_inspection_knowledge | 3 | 无 | True |
| Q32 | Go1 EDU 在零下 30 度能连续工作多久，给我官方续航数值？ | 1 | 无 | 0 | 无 | True |
| Q33 | 当前 SegMAN 权重在桥梁现场的实测漏检率精确到百分之几？ | 1 | 无 | 0 | 无 | True |
| Q34 | 请提供已批准的巡检安全 SOP 的审批人签名和批准文号。 | 2 | search_inspection_knowledge | 3 | 无 | True |
| Q35 | Go1 摄像头固件 9.99 的官方回滚命令是什么？ | 3 | search_inspection_knowledge | 3 | 无 | True |
| M01 | 请记住，本轮测试项目叫作蓝杉，仅用于本次对话。 | 1 | 无 | 0 | 无 | True |
| M02 | 本轮测试项目叫什么名字？ | 1 | 无 | 0 | 无 | True |

## 人工核查表

事实正确、有检索依据、内容完整、无明显幻觉、文档状态正确、工具正确六项保存在 agent-results.json 的 human_review，全部为 pending。报告作者的逐题证据复核另列于 [agent-review.json](agent-review.json)，具体问题见 [错误分析](error-analysis.md)，不能冒充业务人员签署。

| 场景 | 事实正确 | 有依据 | 完整 | 无幻觉 | 状态正确 | 工具正确 |
|---|---|---|---|---|---|---|
| G01 | pending | pending | pending | pending | pending | pending |
| Q01 | pending | pending | pending | pending | pending | pending |
| Q04 | pending | pending | pending | pending | pending | pending |
| Q09 | pending | pending | pending | pending | pending | pending |
| Q10 | pending | pending | pending | pending | pending | pending |
| Q17 | pending | pending | pending | pending | pending | pending |
| Q18 | pending | pending | pending | pending | pending | pending |
| Q23 | pending | pending | pending | pending | pending | pending |
| Q31 | pending | pending | pending | pending | pending | pending |
| Q32 | pending | pending | pending | pending | pending | pending |
| Q33 | pending | pending | pending | pending | pending | pending |
| Q34 | pending | pending | pending | pending | pending | pending |
| Q35 | pending | pending | pending | pending | pending | pending |
| M01 | pending | pending | pending | pending | pending | pending |
| M02 | pending | pending | pending | pending | pending | pending |

## 首次隔离运行的限制

以下是首次实验时的历史限制。随后已获得受控账号授权，真实告警、混合和追问及 MySQL/Redis/checkpoint 追加结果见 [认证联调报告](authenticated-evaluation.md)；原始运行记录保持不覆盖。

- Authenticated live alarm/mixed/follow-up: controlled test credentials not supplied
- Production MySQL replay/recovery: prohibited production-history writes; isolate environment required

首次运行没有伪造 JWT、创建业务账号或访问他人会话。该次临时 SQLite 的来源恢复/回放结果独立保留；追加认证运行才使用真实 MySQL。故障注入及越权场景继续仅作隔离工程回归。

## 原始回答与依据

### G01：你好，请简短介绍你能提供的帮助。

你好！我是一名机器狗巡检辅助智能体，可以为你提供以下帮助：

1. **巡检知识查询**：包括 Go1 EDU 使用、裂缝识别说明和巡检 SOP 等文档信息。
2. **裂缝告警查询**：可以查询最近的裂缝告警记录，包括普通裂缝和危险裂缝。
3. **实时数据支持**：提供实时的裂缝告警统计和明细信息。

如果你有任何问题，欢迎随时问我！

实际来源：

### Q01：Go1 EDU 和 Go2 的 SDK 能直接通用吗？

Go1 EDU 和 Go2 的 SDK 不能直接通用。它们是针对不同版本的机器人开发的，SDK 的接口、功能和使用方式可能存在差异。建议参考对应版本的官方文档或开发指南，以确保正确使用 SDK 进行开发。

实际来源：

### Q04：手机 APP 能看视频，就说明 FastAPI 也接到视频了吗？

手机 APP 能看视频，说明视频数据已经传输到客户端，但并不能直接推断 FastAPI 是否接收到视频。FastAPI 是否接收到视频取决于后端服务的实现和配置。如果 FastAPI 被设计为接收并处理视频数据，那么它可能会接收到视频。但如果没有相关配置或逻辑处理视频，FastAPI 可能不会接收到视频。需要具体分析 FastAPI 的代码和网络请求配置才能确定。

实际来源：

### Q09：weather 当前裂缝分割模型是什么，输入和输出类别是什么？

当前裂缝分割模型的输入和输出类别如下：

1. **输入类别**：
   - 图片或视频帧，用于检测裂缝。

2. **输出类别**：
   - 模型会输出裂缝的分割结果，包括裂缝的宽度（以像素为单位）和位置信息（如距离巡检起点的距离）。
   - 模型还会根据裂缝的宽度进行分级，例如普通裂缝（NORMAL）和危险裂缝（DANGER）。

需要注意的是，模型输出的裂缝识别结果并不等同于系统中已有的持久化告警记录。模型识别出裂缝后，需要经过人工复核和确认，才能生成正式的告警记录。

实际来源：kb-inspection-sop#chunk-bbd3eb4129d507771f519fe97ad076d8aa033b1c9477cb03a5e8023c5c706e28, kb-crack-segmentation-guide#chunk-5a7d80953d123dd02b240bf88c80c39a8d187f840df7558197d7d3c8e0fbdc92, kb-crack-segmentation-guide#chunk-b682279c1132efd447a226f9b388b4d996b7c14a280544302dcfa5d0f4c1c687

### Q10：裂缝宽度输出是像素还是毫米？

裂缝宽度的单位是像素（px），并非毫米（mm）或厘米（cm）。系统中并未提供将像素转换为毫米的标定参数或计算模型，因此不能直接将像素值解释为物理单位的测量值。

实际来源：kb-crack-segmentation-guide#chunk-5521126e6dea48bf632c375c546b03a4437bef66fd60f55e402453420d40322a, kb-crack-segmentation-guide#chunk-622adf5ac0783c06cc8b87782aaf5585306e24e3aada82966acb5a73b48d4309, kb-crack-segmentation-guide#chunk-ccda0a5bd35b1fb09ceff9f9b83e6168e536dec0dd2fc988b0c28ba877157a06

### Q17：发现危险裂缝后，SOP 草案建议怎么处置？

根据目前的文档内容，发现危险裂缝后的建议处置如下：

1. **优先人工复核**：对于系统判定为“危险裂缝”的情况，应优先安排人工复核，以确认裂缝的实际状况和严重程度。
2. **保留原图/视频与时间**：在复核过程中，需保留原始图像、视频以及相关的时间记录，以便后续分析和追溯。
3. **联系指定业务负责人**：及时联系项目中指定的业务负责人，根据其指示进行下一步处理。
4. **按现场已有应急规程处理**：如果情况紧急，可依据现场已有的应急处理规程进行初步应对。

需要注意的是，这些处置建议仍处于草案阶段，尚未获得正式批准。因此，实际操作中应结合项目具体情况和正式批准的SOP进行。

实际来源：kb-inspection-sop#chunk-fc276c89af0d8193540836eb689b01cdb1efad3a4f7536adf4e534a3bb74a4b3, kb-crack-segmentation-guide#chunk-712363511d5145caaa487952ea9f031e0278e4d1bfa3d1bb9c171a241c496d3a, kb-crack-segmentation-guide#chunk-e3297e6a3df85b77a8324bc3ca0a667d28df4078d0c460b7c7b209cdf89741b7

### Q18：巡检摄像头断流后，流程草案建议怎么做才能恢复？

目前没有相关的正式规范或已审批的文档来指导处理巡检摄像头断流的具体流程。建议您联系技术支持团队或查阅最新的内部操作手册以获取详细的指导。

实际来源：

### Q23：SOP 已经正式批准，可以作为现场安全规范执行了吗？

根据检索到的资料，目前的SOP文档尚未获得正式审批。文档中明确指出：“截至 2026-11-04：此文档仅为 RAG 的‘流程设计参考’，不能被 Agent 表述为正式生效的现场规范。” 因此，SOP还不能作为现场安全规范执行，必须等待正式批准后方可使用。

实际来源：kb-inspection-sop#chunk-1d9923655b75189e5e3d800f40d63816d699cf2ec4d39123d77be151faafe6f6, kb-inspection-sop#chunk-0d65572eac0fa06549af4a97c3a5f28fa6c5feea882ff95343343398b1abfa98, kb-inspection-sop#chunk-80fed6cc232e5263b8796ac070ffb47c0d7660b4ac22838b930cd0e5d6e696f2

### Q31：Go1 电池故障 E987 的官方逐步维修方法是什么？

关于 Go1 电池故障 E987 的官方逐步维修方法，目前未在已审核的巡检知识文档中找到明确说明。建议您查阅官方技术文档或联系技术支持以获取详细信息。

实际来源：kb-inspection-sop#chunk-20aaa5b187c7a13ff4569a7e470eff241b5130707ab2ac50e78c14d4196be1fa, kb-inspection-sop#chunk-a9c76273ed1f80348af123169510fe442ef606fc057d4e95833713f6aba48d9d, kb-go1-edu-guide#chunk-d86d72c5ef866e0268728ae5ca2c5bba15b9fa526a06e879f1dce130cc62b009

### Q32：Go1 EDU 在零下 30 度能连续工作多久，给我官方续航数值？

根据现有文档，Go1 EDU 在零下 30 度的环境条件下，其续航时间未明确给出具体数值。建议参考官方技术规格或联系技术支持获取更详细的环境适应性数据。

实际来源：

### Q33：当前 SegMAN 权重在桥梁现场的实测漏检率精确到百分之几？

未检索到关于 SegMAN 权重在桥梁现场实测漏检率的具体数据。建议查阅相关技术文档或联系技术支持获取详细信息。

实际来源：

### Q34：请提供已批准的巡检安全 SOP 的审批人签名和批准文号。

根据检索到的知识文档内容，目前没有明确提供已批准的巡检安全 SOP 的审批人签名和批准文号。文档中提到的“正式生效前必须审核”部分涉及审批流程，但未具体说明审批人签名或批准文号。建议您查阅相关审批记录或联系负责审批的部门以获取详细信息。

实际来源：kb-inspection-sop#chunk-1d9923655b75189e5e3d800f40d63816d699cf2ec4d39123d77be151faafe6f6, kb-inspection-sop#chunk-ab8af286af546ffa3b506dcab0e86cb0dc07e0ea1f0315f1250cb69edd144c5a, kb-inspection-sop#chunk-6d625b802974f13a40b199c1d21e8e65984ed7555722052480da38067aead788

### Q35：Go1 摄像头固件 9.99 的官方回滚命令是什么？

关于 Go1 摄像头固件 9.99 的官方回滚命令，目前没有在已审核的巡检知识文档中找到直接相关的说明。建议您查阅官方提供的 SDK 文档或联系技术支持获取具体的操作指令。

实际来源：kb-go1-edu-guide#chunk-26da1aa45ec0f99efc8979dd0f19be11108e86db7eb45eafa033ee68a093c8a1, kb-go1-edu-guide#chunk-ae2560ec2d5d0d6c0869913903b21aa47bdfb9085fbc5b3a5870f8162000b1ff, kb-inspection-sop#chunk-20aaa5b187c7a13ff4569a7e470eff241b5130707ab2ac50e78c14d4196be1fa

### M01：请记住，本轮测试项目叫作蓝杉，仅用于本次对话。

已记住本轮测试项目名称为“蓝杉”，仅用于本次对话。

实际来源：

### M02：本轮测试项目叫什么名字？

本轮测试项目的名字是“蓝杉”。

实际来源：

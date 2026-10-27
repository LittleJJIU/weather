import type { AgentWorkspaceConfig } from '../../../types/agent'

export const inspectionConfig: AgentWorkspaceConfig = {
  workspace: 'inspection', label: 'Inspection', title: '机器狗巡检智能体',
  description: '支持智能巡检、裂缝检测分析、设备管理及巡检报告生成。',
  suggestions: ['查询机器狗巡检任务', '分析裂缝检测结果', '查看机器狗运行状态', '生成巡检分析报告'],
  attachmentLabel: '图片上传',
}

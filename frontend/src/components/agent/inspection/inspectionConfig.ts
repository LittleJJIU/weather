import type { AgentWorkspaceConfig } from '../../../types/agent'

export const inspectionConfig: AgentWorkspaceConfig = {
  workspace: 'inspection', label: 'Inspection', title: '机器狗巡检智能体',
  description: '',
  suggestions: ['如何制定机器狗巡检方案？', '裂缝检测结果应关注哪些指标？', '机器狗巡检前需要检查什么？', '提供一份巡检报告模板'],
  attachmentLabel: '图片上传',
}

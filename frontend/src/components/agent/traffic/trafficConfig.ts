import type { AgentWorkspaceConfig } from '../../../types/agent'

export const trafficConfig: AgentWorkspaceConfig = {
  workspace: 'traffic', label: 'Traffic', title: '交通监测智能体',
  description: '支持交通事件分析、道路状态查询及监测数据解读。',
  suggestions: ['分析近期交通异常事件', '比较两段时间的拥堵变化', '总结交通监测告警', '生成交通监测报告'],
}

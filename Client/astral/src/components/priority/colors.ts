import type { Component } from '../../lib/types'

// Cool colours only, so score parts never look like a hazard (grey/green/brown), an overdue
// state (red) or an action (yellow). The legend and the bar's label carry the meaning too.
export const COMPONENT_COLORS: Record<Component, string> = {
  safety: '#1E3A5F',
  usage: '#3A6EA5',
  severity: '#7FB7E6',
  predicted: '#6A4C93',
  recurrence: '#B48EAE',
  criticality: '#4E5D6C',
  sla: '#A3195B',
}

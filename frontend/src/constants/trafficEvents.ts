export interface ViolationType {
  code: string;
  name: string;
  shortName: string;
  color: string;
  aliases: string[];
}

// Keep this list aligned with backend/weather-api/app/core/event_types.py.
export const VIOLATION_TYPES: ViolationType[] = [
  {
    code: 'speeding',
    name: '超速行驶',
    shortName: '超速',
    color: '#f43f5e',
    aliases: ['超速'],
  },
  {
    code: 'wrong_way',
    name: '逆行',
    shortName: '逆行',
    color: '#8b5cf6',
    aliases: [],
  },
  {
    code: 'illegal_lane_change',
    name: '违规变道',
    shortName: '违规变道',
    color: '#f59e0b',
    aliases: [],
  },
  {
    code: 'illegal_parking',
    name: '违规停车',
    shortName: '违规停车',
    color: '#0ea5e9',
    aliases: ['车辆违规停车'],
  },
];

export function violationValues(counts: Record<string, unknown>): number[] {
  return VIOLATION_TYPES.map((eventType) => {
    for (const key of [eventType.name, ...eventType.aliases]) {
      if (counts[key] !== undefined && counts[key] !== null) {
        return Number(counts[key]) || 0;
      }
    }
    return 0;
  });
}


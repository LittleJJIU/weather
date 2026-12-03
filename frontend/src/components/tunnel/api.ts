import request from '../../utils/request';
import type { TunnelStatus } from './types';
export const getTunnelStatus = (): Promise<TunnelStatus> => request.get('/api/v1/tunnel/status');

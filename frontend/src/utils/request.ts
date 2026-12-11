import axios from 'axios'
import { expireSession, jwtExpired, needsRefresh, refreshAccessToken, sessionEpoch, sessionIdentity } from './authSession'

const service = axios.create({ baseURL: '', timeout: 5000, withCredentials: true })
const authEndpoint = (url = '') => /\/auth\/(login|refresh|logout)$/.test(url)

export async function attachAccessToken(config: any) {
    if (authEndpoint(config.url)) return config
    const epoch = sessionEpoch()
    if (config._authEpoch !== undefined && config._authEpoch !== epoch) throw new axios.CanceledError('登录会话已改变')
    config._authEpoch = epoch
    let token = localStorage.getItem('token') || ''
    const identity = sessionIdentity(token)
    if (token && needsRefresh(token)) {
        try {
            token = await refreshAccessToken(token)
        } catch (error) {
            const timedOut = axios.isAxiosError(error) && ['ECONNABORTED', 'ETIMEDOUT'].includes(error.code ?? '')
            if (!timedOut || jwtExpired(token) || localStorage.getItem('token') !== token) throw error
            // Proactive refresh can fail while the existing access token is still valid.
            // The server still checks that token, and any 401 follows the normal refresh path.
        }
    }
    if (sessionEpoch() !== epoch || (identity && sessionIdentity(token) !== identity)) throw new axios.CanceledError('登录会话已改变')
    if (token) config.headers.Authorization = 'Bearer ' + token
    return config
}

export async function handleRequestError(error: any, client: any = service): Promise<any> {
    const config = error.config || error.response?.config
    const sent = config?.headers?.Authorization
    if (error.response?.status !== 401 || !config || authEndpoint(config.url) || typeof sent !== 'string' || !sent.startsWith('Bearer ')) throw error
    const old = sent.slice(7), current = localStorage.getItem('token') || ''
    if (!current || sessionIdentity(old) !== sessionIdentity(current) ||
        (config._authEpoch !== undefined && config._authEpoch !== sessionEpoch())) throw error
    if (config._authRetried) { expireSession(current); throw error }
    config._authRetried = true
    const epoch = sessionEpoch()
    const next = current !== old ? current : await refreshAccessToken(old)
    if (sessionEpoch() !== epoch || sessionIdentity(next) !== sessionIdentity(old)) throw new axios.CanceledError('登录会话已改变')
    config.headers.Authorization = 'Bearer ' + next
    return client.request(config)
}
service.interceptors.request.use(attachAccessToken)
service.interceptors.response.use(response => response.data, error => handleRequestError(error))
export default service

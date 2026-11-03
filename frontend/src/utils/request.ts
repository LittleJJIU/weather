import axios from 'axios'
import { expireSession, jwtExpired } from './authSession'

export const handleRequestError = (error: any) => {
    if (error.response?.status === 401) {
        const sent = error.config?.headers?.Authorization || error.response?.config?.headers?.Authorization
        if (typeof sent === 'string' && sent.startsWith('Bearer ')) expireSession(sent.slice(7))
    }
    return Promise.reject(error)
}

// Create axios instance
const service = axios.create({
    baseURL: '', // If proxy is used in vite
    timeout: 5000 // Request timeout
})

// Request interceptor
service.interceptors.request.use(
    config => {
        // Attach token if exists
        const token = localStorage.getItem('token')
        if (token && config.url !== '/api/v1/auth/login') {
            if (jwtExpired(token)) {
                expireSession(token)
                return Promise.reject(new axios.CanceledError('登录已过期'))
            }
            config.headers['Authorization'] = 'Bearer ' + token
        }
        return config
    },
    error => {
        console.log(error)
        return Promise.reject(error)
    }
)

// Response interceptor
service.interceptors.response.use(
    response => {
        return response.data
    },
    handleRequestError
)

export default service

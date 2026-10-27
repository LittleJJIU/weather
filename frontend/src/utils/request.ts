import axios from 'axios'

export const handleRequestError = (error: any) => {
    if (error.response?.status === 401) {
        localStorage.removeItem('token')
        if (window.location.pathname !== '/login') {
            const redirect = window.location.pathname + window.location.search + window.location.hash
            window.location.replace('/login?redirect=' + encodeURIComponent(redirect))
        }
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
        if (token) {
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

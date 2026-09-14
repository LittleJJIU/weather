import axios from 'axios'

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
    error => {
        if (error.response && error.response.status === 401) {
            // Handle unauthorized (e.g., clear token and redirect to login)
            localStorage.removeItem('token')
            window.location.href = '/login'
        }
        return Promise.reject(error)
    }
)

export default service

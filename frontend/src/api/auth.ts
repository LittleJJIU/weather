import request from '../utils/request'

export const login = (data: any) => {
    // Use URLSearchParams since OAuth2PasswordRequestForm expects form data
    const params = new URLSearchParams()
    params.append('username', data.username)
    params.append('password', data.password)

    return request({
        url: '/api/v1/auth/login',
        method: 'post',
        data: params,
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded'
        }
    })
}

export const getUserInfo = () => {
    return request({
        url: '/api/v1/auth/me',
        method: 'get'
    })
}

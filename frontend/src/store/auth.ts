import { defineStore } from 'pinia'
import { login, getUserInfo } from '../api/auth'

export const useAuthStore = defineStore('auth', {
    state: () => ({
        token: localStorage.getItem('token') || '',
        user: null as any
    }),

    getters: {
        isAuthenticated: (state) => !!state.token
    },

    actions: {
        async handleLogin(loginForm: any) {
            try {
                const res: any = await login(loginForm)
                this.token = res.access_token
                localStorage.setItem('token', res.access_token)
                await this.fetchUserInfo()
                return true
            } catch (error) {
                console.error('Login failed', error)
                return false
            }
        },

        async fetchUserInfo() {
            if (!this.token) return
            try {
                const res = await getUserInfo()
                this.user = res
            } catch (error) {
                console.error('Fetch user info failed', error)
                this.logout()
            }
        },

        logout() {
            this.token = ''
            this.user = null
            localStorage.removeItem('token')
            window.location.href = '/login'
        }
    }
})

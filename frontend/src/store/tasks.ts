import { defineStore } from 'pinia'
import axios from 'axios'

const API_Base = 'http://localhost:8000/api/v1'

// Define interfaces for our data for better type-safety
interface Video {
    id: number;
    filename: string;
    file_path: string;
    duration: number;
    upload_time: string;
}

interface Task {
    id: number;
    task_type: string;
    status: string;
    created_at: string;
    result_video_path?: string;
    meta_data?: any;
    source_video_id?: number;
}

interface TaskCreatePayload {
    task_type: 'SimToDetect' | 'RealToSim';
    meta_data?: any;
    source_video_id?: number;
}


export const useTaskStore = defineStore('tasks', {
    state: () => ({
        tasks: [] as Task[],
        videos: [] as Video[], // Added state for videos
        currentTask: null as Task | null,
        loading: false,
        error: null as string | null,
    }),
    actions: {
        async fetchTasks() {
            this.loading = true
            try {
                const response = await axios.get<Task[]>(`${API_Base}/tasks`)
                this.tasks = response.data
            } catch (err) {
                this.error = 'Failed to fetch tasks'
                console.error(err)
            } finally {
                this.loading = false
            }
        },
        async fetchTask(id: number) {
            this.loading = true
            try {
                const response = await axios.get<Task>(`${API_Base}/tasks/${id}`)
                this.currentTask = response.data
            } catch (err) {
                this.error = 'Failed to fetch task'
                console.error(err)
            } finally {
                this.loading = false
            }
        },
        async fetchVideos() {
            this.loading = true
            try {
                const response = await axios.get<Video[]>(`${API_Base}/videos`)
                this.videos = response.data
            } catch (err) {
                this.error = 'Failed to fetch videos'
                console.error(err)
            } finally {
                this.loading = false
            }
        },
        async createTask(payload: TaskCreatePayload) {
            try {
                const response = await axios.post<Task>(`${API_Base}/tasks`, payload)
                this.tasks.push(response.data)
                return response.data
            } catch (err) {
                this.error = 'Failed to create task'
                throw err
            }
        },
        async startSimulation(id: number) {
            try {
                await axios.post(`${API_Base}/tasks/${id}/start`)
                // Optimistic update
                const task = this.tasks.find(t => t.id === id)
                if (task) task.status = 'Running'
                if (this.currentTask && this.currentTask.id === id) this.currentTask.status = 'Running'
            } catch (err) {
                console.error(err)
                throw err
            }
        },
        async stopSimulation(id: number) {
            try {
                await axios.post(`${API_Base}/tasks/${id}/stop`)
                const task = this.tasks.find(t => t.id === id)
                if (task) task.status = 'Completed'
                if (this.currentTask && this.currentTask.id === id) this.currentTask.status = 'Completed'
            } catch (err) {
                console.error(err)
                throw err
            }
        }
    },
})

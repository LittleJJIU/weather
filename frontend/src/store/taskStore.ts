import { defineStore } from 'pinia';
import axios from 'axios';

export const useTaskStore = defineStore('task', {
  state: () => ({
    tasks: [] as any[],
  }),
  actions: {
    async fetchTasks() {
      const res = await axios.get('/api/v1/tasks');
      this.tasks = res.data;
    },
    async deleteTask(id: string) {
      await axios.delete(`/api/v1/tasks/${id}`);
      this.fetchTasks();
    },
  },
});

import { createRouter, createWebHistory } from 'vue-router'

import HealthCheckImportView from '@/views/HealthCheckImportView.vue'
import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/health-check-import', name: 'health-check-import', component: HealthCheckImportView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router

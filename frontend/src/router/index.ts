import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import SigningView from '@/views/SigningView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 审签委派是独立的业务页，必须先于动态 :moduleKey 匹配。
    { path: '/signing', name: 'signing', component: SigningView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router

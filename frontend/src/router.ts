import { createRouter, createWebHistory } from 'vue-router'

import { useAuth } from '@/composables/useAuth'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue'), meta: { public: true } },
    { path: '/reset-password', name: 'reset-password', component: () => import('@/views/ResetPasswordView.vue'), meta: { public: true, openToSignedIn: true } },
    { path: '/verify-email', name: 'verify-email', component: () => import('@/views/VerifyEmailView.vue'), meta: { public: true, openToSignedIn: true } },
    { path: '/privacy', name: 'privacy', component: () => import('@/views/PrivacyView.vue'), meta: { public: true, openToSignedIn: true } },
    { path: '/', name: 'dashboard', component: () => import('@/views/DashboardView.vue') },
    { path: '/voice', name: 'voice', component: () => import('@/views/VoiceCallView.vue') },
    { path: '/video', name: 'video', component: () => import('@/views/VideoInterviewView.vue') },
    { path: '/scenes', name: 'scenes', component: () => import('@/views/ScenesView.vue') },
    // 旧入口兼容：跳到场景页的「我的」页签。
    { path: '/my-scenes', redirect: { name: 'scenes', query: { tab: 'mine' } } },
    { path: '/scripts', name: 'scripts', component: () => import('@/views/ScriptStudioView.vue') },
    { path: '/scripts/saved', name: 'saved-scripts', component: () => import('@/views/SavedScriptsView.vue') },
    { path: '/favorites', name: 'favorites', component: () => import('@/views/FavoritesView.vue') },
    { path: '/history', name: 'training-history', component: () => import('@/views/TrainingHistoryView.vue') },
    // 旧「错题」入口已并入脚本工坊。
    { path: '/mistakes', redirect: '/scripts' },
    { path: '/profile', name: 'profile', component: () => import('@/views/ProfileView.vue') },
    { path: '/training/:id', name: 'training', component: () => import('@/views/TrainingView.vue') },
    { path: '/report/:id', name: 'report', component: () => import('@/views/ReportView.vue') },
    { path: '/plan-lesson', name: 'plan-lesson', alias: '/legacy-lesson', component: () => import('@/views/LegacyLessonView.vue') },
    { path: '/plans', name: 'training-plans', component: () => import('@/views/TrainingPlansView.vue') },
    { path: '/plans/:id', name: 'training-plan', component: () => import('@/views/TrainingPlanView.vue') },
    { path: '/admin', name: 'admin', component: () => import('@/views/AdminView.vue'), meta: { admin: true } },
    { path: '/admin/learners/:id', name: 'admin-learner', component: () => import('@/views/LearnerReportView.vue'), meta: { admin: true } },
    // 未匹配的路径统一回首页。
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  // 路由切换后回到页面顶部。
  scrollBehavior: () => ({ top: 0 }),
})

// 全局前置守卫：先恢复登录态，再按公开页 / 需登录 / 管理员三类规则决定放行或重定向。
router.beforeEach(async (to) => {
  const auth = useAuth()
  // 首次进入时登录态还没恢复，先等一次，避免把已登录用户误判成游客。
  if (!auth.initialized.value) await auth.restore()
  if (to.meta.public) {
    // 重置密码、邮箱验证等页面允许已登录用户进入。
    if (to.meta.openToSignedIn) return true
    // 其余公开页（如登录页）已登录时按角色送回各自首页。
    return auth.user.value ? { name: auth.user.value.role === 'ADMIN' ? 'admin' : 'dashboard' } : true
  }
  // 需要登录的页面：没有用户就带上原路径去登录页。
  if (!auth.user.value) return { name: 'login', query: { redirect: to.fullPath } }
  // 管理员页面只对 ADMIN 开放。
  if (to.meta.admin && auth.user.value.role !== 'ADMIN') return { name: 'dashboard' }
  // 管理员误入学员页面时统一拉回管理台。
  if (auth.user.value.role === 'ADMIN' && to.name !== 'admin' && to.name !== 'profile' && to.name !== 'admin-learner') return { name: 'admin' }
  return true
})

export default router


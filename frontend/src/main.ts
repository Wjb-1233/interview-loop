import { createApp } from 'vue'

import App from './App.vue'
import router from './router'
import './assets/main.css'
import './assets/polish.css'
import { installErrorReporting, reportClientError } from './lib/errorReporting'

// 先装全局错误上报，后续初始化过程中的异常也能被采集。
installErrorReporting()

const app = createApp(App)
// Vue 渲染与生命周期内的异常统一上报，同时保留控制台输出便于排查。
app.config.errorHandler = (error, _instance, info) => {
  reportClientError(error, `vue.${info}: `)
  console.error(error)
}
app.use(router)
// Do not expose logout until the initial authenticated route is known.
// 等首个路由守卫解析完登录态再挂载，避免先渲染出错误页面。
void router.isReady().then(() => app.mount('#app'))

// 刷新令牌失效时统一回到登录页，避免每个页面各自弹「缺少刷新令牌」
window.addEventListener('auth:expired', () => {
  // 已经在登录页就不重复跳转。
  if (router.currentRoute.value.name === 'login') return
  // 带上当前路径，重新登录后回到中断的位置。
  void router.replace({ name: 'login', query: { redirect: router.currentRoute.value.fullPath } })
})

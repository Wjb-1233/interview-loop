<script setup lang="ts">
import { computed } from 'vue'

import type { AdminUserRecord } from '@/lib/types'

const props = defineProps<{ users: AdminUserRecord[]; busyId: string; requests?: Array<{ id: string; name: string; email: string; createdAt: string | null }> }>()
// 事件契约：update 启用/停用（父级 PATCH /admin/users/:id），reset 重置密码，resolveRequest/dismissRequest 处理学员自助重置申请
const emit = defineEmits<{
  update: [user: AdminUserRecord, patch: { active?: boolean }]
  reset: [user: AdminUserRecord]
  resolveRequest: [item: { id: string; name: string }]
  dismissRequest: [item: { id: string }]
}>()

// 只列学员：管理员账号唯一且不在本面板管理，过滤后会同时用于计数和表格
const students = computed(() => props.users.filter((user) => user.role !== 'ADMIN'))
</script>

<template>
  <!-- 学员名单面板：数据由父级 GET /admin/users 拉取后传入，组件只展示并向上抛事件，不发请求 -->
  <section class="panel table-panel">
    <header>
      <div>
        <p class="eyebrow">学员账号</p>
        <h2>学员名单</h2>
        <p class="panel-hint">学员自行注册后自动出现在这里；管理员账号唯一，不在此管理。</p>
      </div>
      <!-- 头部账号数：过滤后的学员数量，不含管理员 -->
      <span class="count">{{ students.length }} 个账号</span>
    </header>
    <!-- 待处理申请区：数据来自 GET /admin/password-requests；旧版后端没有该接口时父级传空数组，整块不渲染 -->
    <div v-if="props.requests && props.requests.length" class="requests-block">
      <p class="requests-title">待处理的密码重置申请（{{ props.requests.length }}）</p>
      <!-- 单条申请行；两个操作按钮都用 busyId 锁行，避免对同一条申请重复点击 -->
      <div v-for="item in props.requests" :key="item.id" class="request-row">
        <span class="request-name">{{ item.name }}</span>
        <span class="request-email">{{ item.email }}</span>
        <!-- 入口「重置并生成临时密码」：emit 后由父级 POST /admin/password-requests/:id/resolve，成功后弹窗展示一次性密码 -->
        <button class="button compact" type="button" :disabled="busyId === item.id" @click="emit('resolveRequest', item)">重置并生成临时密码</button>
        <!-- 入口「忽略」：emit 后由父级 POST /admin/password-requests/:id/dismiss，申请随即从列表消失 -->
        <button class="text-btn" type="button" :disabled="busyId === item.id" @click="emit('dismissRequest', item)">忽略</button>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead><tr><th>学员</th><th>邮箱</th><th>加入时间</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>
          <!-- 学员行；两个操作都按 busyId 判断禁用，保证同一时刻只处理一个账号 -->
          <tr v-for="user in students" :key="user.id">
            <td>{{ user.displayName }}</td>
            <td>{{ user.email }}</td>
            <!-- 加入时间：后端给 ISO 字符串，这里只取日期并按中文格式展示 -->
            <td>{{ new Date(user.createdAt).toLocaleDateString('zh-CN') }}</td>
            <!-- 状态标签映射后端 active；停用时加 inactive 类转为红色，与按钮文案一致 -->
            <td><span class="tag" :class="{ inactive: !user.active }">{{ user.active ? '启用' : '已停用' }}</span></td>
            <td class="actions">
              <!-- 入口「停用/恢复账号」：emit 时传取反后的 active，父级 PATCH 成功后重拉列表；按钮文案随当前状态切换 -->
              <button class="button secondary compact" type="button" :disabled="busyId === user.id" @click="emit('update', user, { active: !user.active })">
                {{ user.active ? '停用账号' : '恢复账号' }}
              </button>
              <!-- 入口「重置密码」：管理员强制重置，父级会先弹二次确认（会踢掉该用户登录态），成功后再展示临时密码 -->
              <button class="text-btn" type="button" :disabled="busyId === user.id" @click="emit('reset', user)">重置密码</button>
            </td>
          </tr>
        </tbody>
      </table>
      <!-- 空态：还没有任何学员注册时提示，与「申请区为空」互不影响 -->
      <p v-if="!students.length" class="empty">还没有学员注册。</p>
    </div>
  </section>
</template>

<style scoped>
.table-panel { overflow: hidden; }
header { padding: 24px 24px 18px; display:flex; justify-content:space-between; align-items:flex-start; gap:16px; }
h2 { margin:0; font:600 22px var(--font-ui); }
.panel-hint { margin: 8px 0 0; color: var(--text-3); font-size: 12px; max-width: 62ch; line-height: 1.7; }
.count { color: var(--text-3); font-size: 12px; white-space: nowrap; padding-top: 6px; }
.table-wrap { overflow:auto; }
table { width:100%; border-collapse:collapse; }
th,td { padding:12px 18px; border-top:1px solid var(--divider); text-align:left; font-size:12px; white-space:nowrap; }
th { color:var(--text-3); background:var(--bg-2); }
tbody tr:hover { background: var(--overlay-1); }
.actions { display: flex; align-items: center; gap: 12px; }
.text-btn { padding: 0; border: 0; background: none; color: var(--text-3); font-size: 12px; cursor: pointer; }
.text-btn:hover { color: var(--text); }
.compact { min-height:32px; padding:5px 9px; font-size:12px; }
.empty { padding: 26px; color: var(--text-3); }
.tag { padding: 2px 8px; border: 1px solid var(--border); border-radius: 4px; color: var(--text-2); font-size: 11px; }
.inactive { color:#cf9a92; border-color: rgba(248,113,113,.3); background:rgba(248,113,113,.1); }

@media (max-width: 900px) {
  header { flex-direction: column; }
}
</style>

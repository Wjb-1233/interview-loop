<script setup lang="ts">
import { computed, onMounted, reactive, shallowRef } from 'vue'
import { useRouter } from 'vue-router'

import { useAuth } from '@/composables/useAuth'
import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope } from '@/lib/types'

const auth = useAuth()
const router = useRouter()

// 资料表单草稿：从当前用户初始化，编辑期不回写 auth，方便用 dirty 判断有无改动
const form = reactive({ displayName: auth.user.value?.displayName ?? '', bio: auth.user.value?.bio ?? '' })
// 保存资料：请求中锁、成功提示、失败文案
const saving = shallowRef(false)
const notice = shallowRef('')
const error = shallowRef('')

// 头像上传状态：请求中锁、成功提示、失败文案
const avatarBusy = shallowRef(false)
const avatarNotice = shallowRef('')
const avatarError = shallowRef('')
// GET /auth/me/stats 的结果；管理员不展示，取不到时为 null
const stats = shallowRef<{ finishedSessions: number; averageScore: number | null; lastEvaluatedAt: string | null } | null>(null)

// 改密码表单（当前口令、新口令、确认）及其提交状态
const password = reactive({ current: '', next: '', confirm: '' })
const passwordBusy = shallowRef(false)
const passwordNotice = shallowRef('')
const passwordError = shallowRef('')

// 角色派生值：管理员只维护资料与密码，不显示学员专属区块
const isAdmin = computed(() => auth.user.value?.role === 'ADMIN')
// 展示用派生值：角色中文名、头像首字母兜底、头像地址
const roleLabel = computed(() => isAdmin.value ? '管理员' : '训练学员')
const initial = computed(() => auth.user.value?.displayName?.slice(0, 1) ?? '?')
const avatar = computed(() => auth.user.value?.avatar ?? '')
// 最近评分时间格式化成“月-日”，空值显示破折号
const lastEvaluated = computed(() => {
  const value = stats.value?.lastEvaluatedAt
  return value ? new Date(value).toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' }) : '—'
})
// 介绍字数计数，与下方 500 字上限提示配套
const bioLength = computed(() => form.bio.trim().length)
// 有无未保存改动：与 auth 里的当前值逐字段比较，驱动「未保存」状态位
const dirty = computed(() => form.displayName.trim() !== (auth.user.value?.displayName ?? '') || form.bio.trim() !== (auth.user.value?.bio ?? ''))

// 拉取训练统计；管理员不需要，失败也静默（统计只是补充信息）
onMounted(async () => {
  // 管理员没有学员统计，直接跳过请求
  if (isAdmin.value) return
  try {
    // GET /auth/me/stats：已完成场次、平均分、最近评分时间
    const response = await api.get<ApiEnvelope<typeof stats.value>>('/auth/me/stats')
    stats.value = response.data.data
  } catch {
    // 统计是补充信息，失败不影响资料编辑
  }
})

// 保存资料：提交前 trim，空介绍按 null 提交（避免存成空串）
async function save() {
  saving.value = true
  notice.value = ''
  error.value = ''
  try {
    // 请求与全局用户更新由 useAuth 负责，本地只管草稿归一
    await auth.updateProfile(form.displayName.trim(), form.bio.trim() || null)
    notice.value = '已保存'
  } catch (reason) { error.value = errorMessage(reason) }
  finally { saving.value = false }
}

// 把选中的图片裁成 256×256 JPEG dataURL：居中取正方形再缩放，控制上传体积
function resizeToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    // 先用 FileReader 读成 dataURL，再用 Image 解码拿到真实宽高
    const reader = new FileReader()
    // 读文件失败直接 reject，由调用方统一提示
    reader.onerror = () => reject(new Error('读取图片失败'))
    reader.onload = () => {
      const image = new Image()
      image.onerror = () => reject(new Error('图片格式不支持'))
      image.onload = () => {
        // 固定输出边长 256，与后端头像尺寸约定一致
        const size = 256
        const canvas = document.createElement('canvas')
        canvas.width = size
        canvas.height = size
        const context = canvas.getContext('2d')
        // 极少数环境拿不到 2d 上下文，直接失败而不是画到空画布
        if (!context) { reject(new Error('无法处理图片')); return }
        // 取短边居中裁剪成正方形再缩放，避免头像被拉伸变形
        const side = Math.min(image.width, image.height)
        context.drawImage(image, (image.width - side) / 2, (image.height - side) / 2, side, side, 0, 0, size, size)
        // 用 JPEG 0.86 压缩，兼顾清晰度与上传体积
        resolve(canvas.toDataURL('image/jpeg', 0.86))
      }
      // 赋值 src 才会触发 onload，从而读到尺寸
      image.src = String(reader.result)
    }
    // 读取动作放最后，此时回调已经挂好
    reader.readAsDataURL(file)
  })
}

// 上传头像：本地裁剪压缩成 dataURL → PUT 后端 → 同步到全局用户
async function uploadAvatar(event: Event) {
  // 取第一个文件后立即清空 input.value，否则连续选同一张图不会再触发 change
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  // 用户取消选择就直接返回
  if (!file) return
  // 置忙锁，期间禁用上传与移除按钮
  avatarBusy.value = true
  avatarError.value = ''
  avatarNotice.value = ''
  try {
    // 前端先压缩，避免原图直传打爆后端与网络
    const dataUrl = await resizeToDataUrl(file)
    // PUT /auth/me/avatar { dataUrl }，返回后端保存后的头像地址（可能为 null）
    const response = await api.put<ApiEnvelope<{ avatar: string | null }>>('/auth/me/avatar', { dataUrl })
    // 写回全局用户，页面各处头像立即更新，无需刷新
    auth.applyAvatar(response.data.data.avatar)
    avatarNotice.value = '头像已更新'
  } catch (reason) { avatarError.value = errorMessage(reason) }
  finally { avatarBusy.value = false }
}

// 移除头像：PUT 空 dataUrl 让后端清空，本地回落到首字母头像
async function removeAvatar() {
  avatarBusy.value = true
  avatarError.value = ''
  try {
    // 空字符串即“清空头像”的语义约定
    await api.put('/auth/me/avatar', { dataUrl: '' })
    // 本地清空，模板自动回落到首字母
    auth.applyAvatar(null)
    avatarNotice.value = '已恢复默认头像'
  } catch (reason) { avatarError.value = errorMessage(reason) }
  finally { avatarBusy.value = false }
}

// 数据导出：请求中锁与结果提示
const exportBusy = shallowRef(false)
const exportNotice = shallowRef('')

// 导出我的数据：后端回 JSON 对象，前端补缩进后下载成文件
async function exportData() {
  // 防止重复点击触发多次下载
  if (exportBusy.value) return
  exportBusy.value = true
  exportNotice.value = ''
  try {
    // GET /auth/me/export：账号资料、训练记录、评分、计划与话术
    const response = await api.get('/auth/me/export')
    // 2 空格缩进 + application/json，下载后可直接阅读
    const blob = new Blob([JSON.stringify(response.data.data, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    // 文件名带 ISO 日期，多次导出不会互相覆盖
    link.download = `interview-loop-export-${new Date().toISOString().slice(0, 10)}.json`
    link.click()
    // 释放临时地址
    URL.revokeObjectURL(url)
    exportNotice.value = '已导出'
  } catch (reason) {
    exportNotice.value = errorMessage(reason)
  } finally {
    exportBusy.value = false
  }
}

// 注销账号：当前口令、确认词「注销」、请求中锁、错误文案
const deletePassword = shallowRef('')
const deleteConfirm = shallowRef('')
const deleteBusy = shallowRef(false)
const deleteError = shallowRef('')

// 注销账号：本地要求输入「注销」二字防误触，后端级联删除并作废登录态
async function deleteAccount() {
  // 已在提交中就不再重复发请求
  if (deleteBusy.value) return
  // 确认词校验，与按钮禁用条件互为兜底
  if (deleteConfirm.value.trim() !== '注销') {
    deleteError.value = '请输入「注销」两个字确认'
    return
  }
  deleteError.value = ''
  deleteBusy.value = true
  try {
    // DELETE /auth/me/delete：请求体带口令与确认词，后端校验通过才真正删除
    await api.delete('/auth/me/delete', { data: { password: deletePassword.value, confirm: deleteConfirm.value.trim() } })
    // 账号已不存在，先清本地登录态；可选链兼容没有该方法的环境
    auth.logout?.()
    // 用 replace 而不是 push，返回键回不到已注销的页面
    await router.replace({ name: 'login' })
  } catch (reason) {
    deleteError.value = errorMessage(reason)
  } finally {
    deleteBusy.value = false
  }
}

// 修改密码：先本地比对两次输入，再带当前口令提交给后端校验身份
async function changePassword() {
  passwordError.value = ''
  passwordNotice.value = ''
  // 两次不一致就地拦截，省掉一次必然失败的请求
  if (password.next !== password.confirm) { passwordError.value = '两次输入的新密码不一致'; return }
  passwordBusy.value = true
  try {
    // PATCH /auth/me/password { currentPassword, newPassword }
    await api.patch('/auth/me/password', { currentPassword: password.current, newPassword: password.next })
    passwordNotice.value = '密码已更新'
    // 成功后清空三个输入框，避免口令留在页面上
    password.current = ''
    password.next = ''
    password.confirm = ''
  } catch (reason) { passwordError.value = errorMessage(reason) }
  finally { passwordBusy.value = false }
}
</script>

<template>
  <div class="page profile-page">
    <header class="page-heading">
      <div>
        <p class="eyebrow">个人资料</p>
        <h1 class="page-title">{{ isAdmin ? '管理员账号' : '账号与偏好' }}</h1>
        <p class="page-lead">{{ isAdmin ? '这里是你的管理员账号信息与登录密码。展示名称会出现在管理后台的操作记录里。' : '名字和介绍会出现在训练记录、评分报告与管理端学员列表。' }}</p>
      </div>
    </header>

    <!-- 头部资料卡：头像、名称、角色，下面是学员专属统计 -->
    <section class="hero-card">
      <div class="hero-glow" aria-hidden="true" />
      <div class="hero-top">
        <div class="avatar-block">
          <div class="avatar-ring">
            <!-- 有头像用图片，没有就用名字首字母兜底 -->
            <img v-if="avatar" class="avatar-img" :src="avatar" alt="当前头像">
            <span v-else class="avatar-fallback">{{ initial }}</span>
          </div>
          <div class="avatar-actions">
            <!-- 上传入口：hidden 的 file input 包在 label 里，点文字即触发选文件 -->
            <label class="avatar-upload">
              {{ avatarBusy ? '处理中…' : avatar ? '更换' : '上传' }}
              <input type="file" accept="image/png,image/jpeg,image/webp" hidden :disabled="avatarBusy" @change="uploadAvatar">
            </label>
            <!-- 只有当前有头像时才出现移除入口 -->
            <button v-if="avatar" class="avatar-remove" type="button" :disabled="avatarBusy" @click="removeAvatar">移除</button>
          </div>
        </div>

        <div class="hero-identity">
          <h2>{{ auth.user.value?.displayName }}</h2>
          <p class="hero-meta">{{ roleLabel }} · {{ auth.user.value?.email }}</p>
          <p v-if="avatarNotice" class="hero-hint ok">✓ {{ avatarNotice }}</p>
          <p v-if="avatarError" class="hero-hint bad">{{ avatarError }}</p>
        </div>
      </div>

      <!-- 学员专属统计：管理员没有训练数据，整块隐藏 -->
      <dl v-if="!isAdmin" class="metrics">
        <div>
          <dt>已完成训练</dt>
          <dd><span class="metric-num">{{ stats?.finishedSessions ?? '—' }}</span><small>场</small></dd>
        </div>
        <div>
          <dt>平均综合分</dt>
          <dd><span class="metric-num">{{ stats?.averageScore ?? '—' }}</span><small>分</small></dd>
        </div>
        <div>
          <dt>最近评分</dt>
          <dd><span class="metric-num">{{ lastEvaluated }}</span></dd>
        </div>
      </dl>
    </section>

    <div class="card-grid">
      <!-- 资料表单：submit 走 save；必填与长度限制交给原生校验 -->
      <form class="card" @submit.prevent="save">
        <header class="card-head">
          <div>
            <h3>{{ isAdmin ? '管理员资料' : '展示资料' }}</h3>
            <p>{{ isAdmin ? '只影响管理后台显示的名字' : '这两项由你自己维护' }}</p>
          </div>
          <!-- 状态位：优先显示保存成功，其次提示有未保存改动 -->
          <span class="card-state">
            <template v-if="notice">✓ {{ notice }}</template>
            <template v-else-if="dirty">未保存</template>
          </span>
        </header>

        <label class="field-row">
          <span>展示名称</span>
          <input v-model.trim="form.displayName" class="input" maxlength="60" required>
          <small>{{ isAdmin ? '最多 60 字，会显示在管理后台' : '最多 60 字，会出现在训练记录和报告里' }}</small>
        </label>

        <label v-if="!isAdmin" class="field-row">
          <span>个人介绍</span>
          <textarea v-model.trim="form.bio" class="input" maxlength="500" rows="4" placeholder="例如：应届毕业生，正在准备产品经理岗位面试。" />
          <small>{{ bioLength }} / 500 · 可留空，用于让教练更了解你的背景</small>
        </label>

        <p v-if="error" class="form-error">{{ error }}</p>

        <footer class="card-foot">
          <!-- 保存按钮在有改动且未提交时可用，避免无谓请求 -->
          <button class="button secondary" type="button" @click="router.back()">返回</button>
          <button class="button" :disabled="saving || !dirty">{{ saving ? '保存中…' : '保存资料' }}</button>
        </footer>
      </form>

      <!-- 改密码表单：与资料表单互不影响，各自独立状态 -->
      <form class="card" @submit.prevent="changePassword">
        <header class="card-head">
          <div>
            <h3>修改密码</h3>
            <p>下次登录使用新密码</p>
          </div>
          <span class="card-state">
            <template v-if="passwordNotice">✓ {{ passwordNotice }}</template>
          </span>
        </header>

        <label class="field-row">
          <span>当前密码</span>
          <input v-model="password.current" class="input" type="password" autocomplete="current-password" required>
        </label>

        <label class="field-row">
          <span>新密码</span>
          <input v-model="password.next" class="input" type="password" autocomplete="new-password" required minlength="8">
          <small>至少 8 位，需同时包含字母和数字</small>
        </label>

        <label class="field-row">
          <span>确认新密码</span>
          <input v-model="password.confirm" class="input" type="password" autocomplete="new-password" required minlength="8">
        </label>

        <p v-if="passwordError" class="form-error">{{ passwordError }}</p>

        <footer class="card-foot">
          <!-- 没填当前口令与新口令、或正在提交时禁用 -->
          <button class="button" :disabled="passwordBusy || !password.current || !password.next">
            {{ passwordBusy ? '提交中…' : '更新密码' }}
          </button>
        </footer>
      </form>

      <!-- 数据导出卡：只读操作，失败文案也复用同一个提示位 -->
      <section class="card">
        <header class="card-head">
          <div>
            <h3>我的数据</h3>
            <p>导出账号资料、训练记录、评分、计划与话术，JSON 格式。</p>
          </div>
          <span class="card-state"><template v-if="exportNotice">✓ {{ exportNotice }}</template></span>
        </header>
        <footer class="card-foot">
          <button class="button secondary" type="button" :disabled="exportBusy" @click="exportData">
            {{ exportBusy ? '导出中…' : '导出我的数据' }}
          </button>
        </footer>
      </section>

      <!-- 注销卡：仅学员可见，需要口令 + 确认词双条件 -->
      <section v-if="!isAdmin" class="card danger-card">
        <header class="card-head">
          <div>
            <h3>注销账号</h3>
            <p>删除账号、训练记录、评分与录像，操作不可恢复。建议先导出数据。</p>
          </div>
        </header>
        <label class="field-row">
          <span>当前密码</span>
          <input v-model="deletePassword" class="input" type="password" autocomplete="current-password" />
        </label>
        <label class="field-row">
          <span>输入「注销」确认</span>
          <input v-model="deleteConfirm" class="input" maxlength="10" />
        </label>
        <p v-if="deleteError" class="form-error">{{ deleteError }}</p>
        <footer class="card-foot">
          <!-- 三个条件同时满足才可点：未在提交、填了口令、确认词为「注销」 -->
          <button class="button danger" type="button" :disabled="deleteBusy || !deletePassword || deleteConfirm.trim() !== '注销'" @click="deleteAccount">
            {{ deleteBusy ? '正在注销…' : '确认注销账号' }}
          </button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.profile-page {
  max-width: 1000px;
  display: grid;
  gap: 22px;
}

.hero-card {
  position: relative;
  overflow: hidden;
  padding: 28px 30px 24px;
  border: 1px solid rgba(255, 255, 255, .12);
  border-radius: 16px;
  background:
    radial-gradient(120% 150% at 0% 0%, rgba(150, 104, 255, .22) 0%, rgba(15, 12, 28, 0) 58%),
    radial-gradient(90% 120% at 100% 0%, rgba(201, 138, 86, .12) 0%, rgba(15, 12, 28, 0) 55%),
    linear-gradient(160deg, rgba(255, 255, 255, .07) 0%, rgba(255, 255, 255, .022) 100%),
    rgba(16, 13, 28, .78);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .14), 0 34px 70px -40px rgba(0, 0, 0, .95);
}
.hero-glow {
  position: absolute;
  top: -70px;
  left: -40px;
  width: 320px;
  height: 320px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(160, 116, 255, .3) 0%, rgba(160, 116, 255, 0) 68%);
  filter: blur(10px);
  pointer-events: none;
}
.hero-top { position: relative; display: flex; align-items: center; gap: 20px; }
.hero-card:only-child, .hero-card { padding-bottom: 28px; }

.avatar-block { display: grid; flex: none; justify-items: center; gap: 12px; }
.avatar-ring {
  display: grid;
  place-items: center;
  box-sizing: border-box;
  flex: none;
  width: 80px;
  height: 80px;
  border-radius: 50%;
  padding: 3px;
  background: var(--grad-brand);
}
.avatar-img, .avatar-fallback {
  box-sizing: border-box;
  width: 100%;
  height: 100%;
  border-radius: 50%;
  border: 2px solid var(--card);
  object-fit: cover;
}
.avatar-fallback {
  display: grid;
  place-items: center;
  background: linear-gradient(160deg, #241d3a, #16121f);
  color: var(--text);
  font-size: 26px;
  font-weight: 400;
}
.avatar-actions { display: flex; align-items: center; gap: 8px; }
.avatar-upload, .avatar-remove {
  border: 1px solid var(--border-bright);
  border-radius: 999px;
  padding: 3px 14px;
  background: var(--card);
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
}
.avatar-upload:hover, .avatar-remove:hover { color: var(--accent-strong); border-color: var(--accent); }

.hero-identity { display: grid; gap: 6px; }
.hero-identity h2 { margin: 0; color: var(--text); font-size: 24px; font-weight: 500; letter-spacing: -.01em; }
.hero-meta { margin: 0; color: var(--text-3); font-size: 12.5px; }
.hero-hint { margin: 2px 0 0; font-size: 11.5px; }
.hero-hint.ok { color: #8fbf9a; }
.hero-hint.bad { color: #cf9a92; }

.metrics {
  position: relative;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 24px 0 0;
}
.metrics div {
  padding: 16px 18px;
  border: 1px solid rgba(255, 255, 255, .08);
  border-radius: 12px;
  background: rgba(255, 255, 255, .035);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .06);
}
.metrics dt { color: var(--text-3); font-size: 11px; letter-spacing: .08em; }
.metrics dd { margin: 10px 0 0; display: flex; align-items: baseline; gap: 5px; }
.metric-num { color: var(--text); font-family: var(--font-num); font-size: 26px; font-weight: 300; line-height: 1; }
.metrics small { color: var(--text-3); font-size: 11px; }

.card-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 20px; align-items: start; }
.card {
  display: grid;
  gap: 18px;
  padding: 24px 26px 26px;
  border: 1px solid rgba(255, 255, 255, .1);
  border-radius: 16px;
  background: linear-gradient(165deg, rgba(255, 255, 255, .055) 0%, rgba(255, 255, 255, .018) 100%), rgba(14, 11, 24, .72);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .1), 0 26px 54px -36px rgba(0, 0, 0, .9);
}
.card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding-bottom: 16px; border-bottom: 1px solid rgba(255, 255, 255, .07); }
.card-head h3 { margin: 0; color: var(--text); font-size: 15px; font-weight: 500; }
.card-head p { margin: 6px 0 0; color: var(--text-3); font-size: 11.5px; }
.card-state { color: var(--text-3); font-size: 11.5px; white-space: nowrap; }

.field-row { display: grid; gap: 8px; }
.field-row > span { color: var(--text-2); font-size: 12.5px; }
.field-row small { color: var(--text-3); font-size: 11px; }

.input {
  width: 100%;
  padding: 11px 13px;
  border: 1px solid rgba(255, 255, 255, .1);
  border-radius: 10px;
  background: rgba(255, 255, 255, .035);
  color: var(--text);
  font-size: 13px;
  transition: border-color .16s var(--ease), box-shadow .16s var(--ease), background .16s var(--ease);
}
.input::placeholder { color: var(--text-3); }
.input:hover { border-color: rgba(255, 255, 255, .18); }
.input:focus {
  outline: none;
  border-color: rgba(186, 150, 255, .65);
  background: rgba(255, 255, 255, .05);
  box-shadow: 0 0 0 3px rgba(150, 108, 240, .18);
}
textarea.input { resize: vertical; line-height: 1.8; }

.form-error { margin: 0; color: #cf9a92; font-size: 12px; }
.card-foot { display: flex; align-items: center; justify-content: flex-end; gap: 10px; padding-top: 4px; }
.danger-card { border-color: color-mix(in srgb, #b4553f 35%, var(--border)); }
.button.danger { background: #b4553f; border-color: #b4553f; color: #fff; }
.button.danger:hover { background: #9c4635; border-color: #9c4635; }
</style>
<style scoped>
.profile-page { max-width: 900px; }
.page-title { font-size: clamp(28px, 3vw, 36px); letter-spacing: -.02em; }
.page-lead { margin-top: 10px; font-size: 14px; }
.hero-card { padding: 24px 26px; border-radius: 16px; }
.hero-top { gap: 18px; }
.avatar-ring { width: 64px; height: 64px; }
.avatar-fallback { font-size: 22px; }
.hero-identity h2 { font-size: 22px; }
.hero-meta { font-size: 13px; }
.metrics { margin-top: 18px; gap: 10px; }
.metrics dt { font-size: 12px; color: var(--text-3); }
.metrics .metric-num { font-size: 24px; }
.card-grid { gap: 16px; margin-top: 20px; }
.card { padding: 22px; border-radius: 14px; }
.card-head h2 { font-size: 16px; }
.field-row { font-size: 12.5px; color: var(--text-3); }
.card p, .card small { font-size: 12.5px; }
</style>

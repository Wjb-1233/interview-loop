<script setup lang="ts">
import { onMounted, shallowRef } from 'vue'
import { api, errorMessage } from '@/lib/api'
import { difficultyTone } from '@/lib/sceneTaxonomy'
import type { ApiEnvelope, Scene } from '@/lib/types'
const scenes = shallowRef<Scene[]>([])
const loading = shallowRef(true)
const error = shallowRef('')
// 拉取当前用户的收藏场景；loading/error 一并复位，便于错误态里的"重试"复用
async function load() {
  loading.value = true
  error.value = ''
  // GET /scenes/favorites：无参数，envelope.data 即收藏的 Scene 数组
  try { scenes.value = (await api.get<ApiEnvelope<Scene[]>>('/scenes/favorites')).data.data }
  catch (reason) { error.value = errorMessage(reason) }
  finally { loading.value = false }
}
// 取消收藏：该接口是 toggle，成功后直接在本地移除，省掉一次整表刷新
async function removeScene(scene: Scene) {
  try { await api.post(`/scenes/${scene.id}/favorite`); scenes.value = scenes.value.filter((item) => item.id !== scene.id) }
  catch (reason) { error.value = errorMessage(reason) }
}
// 进入页面即加载收藏列表
onMounted(load)
</script>

<template>
  <div class="page favorites-page">
    <header class="page-heading"><div><p class="eyebrow">收藏</p><h1 class="page-title">收藏场景</h1><p class="page-lead">收藏的场景在这里，话术统一在话术库中管理。</p></div></header>
    <!-- 请求失败的错误横幅，重试按钮复用 load -->
    <div v-if="error" class="error-banner" role="alert">{{ error }} <button type="button" @click="load">重试</button></div>
    <div v-if="loading" class="panel skeleton loading" />
    <template v-else>
      <section class="panel collection-section">
        <div class="section-heading"><h2>场景</h2><span>{{ scenes.length }} 个</span></div>
        <div v-if="!scenes.length" class="empty-note">还没有收藏场景。<RouterLink to="/scenes">去场景训练看看 →</RouterLink></div>
        <div v-else class="scene-list">
          <!-- 每条收藏场景：进入场景带 sceneId 查询参数，取消收藏就地移除 -->
          <article v-for="scene in scenes" :key="scene.id" class="scene-item">
            <div><span class="scene-category">{{ scene.category }}</span><h3>{{ scene.title }}</h3><p>{{ scene.roleName }} · {{ scene.industry }} / {{ scene.position }}</p><span class="difficulty" :class="difficultyTone(scene.difficulty)">{{ scene.difficulty }}</span></div>
            <div class="item-actions"><RouterLink class="button secondary" :to="{ name: 'scenes', query: { sceneId: scene.id } }">进入场景 →</RouterLink><button type="button" @click="removeScene(scene)">取消收藏</button></div>
          </article>
        </div>
      </section>
      <RouterLink class="button secondary" to="/scripts/saved">进入话术库（含收藏） →</RouterLink>
    </template>
  </div>
</template>

<style scoped>
.favorites-page { max-width: 1120px; }
.page-title span { background:none;color:var(--text);font-weight:600; }
.collection-section { padding: 28px; margin-bottom: 22px; }
.section-heading { display:flex;align-items:end;justify-content:space-between;gap:16px;margin-bottom:20px; }
.section-heading h2 { margin:0;font-size:24px; }
.section-heading > span { color:var(--text-2);font-size:13px; }
.loading { min-height:320px; }
.empty-note { padding:28px 4px;color:var(--text-2);line-height:1.8; }
.empty-note a { color:var(--text-2);font-weight:600; }
.scene-list,.script-list { display:grid;gap:12px; }
.scene-item { display:flex;align-items:center;justify-content:space-between;gap:18px;padding:16px 0;border:0;border-bottom:1px solid var(--divider);border-radius:0;background:transparent; }
.scene-item h3 { margin:10px 0 6px;font-size:20px; }
.scene-item p { margin:0 0 10px;color:var(--text-2);font-size:12px; }
.scene-category { color:var(--text-2);font-size:11px;font-weight:600; }
.difficulty { font-size:11px;font-weight:800; }
.difficulty.easy { color:var(--success); }.difficulty.medium { color:var(--text-2); }.difficulty.hard { color:var(--danger); }
.item-actions { display:flex;align-items:center;gap:12px;flex:none; }
.item-actions button:not(.button) { border:0;background:transparent;color:var(--text-2);cursor:pointer; }
.error-banner button { border:0;background:transparent;color:inherit;text-decoration:underline;cursor:pointer; }
</style>
<style scoped>
.favorites-page { max-width: 820px; }
.page-title { font-size: clamp(28px, 3vw, 36px); letter-spacing: -.02em; }
.page-lead { margin-top: 10px; font-size: 14px; }
.favorites-page .collection-section { padding: 0; margin: 34px 0 0; border: 0; background: transparent; box-shadow: none; }
.section-heading { display: flex; align-items: baseline; justify-content: space-between; padding-bottom: 10px; border-bottom: 1px solid var(--divider); margin-bottom: 4px; }
.section-heading h2 { margin: 0; font-size: 18px; font-weight: 600; }
.section-heading > span { color: var(--text-3); font-size: 12.5px; }
.scene-list, .script-list { display: grid; gap: 0; }
.scene-item { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 16px 0; border: 0; border-bottom: 1px solid var(--divider); border-radius: 0; background: transparent; }
.scene-item h3 { margin: 4px 0; font-size: 17px; }
.scene-item p { margin: 0 0 4px; color: var(--text-3); font-size: 12.5px; }
.scene-category { color: var(--text-3); font-size: 12px; }
.difficulty { font-size: 12px; font-weight: 500; }
.item-actions { gap: 12px; }
.item-actions .button { padding: 7px 12px; font-size: 12.5px; }
.item-actions button:not(.button) { font-size: 12.5px; color: var(--text-3); }
.empty-note { padding: 18px 0; color: var(--text-3); font-size: 13.5px; }
.empty-note a { color: var(--text-2); }
:root[data-theme='light'] .favorites-page .scene-item { background: transparent; border: 0; border-bottom: 1px solid var(--divider); box-shadow: none; }
:root[data-theme='light'] .favorites-page .collection-section { background: transparent; }
</style>

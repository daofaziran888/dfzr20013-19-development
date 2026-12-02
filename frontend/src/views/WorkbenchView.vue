<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-if="isCueModule || meta.key === 'runway'"
          class="btn primary"
          data-testid="open-import"
          type="button"
          @click="openImport"
        >
          联排导入音轨凭证
        </button>
        <button v-else class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <span v-if="!meta.actions.length" class="empty-state">凭证由联排导入与音控签到驱动</span>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="requiredSet.has(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showImport" class="modal-backdrop" data-testid="import-modal">
      <form class="modal" @submit.prevent="submitImport">
        <h3>联排导入音控对照表</h3>
        <p class="page-desc">台口、场次、节目编号、排练码、音轨编号必须与演出节目对应；缺项会暂存为草稿，补齐同一行后恢复。</p>
        <label v-for="field in importFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="importValues[field]" :data-testid="`import-${field}`" :placeholder="field === '审核结论' ? '通过彩排审核' : ''" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showImport = false">取消</button>
          <button class="btn primary" data-testid="submit-import" type="submit" :disabled="creating">
            {{ creating ? '导入中…' : '确认导入' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="actionDialog.open" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitActionDialog">
        <h3>{{ actionDialog.action }}</h3>
        <label v-for="field in actionDialogFields" :key="field.name" class="create-field">
          <span>{{ field.label }}</span>
          <input
            v-model="actionDialog.values[field.name]"
            :data-testid="`action-field-${field.name}`"
            :placeholder="field.placeholder"
            required
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionDialog.open = false">取消</button>
          <button class="btn primary" data-testid="submit-action-dialog" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  importAudioCue,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const isCueModule = meta.key === 'audio_cue'
// 登记弹窗必填项：模块未声明时沿用前三个字段的旧约定。
const requiredSet = new Set(meta.requiredFields ?? meta.fields.slice(0, 3))
// 联排导入的确认条件：缺一即由后端点名并暂存草稿。
const importFields = ['台口', '场次', '节目编号', '排练码', '音轨编号', '导入批次', '审核结论']
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const showImport = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const importValues = ref<Record<string, string>>({})
const actionDialog = ref<{
  open: boolean
  action: string
  row: EntryRow | null
  values: Record<string, string>
  fields: { name: string; label: string; placeholder: string }[]
}>({ open: false, action: '', row: null, values: {}, fields: [] })
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => String(row.status) === (meta.statuses.includes('已试播') ? '已试播' : '已确认')).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)
const actionDialogFields = computed(() => actionDialog.value.fields)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

function openImport() {
  importValues.value = Object.fromEntries(importFields.map((field) => [field, '']))
  errorMessage.value = ''
  showImport.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function submitImport() {
  creating.value = true
  errorMessage.value = ''
  try {
    // 联排导入统一走凭证导入接口；流程彩排页的入口只是同一个能力的快捷方式。
    const result = await importAudioCue(importValues.value)
    if (!result.ok) throw new Error(result.message)
    showImport.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '联排导入失败'
  } finally {
    creating.value = false
  }
}

function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  if (action === '联排导入') {
    openImport()
    return
  }
  if (action === '编排节目') {
    actionDialog.value = {
      open: true,
      action,
      row,
      values: { 排练码: String(row['排练码'] ?? '') },
      fields: [{ name: '排练码', label: '排练码对应凭证', placeholder: '输入排练码核验音轨凭证' }],
    }
    return
  }
  if (action === '音控签到') {
    actionDialog.value = {
      open: true,
      action,
      row,
      values: { actual_track: '' },
      fields: [{ name: 'actual_track', label: '实际听到的轨号', placeholder: '核对实际响起的音轨编号，如 J01' }],
    }
    return
  }
  void dispatchAction(action, row, {})
}

async function submitActionDialog() {
  const dialog = actionDialog.value
  if (!dialog.row) return
  const extra =
    dialog.action === '音控签到'
      ? { actual_track: dialog.values.actual_track }
      : { values: { 排练码: dialog.values.排练码 } }
  dialog.open = false
  await dispatchAction(dialog.action, dialog.row, extra)
}

async function dispatchAction(
  action: string,
  row: EntryRow,
  extra: { values?: Record<string, string>; actual_track?: string },
) {
  try {
    const result = await applyAction(meta.key, Number(row.id), action, extra)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

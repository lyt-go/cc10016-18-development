<template>
  <section class="page" data-module="release_workbench">
    <header class="page-head">
      <div>
        <h2>放归受理工作台</h2>
        <p class="page-desc">
          康复组为已康复动物提交放归受理；系统识别候选区材料缺失、调查中、范围不符或结论过期，
          为值班组排出<strong>有且仅有一个</strong>可执行放归地点。确认放归时核对结论现场范围与实际放归对象。
        </p>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">受理单总数</span>
        <strong class="stat-value">{{ intakes.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待放归</span>
        <strong class="stat-value">{{ openCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">含可执行结论</span>
        <strong class="stat-value">{{ executableCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已实际放归</span>
        <strong class="stat-value">{{ releases.length }}</strong>
      </article>
    </div>

    <div class="panel">
      <h3>① 提交放归受理</h3>
      <form class="intake-form" @submit.prevent="submitIntake">
        <label class="create-field">
          <span>救护记录 ID（须为已康复）</span>
          <input v-model.number="form.rescueId" data-testid="intake-rescue-id" type="number" required />
        </label>
        <div v-for="(candidate, index) in form.candidates" :key="index" class="candidate-row">
          <label class="create-field">
            <span>候选区域</span>
            <input v-model="candidate.区域" :data-testid="`candidate-region-${index}`" required />
          </label>
          <label class="create-field">
            <span>拟放归小片区</span>
            <input v-model="candidate.拟放归小片区" :data-testid="`candidate-subarea-${index}`" required />
          </label>
          <button class="btn ghost" type="button" @click="removeCandidate(index)">移除</button>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="addCandidate">增加候选区</button>
          <button class="btn primary" data-testid="submit-intake" type="submit" :disabled="submitting">
            {{ submitting ? '受理中…' : '提交受理' }}
          </button>
        </div>
      </form>
    </div>

    <div class="panel">
      <h3>② 放归待办与候选区结论</h3>
      <table class="data-table">
        <thead>
          <tr>
            <th>受理单</th><th>放归对象</th><th>候选区结论</th><th>可执行放归地点</th><th>状态</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="intake in intakes" :key="intake.id" :data-testid="`intake-row-${intake.id}`">
            <td>#{{ intake.id }}</td>
            <td>{{ intake.救护对象 }}</td>
            <td>
              <ul class="candidate-list">
                <li v-for="candidate in intake.candidates" :key="candidate.区域 + candidate.拟放归小片区">
                  <span :class="{ 'tag-ok': candidate.可执行 }">{{ candidate.结论 }}</span>
                  {{ candidate.区域 }} / {{ candidate.拟放归小片区 }}
                  <small v-if="candidate.survey_id">（调查报告 #{{ candidate.survey_id }}）</small>
                </li>
              </ul>
            </td>
            <td>
              <template v-if="intake.executable_conclusion">
                <strong>{{ intake.executable_conclusion.区域 }} / {{ intake.executable_conclusion.拟放归小片区 }}</strong>
              </template>
              <span v-else class="error-text">暂无可执行结论</span>
            </td>
            <td>{{ intake.status }}</td>
            <td>
              <button
                v-if="intake.status === '待放归' && intake.executable_conclusion"
                class="btn primary"
                type="button"
                :data-testid="`confirm-release-${intake.id}`"
                @click="openConfirm(intake)"
              >
                确认放归
              </button>
              <span v-else-if="intake.status === '已放归'">已完成 #{{ intake.release_id }}</span>
            </td>
          </tr>
          <tr v-if="!intakes.length">
            <td colspan="6" class="empty-state">暂无放归受理单</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="panel">
      <h3>③ 已执行放归历史（调查依据按当时范围快照保留）</h3>
      <table class="data-table">
        <thead>
          <tr><th>放归记录</th><th>动物</th><th>实际投放地点</th><th>调查出处</th><th>放归日期</th><th>执行人</th></tr>
        </thead>
        <tbody>
          <tr v-for="release in releases" :key="release.id" :data-testid="`release-row-${release.id}`">
            <td>#{{ release.id }}</td>
            <td>{{ release.救护对象 }}</td>
            <td>{{ release.实际放归区域 }} / {{ release.实际放归小片区 }}</td>
            <td>
              调查报告 #{{ release.survey_id }}
              <small>（快照范围：{{ release.调查依据快照?.拟放归小片区 ?? '—' }}）</small>
            </td>
            <td>{{ release.放归日期 }}</td>
            <td>{{ release.放归执行人 }}</td>
          </tr>
          <tr v-if="!releases.length">
            <td colspan="6" class="empty-state">暂无实际放归记录</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="confirmTarget" class="modal-backdrop" data-testid="confirm-modal">
      <form class="modal" @submit.prevent="doConfirm">
        <h3>确认实际放归</h3>
        <p class="page-desc">
          结论核定：{{ confirmTarget.executable_conclusion?.区域 }} /
          {{ confirmTarget.executable_conclusion?.拟放归小片区 }}
        </p>
        <label class="create-field">
          <span>实际放归区域</span>
          <input v-model="confirmForm.actual_region" data-testid="confirm-region" required />
        </label>
        <label class="create-field">
          <span>实际放归小片区</span>
          <input v-model="confirmForm.actual_subarea" data-testid="confirm-subarea" required />
        </label>
        <label class="create-field">
          <span>实际放归对象</span>
          <input v-model="confirmForm.actual_object" data-testid="confirm-object" required />
        </label>
        <label class="create-field">
          <span>放归执行人</span>
          <input v-model="confirmForm.operator" data-testid="confirm-operator" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="confirmTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-confirm" type="submit" :disabled="submitting">
            核对并确认放归
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span v-if="message" :class="messageError ? 'error-text' : ''">{{ message }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  confirmRelease,
  listReleaseIntakes,
  listReleaseRecords,
  submitReleaseIntake,
} from '@/api/backend-service'

type Candidate = { 区域: string; 拟放归小片区: string }
type Intake = {
  id: number
  救护对象: string
  status: string
  release_id: number | null
  candidates: Array<Candidate & { 结论: string; 可执行: boolean; survey_id: number | null }>
  executable_conclusion: { 区域: string; 拟放归小片区: string } | null
}
type ReleaseRecord = {
  id: number
  救护对象: string
  实际放归区域: string
  实际放归小片区: string
  survey_id: number
  放归日期: string
  放归执行人: string
  调查依据快照?: { 拟放归小片区?: string }
}

const intakes = ref<Intake[]>([])
const releases = ref<ReleaseRecord[]>([])
const submitting = ref(false)
const message = ref('')
const messageError = ref(false)
const confirmTarget = ref<Intake | null>(null)

const form = reactive<{ rescueId: number | null; candidates: Candidate[] }>({
  rescueId: null,
  candidates: [{ 区域: '', 拟放归小片区: '' }],
})
const confirmForm = reactive({
  actual_region: '',
  actual_subarea: '',
  actual_object: '',
  operator: '值班员',
})

const openCount = computed(() => intakes.value.filter((item) => item.status === '待放归').length)
const executableCount = computed(
  () => intakes.value.filter((item) => item.executable_conclusion && item.status === '待放归').length,
)

function addCandidate() {
  form.candidates.push({ 区域: '', 拟放归小片区: '' })
}

function removeCandidate(index: number) {
  if (form.candidates.length > 1) form.candidates.splice(index, 1)
}

function notify(text: string, isError = false) {
  message.value = text
  messageError.value = isError
}

async function loadAll() {
  const [intakePayload, releasePayload] = await Promise.all([
    listReleaseIntakes(),
    listReleaseRecords(),
  ])
  intakes.value = intakePayload.items
  releases.value = releasePayload.items
}

async function submitIntake() {
  if (form.rescueId == null) return
  submitting.value = true
  try {
    await submitReleaseIntake(form.rescueId, form.candidates.filter(
      (item) => item.区域 && item.拟放归小片区,
    ))
    notify('放归受理已提交，候选区结论已生成')
    form.rescueId = null
    form.candidates = [{ 区域: '', 拟放归小片区: '' }]
    await loadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '放归受理失败', true)
  } finally {
    submitting.value = false
  }
}

function openConfirm(intake: Intake) {
  confirmTarget.value = intake
  const conclusion = intake.executable_conclusion!
  confirmForm.actual_region = conclusion.区域
  confirmForm.actual_subarea = conclusion.拟放归小片区
  confirmForm.actual_object = intake.救护对象
  confirmForm.operator = '值班员'
}

async function doConfirm() {
  if (!confirmTarget.value) return
  submitting.value = true
  try {
    await confirmRelease(confirmTarget.value.id, { ...confirmForm })
    notify('实际放归已确认，调查依据快照已保留')
    confirmTarget.value = null
    await loadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '确认放归失败', true)
  } finally {
    submitting.value = false
  }
}

onMounted(loadAll)
</script>

<style scoped>
.panel {
  background: var(--color-surface, #fff);
  border: 1px solid var(--color-border, #e3e7ee);
  border-radius: 10px;
  padding: 16px;
  margin-bottom: 18px;
}
.intake-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.candidate-row {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
}
.candidate-list {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.tag-ok {
  color: #0a7d33;
  font-weight: 700;
}
</style>

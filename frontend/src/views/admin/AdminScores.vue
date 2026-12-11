<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { reactive, ref, watch } from 'vue'

import { type Schemas, unwrap } from '@/api/client'
import RankTable from '@/components/RankTable.vue'
import SchoolExport from '@/components/SchoolExport.vue'
import YearSelect from '@/components/YearSelect.vue'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'
import { filenameFrom, saveBlob } from '@/utils/files'

const props = defineProps<{ active: boolean }>()
const emit = defineEmits<{ reviewClass: [year: number, username: string] }>()
const auth = useAuthStore()
const years = useYearStore()
const form = reactive({ className: '', reason: '核算' })
const rows = ref<Schemas['RankRow'][]>([])
const busy = ref(false)

const checks = ref<Schemas['ReadinessRow'][]>([])
const ready = ref(false)
let requestNumber = 0

async function loadRankings(): Promise<void> {
  const request = ++requestNumber
  rows.value = []
  checks.value = []
  ready.value = false
  const year = years.selectedId
  if (year === null || !props.active) return
  const params = { path: { year_id: year }, query: { class_name: form.className || undefined } }
  try {
    const issues = unwrap(
      await auth.api.GET('/api/v1/years/{year_id}/scores/readiness', { params }),
    )
    if (request !== requestNumber) return
    checks.value = issues
    if (issues.length) return
    const rankings = unwrap(await auth.api.GET('/api/v1/years/{year_id}/rankings', { params }))
    if (request !== requestNumber) return
    rows.value = rankings
    ready.value = rankings.length > 0
  } catch (e) {
    if (request === requestNumber) ElMessage.error(errorMessage(e))
  }
}

watch([() => years.selectedId, () => form.className, () => props.active], loadRankings, {
  immediate: true,
})

async function resolveRow(id: number): Promise<void> {
  const year = years.selectedId
  if (year === null) return
  try {
    const { value } = await ElMessageBox.prompt(
      '请先按正确学号补录，或核实该行不属于本次名册，然后填写处理依据。',
      '复核未匹配记录',
      { inputPattern: /\S/, inputErrorMessage: '请填写处理依据' },
    )
    unwrap(
      await auth.api.POST('/api/v1/years/{year_id}/college-data/unmatched/{issue_id}/resolve', {
        params: { path: { year_id: year, issue_id: id } },
        body: { reason: value.trim() },
      }),
    )
    await loadRankings()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(errorMessage(e))
  }
}

async function compute(): Promise<void> {
  if (years.selectedId === null) return
  busy.value = true
  try {
    const result = unwrap(
      await auth.api.POST('/api/v1/years/{year_id}/scores/compute', {
        params: { path: { year_id: years.selectedId } },
        body: { class_name: form.className || null, reason: form.reason || '核算' },
      }),
    )
    ElMessage.success(`已核算 ${result.computed} 人，其中 ${result.changed} 人综测成绩有变化`)
    await loadRankings()
  } catch (e) {
    ElMessage.error(errorMessage(e))
  } finally {
    busy.value = false
  }
}

async function exportExcel(): Promise<void> {
  if (years.selectedId === null) return
  try {
    const result = await auth.api.GET('/api/v1/years/{year_id}/rankings/export', {
      params: {
        path: { year_id: years.selectedId },
        query: form.className ? { class_name: form.className } : {},
      },
      parseAs: 'blob',
    })
    const blob = unwrap(result) as Blob
    saveBlob(blob, filenameFrom(result.response, '综测排名.xlsx'))
  } catch (e) {
    ElMessage.error(errorMessage(e))
  }
}
</script>

<template>
  <section>
    <h3>核算</h3>
    <p class="muted">
      用学院成绩表数据和已通过的能力分申报计算综测成绩；结果有变化的写入审计日志。
    </p>
    <div class="toolbar">
      <YearSelect />
      <el-input
        v-model.trim="form.className"
        placeholder="班级（留空为全部）"
        style="width: 160px"
        clearable
      />
      <el-input v-model="form.reason" placeholder="核算理由" style="width: 160px" />
      <el-button type="primary" :loading="busy" data-testid="compute" @click="compute">
        核算
      </el-button>
      <el-button data-testid="export" :disabled="!ready || busy" @click="exportExcel"
        >导出 Excel</el-button
      >
    </div>
    <template v-if="checks.length">
      <h3>核算待办</h3>
      <p>补录或复核以下记录后，请重新核算。可输入班级名称查看该班的发布条件。</p>
      <el-table :data="checks" size="small" data-testid="readiness">
        <el-table-column prop="class_name" label="班级" min-width="90" />
        <el-table-column prop="student_username" label="学号" min-width="100" />
        <el-table-column label="待处理事项" min-width="190">
          <template #default="{ row }"
            >{{ row.issues.join('、') }}
            <el-button
              v-if="row.unmatched_id"
              link
              type="primary"
              @click="resolveRow(row.unmatched_id)"
              >记录复核结论</el-button
            >
          </template>
        </el-table-column>
      </el-table>
    </template>
    <template v-else>
      <h3>班级排名</h3>
      <RankTable :rows="rows" show-class />
    </template>
    <SchoolExport
      :active="active"
      :class-name="form.className"
      :ready="ready && !busy"
      @review-class="(year, username) => emit('reviewClass', year, username)"
    />
  </section>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { ref, watch } from 'vue'

import { type Schemas, unwrap } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'
import { filenameFrom, saveBlob } from '@/utils/files'

const props = defineProps<{ className: string; ready: boolean; active: boolean }>()
const emit = defineEmits<{ reviewClass: [year: number, username: string] }>()
const auth = useAuthStore()
const years = useYearStore()
const template = ref<File>()
const grades = ref<File>()
const busy = ref(false)
const feedback = ref('')
const unassigned = ref<Schemas['UnassignedStudent'][]>([])
const rosterError = ref('')
let rosterRequest = 0
async function loadUnassigned() {
  const request = ++rosterRequest
  const year = years.selected
  rosterError.value = ''
  if (!props.active || year?.rule_code !== 'ujn-2020-023' || !props.className) {
    unassigned.value = []
    return
  }
  try {
    const list = unwrap(
      await auth.api.GET('/api/v1/years/{year_id}/unassigned-students', {
        params: { path: { year_id: year.id } },
      }),
    )
    if (request === rosterRequest) unassigned.value = list
  } catch (e) {
    if (request === rosterRequest) rosterError.value = errorMessage(e)
  }
}
watch(
  [
    () => years.selected?.id,
    () => years.selected?.rule_code,
    () => Boolean(props.className),
    () => props.active,
  ],
  () => {
    unassigned.value = []
    void loadUnassigned()
  },
  { immediate: true },
)
watch([() => props.className, () => years.selectedId, () => props.active], () => {
  feedback.value = ''
})
function file(e: Event) {
  return (e.target as HTMLInputElement).files?.[0]
}

async function download() {
  if (busy.value || !template.value || !grades.value || years.selectedId === null) return
  busy.value = true
  feedback.value = ''
  const exportYear = years.selectedId
  const exportClass = props.className
  const form = new FormData()
  form.append('template', template.value)
  form.append('grades', grades.value)
  try {
    const result = await auth.api.POST('/api/v1/years/{year_id}/school-export', {
      params: { path: { year_id: years.selectedId }, query: { class_name: props.className } },
      body: { template: template.value.name, grades: grades.value.name },
      bodySerializer: () => form,
      parseAs: 'blob',
    })
    const blob = unwrap(result) as Blob
    saveBlob(blob, filenameFrom(result.response, '附件3.xls'))
    if (years.selectedId !== exportYear || props.className !== exportClass) return
    const count = Number(result.response.headers.get('X-School-Range-Warnings'))
    feedback.value = count
      ? `已导出。按 023 号文件计算后，有 ${count} 人超过系统手册列出的分项范围，请在提交前核对。`
      : '已导出学校附件 3。'
    const missing = Number(result.response.headers.get('X-Unassigned-Students'))
    if (missing) feedback.value += ` 导出时本学年有 ${missing} 名学生未归班，请核对名单。`
    await loadUnassigned()
  } catch (e) {
    ElMessage.error(errorMessage(e))
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section v-if="years.selected?.rule_code === 'ujn-2020-023'">
    <h3>导出学校附件 3</h3>
    <p>
      在上方填写一个班级。等级表须含“学号”“体质测试总评等级”，可附“体质测试总评分数”。免测须有核定报送值。
    </p>
    <p v-if="rosterError" role="alert">
      未能读取未归班名单。{{ rosterError }}
      <el-button link type="primary" @click="loadUnassigned">重试</el-button>
    </p>
    <details v-if="unassigned.length && years.selectedId !== null">
      <summary>本学年有 {{ unassigned.length }} 名学生未归班，核对名单</summary>
      <p>这些学生尚未列入任何班级的附件 3。核定班级后可重新导出。</p>
      <el-table :data="unassigned" size="small" max-height="320">
        <el-table-column prop="username" label="学号" />
        <el-table-column prop="name" label="姓名" />
        <el-table-column label="操作">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              @click="emit('reviewClass', years.selectedId!, row.username)"
              >核定班级</el-button
            >
          </template>
        </el-table-column>
      </el-table>
    </details>
    <div class="toolbar">
      <label
        >学校空白模板 <input type="file" accept=".xls" @change="template = file($event)"
      /></label>
      <label
        >核定体测等级表 <input type="file" accept=".csv,.xlsx" @change="grades = file($event)"
      /></label>
      <el-button
        :disabled="!ready || !className || !template || !grades"
        :loading="busy"
        @click="download"
        >导出附件 3（.xls）</el-button
      >
    </div>
    <p v-if="feedback" role="status">{{ feedback }}</p>
  </section>
</template>

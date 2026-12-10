<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { ref, watch } from 'vue'

import { unwrap } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'
import { filenameFrom, saveBlob } from '@/utils/files'

const props = defineProps<{ className: string; ready: boolean }>()
const auth = useAuthStore()
const years = useYearStore()
const template = ref<File>()
const grades = ref<File>()
const busy = ref(false)
const feedback = ref('')
watch([() => props.className, () => years.selectedId], () => {
  feedback.value = ''
})
function file(e: Event) {
  return (e.target as HTMLInputElement).files?.[0]
}

async function download() {
  if (busy.value || !template.value || !grades.value || years.selectedId === null) return
  busy.value = true
  feedback.value = ''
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
    const count = Number(result.response.headers.get('X-School-Range-Warnings'))
    feedback.value = count
      ? `已导出。按 023 号文件计算后，有 ${count} 人超过系统手册列出的分项范围，请在提交前核对。`
      : '已导出学校附件 3。'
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

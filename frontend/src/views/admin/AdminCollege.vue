<script setup lang="ts">
import { ElMessage, type UploadRequestOptions } from 'element-plus'
import { reactive, ref, watch } from 'vue'

import { type Schemas, unwrap } from '@/api/client'
import DeductionEditor from '@/components/DeductionEditor.vue'
import YearSelect from '@/components/YearSelect.vue'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'
import { fileUpload } from '@/utils/files'

const auth = useAuthStore()
const years = useYearStore()
const result = ref<Schemas['CollegeImportResult'] | null>(null)

const fields: Record<Schemas['ScoreField'], string> = {
  gpa: '学年 GPA',
  elective_average: '通选课学分加权平均分',
  quality_direct: '已核定综合素质净分',
  political: '政治素养',
  morality: '品德修养',
  discipline: '纪律观念',
  integrity: '诚信评价',
  second_classroom: '第二课堂积分',
  public_service: '公益劳动次数',
  fitness_test: '体测总成绩',
  dorm_check: '宿舍检查平均分',
  moral_deduction: '思想品德附减分合计',
}
const correction = reactive({
  username: '',
  field: 'gpa' as Schemas['ScoreField'],
  value: '',
  reason: '',
})
const saving = ref(false)
watch(
  () => years.selectedId,
  () => {
    Object.assign(correction, { username: '', value: '', reason: '', field: 'gpa' })
    result.value = null
  },
)

async function saveValue(): Promise<void> {
  const year = years.selectedId
  if (year === null || saving.value) return
  saving.value = true
  try {
    unwrap(
      await auth.api.PUT('/api/v1/years/{year_id}/college-data/{username}/{field}', {
        params: { path: { year_id: year, username: correction.username, field: correction.field } },
        body: { value: correction.value, reason: correction.reason },
      }),
    )
    if (years.selectedId === year) {
      correction.value = ''
      correction.reason = ''
      ElMessage.success('已保存核定数值，请在核算页重新核算')
    }
  } catch (e) {
    ElMessage.error(errorMessage(e))
  } finally {
    saving.value = false
  }
}

async function upload(options: UploadRequestOptions): Promise<void> {
  if (years.selectedId === null) {
    ElMessage.warning('请先选择学年')
    return
  }
  try {
    result.value = unwrap(
      await auth.api.POST('/api/v1/years/{year_id}/college-data/import', {
        params: { path: { year_id: years.selectedId } },
        ...fileUpload(options.file),
      }),
    )
    ElMessage.success(`导入完成：变化 ${result.value.changed} 项`)
  } catch (e) {
    ElMessage.error(errorMessage(e))
  }
}
</script>

<template>
  <section>
    <h3>导入学院成绩表</h3>
    <p class="muted">
      表头需含“学号”（没有学号时用“班级”和“姓名”两列找学生）；其余列按关键词识别：学分绩点、第二课堂（到梦空间的“积分总和”）、公益劳动（志愿章的“总章数”）、体测、宿舍、政治素养、品德修养、纪律观念、诚信评价、综合素质评价总分。Excel
      的每个工作表分别识别。思想品德四项可填评议名单，在“思想品德附减分”列填写核定减分合计。学年 GPA
      请使用教务学年成绩表。到梦空间汇总的参与结束日期应早于学年结束当年的 9 月 1 日。023
      号学年导入通选课表时，文件名或工作表名应含“通选课”或“通识选修”，系统只读取“学分加权平均分”。体测表的“总成绩”按体测分导入，文件名或工作表名应含“体测”或“体质健康”。免测、争议数值及未匹配名册的行在“核算”页列为待办。已核实的零分请填写
      0。
    </p>
    <div class="toolbar">
      <YearSelect />
      <el-upload :show-file-list="false" :http-request="upload" accept=".xlsx,.csv">
        <el-button type="primary">选择文件并导入</el-button>
      </el-upload>
    </div>
    <template v-if="result">
      <el-descriptions :column="2" border class="gap">
        <el-descriptions-item label="数据行">{{ result.rows }}</el-descriptions-item>
        <el-descriptions-item label="批次">#{{ result.batch_id }}</el-descriptions-item>
        <el-descriptions-item label="有变化">{{ result.changed }}</el-descriptions-item>
        <el-descriptions-item label="无变化">{{ result.unchanged }}</el-descriptions-item>
      </el-descriptions>
      <p>
        识别的列：
        <el-tag v-for="(field, header) in result.mapped_columns" :key="header" class="tag">
          {{ header }} → {{ field }}
        </el-tag>
      </p>
      <p v-if="result.ignored_columns.length">
        忽略的列：
        <el-tag v-for="h in result.ignored_columns" :key="h" type="info" class="tag">{{
          h
        }}</el-tag>
      </p>
      <el-table v-if="result.errors.length" :data="result.errors" size="small">
        <el-table-column prop="row" label="行" width="70" />
        <el-table-column prop="message" label="问题" />
      </el-table>
    </template>
    <h3>单项补录</h3>
    <el-form label-width="88px" class="correction" @submit.prevent="saveValue">
      <el-form-item label="学号"
        ><el-input v-model.trim="correction.username" placeholder="学生学号"
      /></el-form-item>
      <el-form-item label="成绩项"
        ><el-select v-model="correction.field"
          ><el-option
            v-for="(label, key) in fields"
            :key="key"
            :label="label"
            :value="key"
            :disabled="
              key === 'elective_average' && years.selected?.rule_code !== 'ujn-2020-023'
            " /></el-select
      ></el-form-item>
      <el-form-item label="核定数值"
        ><el-input v-model.trim="correction.value" placeholder="按原始材料填写，真实零分填 0"
      /></el-form-item>
      <el-form-item label="补录依据"
        ><el-input
          v-model.trim="correction.reason"
          placeholder="填写材料来源或复核结论"
          maxlength="1000"
      /></el-form-item>
      <el-form-item
        ><el-button
          type="primary"
          native-type="submit"
          :loading="saving"
          :disabled="
            !years.selectedId || !correction.username || !correction.value || !correction.reason
          "
          >保存补录</el-button
        ></el-form-item
      >
    </el-form>
    <DeductionEditor />
  </section>
</template>

<style scoped>
.correction {
  max-width: 460px;
}
.gap {
  margin: 12px 0;
}

.tag {
  margin: 0 4px 4px 0;
}
</style>

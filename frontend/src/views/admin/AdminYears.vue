<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { nextTick, onMounted, reactive, ref, watch } from 'vue'

import { ApiError, type Schemas, unwrap } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'
import { formatTime, YEAR_STATUS } from '@/utils/format'

type Year = Schemas['YearOut']

type YearStatus = Schemas['YearStatus']

// 与后端一致的状态流转（后端会再次校验）：未开放 → 申报中 ⇄ 审核中 → 已结束
const NEXT: Record<YearStatus, YearStatus[]> = {
  draft: ['open'],
  open: ['reviewing'],
  reviewing: ['open', 'closed'],
  closed: [],
}

const props = defineProps<{ target?: { year: number; username: string } }>()
const rosterHeading = ref<HTMLElement>()
const closeIssues = ref<Schemas['ReadinessRow'][]>([])
const closeYear = ref('')
const showIssues = ref(false)
const auth = useAuthStore()
const years = useYearStore()
const rules = ref<Schemas['RuleVersionOut'][]>([])
const form = reactive({ name: '', rule_version_id: undefined as number | undefined })

const roster = reactive({
  year: undefined as number | undefined,
  username: '',
  className: '',
  reason: '',
})
const originalClass = ref<string>()
const lookup = ref('')
function identity(): string {
  return JSON.stringify([roster.year, roster.username])
}
async function lookupClass(): Promise<void> {
  if (!roster.year || !roster.username) return
  const key = identity()
  lookup.value = ''
  try {
    const data = unwrap(
      await auth.api.GET('/api/v1/years/{year_id}/classes/{username}', {
        params: { path: { year_id: roster.year, username: roster.username } },
      }),
    )
    if (identity() !== key) return
    originalClass.value = data.class_name ?? ''
    roster.className = originalClass.value
    roster.reason = ''
    lookup.value = key
  } catch (e) {
    ElMessage.error(errorMessage(e))
  }
}
watch(
  () => props.target,
  async (target) => {
    if (!target) return
    roster.year = target.year
    roster.username = target.username
    await lookupClass()
    await nextTick()
    rosterHeading.value?.focus()
  },
  { immediate: true },
)

async function saveClass(): Promise<void> {
  if (!roster.year || lookup.value !== identity()) return
  const key = identity()
  try {
    const data = unwrap(
      await auth.api.PUT('/api/v1/years/{year_id}/classes/{username}', {
        params: { path: { year_id: roster.year, username: roster.username } },
        body: { class_name: roster.className, reason: roster.reason },
      }),
    )
    if (key === identity()) originalClass.value = data.class_name ?? ''
    ElMessage.success('学年归属班级已保存')
  } catch (e) {
    ElMessage.error(errorMessage(e))
  }
}

async function load(): Promise<void> {
  try {
    rules.value = unwrap(await auth.api.GET('/api/v1/rules'))
    await years.load()
  } catch (e) {
    ElMessage.error(errorMessage(e))
  }
}

onMounted(load)

async function create(): Promise<void> {
  if (!form.name || form.rule_version_id === undefined) {
    ElMessage.warning('请填写学年并选择规则版本')
    return
  }
  try {
    const year = unwrap(
      await auth.api.POST('/api/v1/years', {
        body: { name: form.name, rule_version_id: form.rule_version_id },
      }),
    )
    ElMessage.success(`已新建学年 ${year.name}`)
    form.name = ''
    await years.load()
    years.select(year.id)
  } catch (e) {
    ElMessage.error(errorMessage(e))
  }
}

async function move(year: Schemas['YearOut'], status: YearStatus): Promise<void> {
  try {
    unwrap(
      await auth.api.PATCH('/api/v1/years/{year_id}/status', {
        params: { path: { year_id: year.id } },
        body: { status },
      }),
    )
    ElMessage.success(`${year.name}：${YEAR_STATUS[status]}`)
    await years.load()
  } catch (e) {
    if (
      status === 'closed' &&
      e instanceof ApiError &&
      e.status === 409 &&
      Array.isArray(e.details)
    ) {
      closeYear.value = year.name
      closeIssues.value = e.details
      showIssues.value = true
    } else {
      ElMessage.error(errorMessage(e))
    }
  }
}
</script>

<template>
  <section>
    <h3>学年</h3>
    <el-form inline class="toolbar" @submit.prevent="create">
      <el-input v-model.trim="form.name" placeholder="如 2025-2026" style="width: 140px" />
      <el-select v-model="form.rule_version_id" placeholder="规则版本" style="width: 220px">
        <el-option
          v-for="r in rules"
          :key="r.id"
          :value="r.id"
          :label="`${r.rule_id} ${r.version}${r.has_ability_catalog ? '' : '（无申报目录）'}`"
        />
      </el-select>
      <el-button type="primary" native-type="submit">新建学年</el-button>
    </el-form>
    <el-table :data="years.years" size="small" class="gap">
      <el-table-column prop="name" label="学年" min-width="110" />
      <el-table-column label="规则版本" min-width="140">
        <template #default="{ row }">
          {{ rules.find((r) => r.id === row.rule_version_id)?.rule_id }}
          {{ rules.find((r) => r.id === row.rule_version_id)?.version }}
        </template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">{{ YEAR_STATUS[row.status as YearStatus] }}</template>
      </el-table-column>
      <el-table-column label="操作" min-width="180">
        <template #default="{ row }">
          <el-button
            v-for="next in NEXT[row.status as YearStatus]"
            :key="next"
            size="small"
            @click="move(row as Year, next)"
          >
            设为{{ YEAR_STATUS[next] }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="showIssues" :title="`${closeYear} 学年尚不能关闭`" width="min(680px, 94vw)">
      <p>请按下表补录或复核资料，完成核算后再次关闭学年。</p>
      <el-table :data="closeIssues" max-height="420" size="small">
        <el-table-column prop="student_username" label="学号" min-width="95" />
        <el-table-column label="姓名" min-width="75">
          <template #default="{ row }">{{ row.student_name || '待匹配原表行' }}</template>
        </el-table-column>
        <el-table-column prop="class_name" label="学年班级" min-width="90" />
        <el-table-column label="待处理事项" min-width="175">
          <template #default="{ row }">{{ row.issues.join('、') }}</template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <h3 ref="rosterHeading" tabindex="-1">学年综测归属班级</h3>
    <el-form inline class="toolbar" @submit.prevent="lookupClass">
      <el-select
        v-model="roster.year"
        data-testid="roster-year"
        aria-label="名册学年"
        placeholder="选择学年"
        style="width: 160px"
      >
        <el-option v-for="y in years.years" :key="y.id" :label="y.name" :value="y.id" />
      </el-select>
      <el-input
        v-model.trim="roster.username"
        aria-label="名册账号"
        placeholder="学号或审核员账号"
        style="width: 180px"
      />
      <el-button native-type="submit" :disabled="!roster.year || !roster.username"
        >查询归属班级</el-button
      >
    </el-form>
    <div v-if="lookup === identity()">
      <p>本学年归属班级为 {{ originalClass || '待核定' }}</p>
      <p v-if="years.years.find((y) => y.id === roster.year)?.status === 'closed'">
        学年已结束。更正会更新历史成绩和导出的班级归属，已发布的公示保留原快照。
      </p>
      <el-form inline class="toolbar" @submit.prevent="saveClass">
        <el-input
          v-model.trim="roster.className"
          aria-label="核定班级"
          placeholder="核定班级"
          maxlength="64"
          style="width: 160px"
        />
        <el-input
          v-model.trim="roster.reason"
          aria-label="班级核定依据"
          placeholder="核定依据（如学年名册及行号）"
          maxlength="255"
          style="width: 260px"
        />
        <el-button
          native-type="submit"
          type="primary"
          :disabled="!roster.reason || !roster.className || originalClass === roster.className"
          >保存学年班级</el-button
        >
      </el-form>
    </div>

    <h3>规则版本</h3>
    <p class="muted">
      新建学年时，可选择按济大信息院字〔2020〕023号核算。先在服务器运行
      <code
        >uv run zongce load-rules rules/ujn-2020-023.json --catalog
        rules/ability-catalog-xxgc-2020.json</code
      >。
    </p>
    <el-table :data="rules" size="small">
      <el-table-column prop="rule_id" label="规则" min-width="100" />
      <el-table-column prop="version" label="版本" width="80" />
      <el-table-column prop="title" label="名称" min-width="200" />
      <el-table-column label="申报目录" width="90">
        <template #default="{ row }">{{ row.has_ability_catalog ? '有' : '无' }}</template>
      </el-table-column>
      <el-table-column label="SHA-256" min-width="120">
        <template #default="{ row }">
          <code>{{ row.sha256.slice(0, 12) }}</code>
        </template>
      </el-table-column>
      <el-table-column label="导入时间" width="150">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
    </el-table>
  </section>
</template>

<style scoped>
.gap {
  margin: 12px 0 24px;
}
</style>

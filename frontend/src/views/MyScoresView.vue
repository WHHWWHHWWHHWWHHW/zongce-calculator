<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { computed, ref, watch } from 'vue'

import { type Schemas, unwrap } from '@/api/client'
import ScoreItems, { type ScoreItem } from '@/components/ScoreItems.vue'
import YearSelect from '@/components/YearSelect.vue'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'
import { formatTime, scoreText } from '@/utils/format'
import { loadRuleNames } from '@/utils/rules'

const auth = useAuthStore()
const years = useYearStore()
const score = ref<Schemas['StoredScoreOut'] | null>(null)
const names = ref<Record<string, string>>({})
const loading = ref(false)

const items = computed(() => (score.value?.detail.items as ScoreItem[] | undefined) ?? [])

type AwardRow = {
  id: number
  score: string
  event_key?: string
  work_key?: string
  review_issue?: string
  superseded_by?: number[]
}
const awards = computed(
  () =>
    (score.value?.detail.ability as { declarations?: AwardRow[] } | undefined)?.declarations ?? [],
)
const deductions = computed(
  () =>
    (score.value?.detail.deductions as
      | { incident: string; label: string; source: string; counted: string; points: string }[]
      | undefined) ?? [],
)
async function load(): Promise<void> {
  score.value = null
  if (years.selectedId === null) return
  loading.value = true
  try {
    const rows = unwrap(
      await auth.api.GET('/api/v1/years/{year_id}/scores', {
        params: { path: { year_id: years.selectedId } },
      }),
    )
    score.value = rows.find((r) => r.student_username === auth.user?.username) ?? null
    if (score.value) names.value = await loadRuleNames(score.value.rule_version_id)
  } catch (e) {
    ElMessage.error(errorMessage(e))
  } finally {
    loading.value = false
  }
}

watch(() => years.selectedId, load, { immediate: true })
</script>

<template>
  <div v-loading="loading" class="page">
    <div class="page-header">
      <h2>我的成绩</h2>
      <YearSelect />
    </div>
    <el-empty v-if="!score && !loading" description="学院尚未核算本学年成绩" />
    <template v-if="score">
      <el-alert
        v-if="score.issues.length"
        type="warning"
        :closable="false"
        title="当前成绩为预估"
        :description="score.issues.join('、')"
      />
      <el-descriptions :column="2" border class="summary">
        <el-descriptions-item :label="score.issues.length ? '预估综合测评成绩' : '综合测评成绩'">
          <strong class="score final" data-testid="my-final">{{ score.final_score }}</strong>
        </el-descriptions-item>
        <el-descriptions-item label="学业水平（GPA）">{{ score.gpa }}</el-descriptions-item>
        <el-descriptions-item label="综合素质评价">{{ score.quality_total }}</el-descriptions-item>
        <el-descriptions-item label="思想品德行为习惯">
          {{ scoreText(score.moral_total) }}
        </el-descriptions-item>
        <el-descriptions-item label="综合能力表现">
          {{ scoreText(score.competence_total) }}
        </el-descriptions-item>
        <el-descriptions-item label="能力分审核合计">{{
          scoreText(score.ability_approved_total)
        }}</el-descriptions-item>
        <el-descriptions-item label="能力分实际计入"
          >{{ score.ability_total
          }}<span v-if="score.competence_total === null"
            >（已直接录入净分）</span
          ></el-descriptions-item
        >
      </el-descriptions>
      <p class="muted">核算时间：{{ formatTime(score.computed_at) }}</p>
      <h3>计分明细</h3>
      <ScoreItems :items="items" :names="names" />
      <template v-if="awards.length"
        ><h3>能力分审核明细</h3>
        <ul>
          <li v-for="row in awards" :key="row.id">
            申报 #{{ row.id }} · 审核 {{ row.score }} 分
            <span v-if="row.event_key"> · {{ row.event_key }}</span
            ><span v-if="row.work_key"> · {{ row.work_key }}</span>
            <span v-if="row.review_issue"> · 暂缓计入：{{ row.review_issue }}</span>
            <span v-if="row.superseded_by">
              · 重复项目，取申报 #{{ row.superseded_by.join('、#') }}</span
            >
          </li>
        </ul></template
      >
      <template v-if="deductions.length"
        ><h3>附减分台账（封顶前）</h3>
        <ul>
          <li v-for="row in deductions" :key="row.incident + row.label">
            {{ row.incident }} · {{ row.label }} · {{ row.source }} · 核定 {{ row.points }}，计入
            {{ row.counted }}
          </li>
        </ul>
      </template>
    </template>
  </div>
</template>

<style scoped>
.summary {
  margin-bottom: 8px;
}

.final {
  font-size: 20px;
  color: var(--el-color-primary);
}
</style>

<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { ref, watch } from 'vue'

import { type Schemas, unwrap } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useYearStore } from '@/stores/year'
import { errorMessage } from '@/utils/errors'

const auth = useAuthStore()
const years = useYearStore()
const username = ref('')
const revision = ref<number | null>(null)
const entries = ref<Schemas['DeductionEntry'][]>([])
const kinds = ref<Record<string, [string, string | null]>>({})
const reason = ref('')
const busy = ref(false)
watch([username, () => years.selectedId], () => {
  revision.value = null
  entries.value = []
  reason.value = ''
})

async function load() {
  const year = years.selectedId
  const student = username.value
  if (year === null || !student || busy.value) return
  busy.value = true
  revision.value = null
  try {
    const [types, list] = await Promise.all([
      auth.api.GET('/api/v1/scores/deduction-kinds'),
      auth.api.GET('/api/v1/years/{year_id}/deductions/{username}', {
        params: { path: { year_id: year, username: student } },
      }),
    ])
    if (years.selectedId !== year || username.value !== student) return
    kinds.value = Object.fromEntries(
      Object.entries(unwrap(types)).map(([code, value]) => [
        code,
        [value[0] ?? code, value[1] ?? null],
      ]),
    )
    const register = unwrap(list)
    entries.value = register.entries
    revision.value = register.revision
    reason.value = ''
  } catch (e) {
    ElMessage.error(errorMessage(e))
  } finally {
    busy.value = false
  }
}

async function save() {
  const year = years.selectedId
  if (year === null || revision.value === null || busy.value) return
  busy.value = true
  try {
    unwrap(
      await auth.api.PUT('/api/v1/years/{year_id}/deductions/{username}', {
        params: { path: { year_id: year, username: username.value } },
        body: {
          revision: revision.value,
          reason: reason.value,
          entries: entries.value.map((e) => ({
            ...e,
            points: kinds.value[e.kind]?.[1] ?? (e.points || null),
          })),
        },
      }),
    )
    revision.value += 1
    reason.value = ''
    ElMessage.success('附减分台账已保存，请重新核算')
  } catch (e) {
    ElMessage.error(errorMessage(e))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section v-if="years.selected?.rule_code === 'ujn-2020-023'">
    <h3>逐项核定思想品德附减分</h3>
    <p>同一事实的三查通报和校级处分请使用相同事项编号。来源填写通报文号或可复核的材料页码。</p>
    <div class="toolbar">
      <el-input
        v-model.trim="username"
        :disabled="busy"
        placeholder="学生学号"
        style="width: 170px"
      />
      <el-button :disabled="!username || busy" @click="load">读取台账</el-button>
    </div>
    <template v-if="revision !== null">
      <fieldset v-for="(entry, i) in entries" :key="i" :disabled="busy">
        <legend>扣分事项 {{ i + 1 }}</legend>
        <el-input
          v-model.trim="entry.incident"
          aria-label="事项编号"
          placeholder="事项编号"
          maxlength="100"
        />
        <el-select
          v-model="entry.kind"
          aria-label="扣分条款"
          placeholder="扣分条款"
          @change="entry.points = null"
        >
          <el-option v-for="([label], code) in kinds" :key="code" :label="label" :value="code" />
        </el-select>
        <el-input
          v-model.trim="entry.source"
          aria-label="依据"
          placeholder="通报文号或材料出处"
          maxlength="300"
        />
        <el-input
          v-if="kinds[entry.kind]?.[1] === null"
          v-model="entry.points"
          aria-label="核定扣分"
          placeholder="通报核定分值"
        />
        <span v-else-if="kinds[entry.kind]">规定扣 {{ kinds[entry.kind]?.[1] }} 分</span>
        <el-button link type="danger" :disabled="busy" @click="entries.splice(i, 1)"
          >移除此项</el-button
        >
      </fieldset>
      <div class="toolbar">
        <el-button :disabled="busy" @click="entries.push({ incident: '', kind: '', source: '' })"
          >增加事项</el-button
        >
        <el-input v-model.trim="reason" placeholder="本次核定或更正依据" style="max-width: 320px" />
        <el-button :disabled="!reason || busy" type="primary" @click="save">保存台账</el-button>
      </div>
    </template>
  </section>
</template>

<style scoped>
fieldset {
  display: grid;
  gap: 8px;
  margin: 12px 0;
  max-width: 600px;
}
</style>

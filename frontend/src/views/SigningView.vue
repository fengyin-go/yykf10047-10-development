<template>
  <section class="page" data-module="signing">
    <header class="page-head">
      <div>
        <h2>审签委派</h2>
        <p class="page-desc">
          实验项目没有临时委派方案审批的权限；这里有起止日期的审签代理，
          代理人只能批准委派范围内的方案，审批结果同步到项目启用清单。
        </p>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="signing-error">{{ errorMessage }}</p>
    <p v-if="notice" class="notice" data-testid="signing-notice">{{ notice }}</p>

    <form class="filter-bar" data-testid="delegation-form" @submit.prevent="submitDelegation">
      <label class="filter-item"><span>项目</span>
        <input v-model="form.project" data-testid="delegation-project" placeholder="项目名称或id" required />
      </label>
      <label class="filter-item"><span>代理人</span>
        <input v-model="form.delegate" data-testid="delegation-delegate" required />
      </label>
      <label class="filter-item"><span>方案id</span>
        <input v-model="form.protocolId" data-testid="delegation-protocol" placeholder="甲/乙同编号时按id区分" required />
      </label>
      <label class="filter-item"><span>起始日期</span>
        <input v-model="form.start" type="date" data-testid="delegation-start" required />
      </label>
      <label class="filter-item"><span>结束日期</span>
        <input v-model="form.end" type="date" data-testid="delegation-end" required />
      </label>
      <button class="btn primary" data-testid="delegation-submit" type="submit">登记委派</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th>委派id</th><th>项目</th><th>负责人</th><th>代理人</th><th>方案</th>
          <th>授权期限</th><th>状态</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in delegations" :key="row.id">
          <td>{{ row.id }}</td>
          <td>{{ row.项目名称 }}</td>
          <td>{{ row.负责人 }}</td>
          <td>{{ row.代理人 }}</td>
          <td>{{ row.方案编号 }}（id {{ row.方案ids.join('、') }}，{{ row.方案版本 }}）</td>
          <td>{{ row.起始日期 }} 至 {{ row.结束日期 }}</td>
          <td>{{ row.状态 }}</td>
          <td>
            <input v-model="revokeEffective[row.id]" type="datetime-local" />
            <button class="link" type="button" @click="revoke(row)">收回</button>
          </td>
        </tr>
        <tr v-if="!delegations.length"><td colspan="8" class="empty-state">暂无审签委派</td></tr>
      </tbody>
    </table></div>

    <header class="page-head"><div><h3>委派审签办件</h3></div></header>
    <form class="filter-bar" data-testid="accept-form" @submit.prevent="submitAccept">
      <label class="filter-item"><span>项目</span>
        <input v-model="acceptForm.project" data-testid="accept-project" required />
      </label>
      <label class="filter-item"><span>方案id</span>
        <input v-model="acceptForm.protocolId" data-testid="accept-protocol" required />
      </label>
      <label class="filter-item"><span>签署者</span>
        <input v-model="acceptForm.signer" data-testid="accept-signer" required />
      </label>
      <button class="btn primary" data-testid="accept-submit" type="submit">受理办件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th>办件id</th><th>项目</th><th>方案</th><th>代理人</th><th>渠道</th>
          <th>受理时点</th><th>授权期限</th><th>状态</th><th>受理凭证</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in workItems" :key="row.id" :data-testid="`work-item-${row.id}`">
          <td>{{ row.id }}</td>
          <td>{{ row.项目名称 }}</td>
          <td>{{ row.方案编号 }}（id {{ row.方案id }}）</td>
          <td>{{ row.代理人 }}</td>
          <td>{{ row.渠道 }}</td>
          <td>{{ row.受理时点 }}</td>
          <td>{{ row.授权期限 }}</td>
          <td>{{ row.状态 }}</td>
          <td class="mono">{{ row.受理凭证 }}</td>
        </tr>
        <tr v-if="!workItems.length"><td colspan="9" class="empty-state">暂无审签办件</td></tr>
      </tbody>
    </table></div>

    <form class="filter-bar" data-testid="approve-form" @submit.prevent="submitApprove">
      <label class="filter-item"><span>办件id</span>
        <input v-model="approveForm.itemId" data-testid="approve-item" required />
      </label>
      <label class="filter-item"><span>签署者</span>
        <input v-model="approveForm.signer" data-testid="approve-signer" required />
      </label>
      <label class="filter-item"><span>受理凭证</span>
        <input v-model="approveForm.receipt" data-testid="approve-receipt" required />
      </label>
      <label class="filter-item"><span>请求编号</span>
        <input v-model="approveForm.key" data-testid="approve-key" required />
      </label>
      <button class="btn primary" data-testid="approve-submit" type="submit">批准方案</button>
    </form>

    <div v-if="lastDecision" class="result-card" data-testid="approve-result">
      <h3>审批回执{{ lastDecision.重放 ? '（重放原决定）' : '' }}</h3>
      <p>决定id：{{ lastDecision.决定id }}｜结果：{{ lastDecision.结果 }}｜启用结果：{{ lastDecision.启用结果 }}</p>
      <p>签署者：{{ lastDecision.签署者 }}｜渠道：{{ lastDecision.渠道 }}｜授权期限：{{ lastDecision.授权期限 }}</p>
      <p>依据：{{ lastDecision.依据说明 }}</p>
      <p v-if="lastDecision.说明">{{ lastDecision.说明 }}</p>
    </div>

    <header class="page-head"><div><h3>项目启用清单</h3></div></header>
    <form class="filter-bar" @submit.prevent="loadEnablement">
      <label class="filter-item"><span>项目</span>
        <input v-model="enableProject" data-testid="enable-project" required />
      </label>
      <label class="filter-item"><span>方案id（可选）</span>
        <input v-model="enableProtocol" data-testid="enable-protocol" />
      </label>
      <button class="btn" data-testid="enable-load" type="submit">读取清单</button>
    </form>
    <div v-if="enablement" class="table-scroll" data-testid="enablement">
      <table class="data-table">
        <thead><tr><th>方案</th><th>启用结果</th><th>本次决定id</th><th>签署者</th><th>授权期限</th></tr></thead>
        <tbody>
          <tr v-for="row in enablement.本次启用结果" :key="row.方案id">
            <td>{{ row.方案编号 }}（id {{ row.方案id }}）</td><td>{{ row.启用结果 }}</td>
            <td>{{ row.本次决定id }}</td><td>{{ row.签署者 }}</td><td>{{ row.授权期限 }}</td>
          </tr>
          <tr v-if="!enablement.本次启用结果.length"><td colspan="5" class="empty-state">本项目暂无启用结果</td></tr>
        </tbody>
      </table>
      <h4>历史授权（{{ enablement.历史授权.length }} 次）</h4>
      <table class="data-table">
        <thead><tr><th>决定id</th><th>委派id</th><th>签署者</th><th>受理时点</th><th>授权期限</th><th>结果</th></tr></thead>
        <tbody>
          <tr v-for="row in enablement.历史授权" :key="row.决定id">
            <td>{{ row.决定id }}</td><td>{{ row.委派id }}</td><td>{{ row.签署者 }}</td>
            <td>{{ row.受理时点 }}</td><td>{{ row.授权期限 }}</td><td>{{ row.结果 }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  acceptWorkItem,
  approveWorkItem,
  checkQualification,
  createDelegation,
  fetchEnablement,
  listDelegations,
  listWorkItems,
  revokeDelegation,
} from '@/api/signing'
import type { Decision, Delegation, Enablement, WorkItem } from '@/data/signing'

const errorMessage = ref('')
const notice = ref('')
const delegations = ref<Delegation[]>([])
const workItems = ref<WorkItem[]>([])
const revokeEffective = reactive<Record<number, string>>({})
const lastDecision = ref<Decision | null>(null)
const enableProject = ref('1')
const enableProtocol = ref('')
const enablement = ref<Enablement | null>(null)

const form = reactive({ project: '实验项目甲', delegate: '', protocolId: '', start: '', end: '' })
const acceptForm = reactive({ project: '实验项目甲', protocolId: '', signer: '' })
const approveForm = reactive({ itemId: '', signer: '', receipt: '', key: '' })

function fail(error: unknown, fallback: string) {
  errorMessage.value = error instanceof Error ? error.message : fallback
  notice.value = ''
}

async function reload() {
  const [delegationResult, itemResult] = await Promise.all([
    listDelegations(),
    listWorkItems(),
  ])
  delegations.value = delegationResult.items ?? []
  workItems.value = itemResult.items ?? []
}

async function submitDelegation() {
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await createDelegation({
      项目: form.project,
      代理人: form.delegate,
      方案id: Number(form.protocolId),
      起始日期: form.start,
      结束日期: form.end,
    })
    if (!result.ok) throw new Error(result.message)
    notice.value = `委派 ${result.delegation.id} 已登记`
    await reload()
  } catch (error) {
    fail(error, '登记委派失败')
  }
}

async function revoke(row: Delegation) {
  errorMessage.value = ''
  try {
    const result = await revokeDelegation(row.id, revokeEffective[row.id] || undefined)
    if (!result.ok) throw new Error(result.message)
    notice.value = `委派 ${row.id} 已收回`
    await reload()
  } catch (error) {
    fail(error, '收回委派失败')
  }
}

async function submitAccept() {
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await acceptWorkItem({
      项目: acceptForm.project,
      方案id: Number(acceptForm.protocolId),
      签署者: acceptForm.signer,
    })
    if (!result.ok) throw new Error(result.message)
    notice.value = `办件 ${result.work_item.id} 已受理，受理凭证 ${result.work_item.受理凭证}`
    await reload()
  } catch (error) {
    fail(error, '受理办件失败')
  }
}

async function submitApprove() {
  errorMessage.value = ''
  notice.value = ''
  lastDecision.value = null
  try {
    const result = await approveWorkItem(Number(approveForm.itemId), {
      签署者: approveForm.signer,
      受理凭证: approveForm.receipt,
      请求编号: approveForm.key,
    })
    if (!result.ok) throw new Error(result.message)
    lastDecision.value = result.decision
    const verdict = await checkQualification({
      受理凭证: approveForm.receipt,
      签署者: approveForm.signer,
    })
    notice.value = `批准完成；V3 ${verdict.qualification?.可启用 ? '可启用' : '不可启用'}`
    await reload()
  } catch (error) {
    fail(error, '批准失败')
  }
}

async function loadEnablement() {
  errorMessage.value = ''
  try {
    const result = await fetchEnablement(
      Number(enableProject.value),
      enableProtocol.value ? Number(enableProtocol.value) : undefined,
    )
    if (!result.ok) throw new Error(result.message)
    enablement.value = result.enablement
  } catch (error) {
    fail(error, '读取启用清单失败')
  }
}

onMounted(() => {
  void reload()
})
</script>

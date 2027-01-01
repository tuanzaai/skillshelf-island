// Activity, directory estimates and evaluation receipts have different units and scopes.
import {
  app, allSkills, get, title, meta, usage, evidenceFor, shortPath, queryMatches,
  platform, scopes, intentNames, age, dateLabel, today, findings, isLark,
} from './library.js'
import {
  h, n, action, attr, badge, btn, link, alert, empty, select, tabs, search, section, logo, ico,
} from './ui.js'

const valueOf = x => app.lifecycle?.byId?.[x.id]
const later = x => !!meta(x).laterUntil && meta(x).laterUntil > today()
const categoryNames = {
  health: '体检', duplicate: '同名', execution: '执行问题', review: '人工复核',
  retest: '复测', keep: '保留', observe: '观察',
}
const priorities = { 1: '优先处理', 2: '待核对', 3: '可选' }
const refresh = () => link('刷新汇总', 'life-refresh', null, 'RefreshCw')

function waitForReports() {
  return app.lifecycle?.error
    ? alert(app.lifecycle.error) + refresh()
    : '<p class="muted" role="status">正在核对本机评测报告…</p>'
}

function period(source) {
  const { from, to } = source
  if (from && to) return from === to ? from : from + ' 至 ' + to
  return to ? '最近记录 ' + to : ''
}

export function activityScope(agent) {
  const source = app.db.coverage[agent]
  if (!source) return '暂无可核实的本机使用统计。'
  const span = period(source)
  const status = source.status === 'partial' ? '记录不完整。' : ''
  return status + (span ? span + '。' : '') + source.note
}

const eventCount = e => e.type === 'read' ? '读取 ' + n(e.count) + ' 轮' : '按名称调用 ' + n(e.count) + ' 次'
const splitTurns = e => Number.isInteger(e.bodyTurns)
  ? `正文 ${n(e.bodyTurns)} · 资料 ${n(e.referenceTurns)} · 同轮 ${n(e.bothTurns)}` : ''

export function recentRecord(x) {
  const events = app.agent ? [evidenceFor(x, app.agent)].filter(Boolean) : usage(x).evidence || []
  if (!events.length) return '<span class="unknown" title="没有可归属的记录，仍可能使用过">暂无记录</span>'
  const last = app.agent ? events[0].last : usage(x).last
  const hint = events.map(e => platform(e.agent) + ' · ' + eventCount(e) + ' · ' + (e.last || '日期未知'))
  const brief = events.length > 1 ? '读取和调用' : eventCount(events[0]).replace('按名称', '')
  return `<div class="used ${age(last) > 30 ? 'old' : ''}" title="${h(hint.join('；'))}">
    <span>${h(last ? dateLabel(last) : '日期未知')}</span><small>${h(brief)}</small></div>`
}

export function activityCell(x, agent) {
  const e = evidenceFor(x, agent)
  if (!e) return '<div class="life-event"><small>暂无记录</small></div>'
  return `<div class="life-event"><span>${eventCount(e)}</span>
    ${splitTurns(e) ? `<small>${splitTurns(e)}</small>` : ''}
    <small>${h(e.last || '日期未知')}</small>
    ${e.references?.length ? link('查看 ' + n(e.references.length) + ' 份资料', 'life-references', x.id) : ''}</div>`
}

function referenceDetail(event) {
  const files = event?.references || []
  if (!files.length) {
    const note = event?.referenceTurns ? '暂缺逐份资料的读取明细。'
      : '没有可归属的资料读取记录，仍可能读过。'
    return `<p class="life-references">${note}</p>`
  }
  return `<details class="life-references"><summary>读取过的参考资料 · ${n(files.length)} 份</summary>
    <p>每份资料按轮去重。同一轮可能读多份，轮数不能相加。</p>
    ${files.map(file => `<div class="life-reference">
      <code>${h(file.path)}</code>
      <small>${n(file.count)} 轮 · ${h(file.last ? '最近 ' + file.last : '日期未知')}</small>
    </div>`).join('')}</details>`
}

export function activityDetail(x) {
  const events = usage(x).evidence || []
  if (!app.db.settings.activity) return '<p class="muted">已关闭本地使用统计。</p>'
  const body = ['codex', 'claude'].map(a => {
    const e = events.find(entry => entry.agent === a)
    const missed = app.db.coverage[a]?.status === 'ok' ? '暂无可归属记录' : '使用情况未知'
    return `<div class="evidence"><div class="row-title">${logo(a, 17)}${h(platform(a))} · ${e ? eventCount(e) : missed}
      ${e ? `<span>${h(e.last || '日期未知')}</span>` : ''}</div>
      ${e && splitTurns(e) ? `<div class="life-turns">${splitTurns(e)}（轮）</div>` : ''}
      ${e && a === 'codex' ? `<p>${h(e.note)}</p>` : ''}
      ${a === 'codex' ? referenceDetail(e) : ''}
      <p>${h(activityScope(a))}</p></div>`
  }).join('')
  return body + '<p class="fine">Gemini CLI 暂无使用统计。缺少记录无法判断是否用过，读取和调用也不能证明任务完成。</p>'
}

function receipts(row) {
  if (!row.tasks) return '暂无已发送任务'
  const total = Number.isInteger(row.tokens) ? '已知 ' + n(row.tokens) + ' Token' : '用量未知'
  return total + ' · 回执 ' + n(row.receipts) + ' / ' + n(row.tasks)
}

function reportScope() {
  const span = period(app.lifecycle)
  return h((span ? '报告日期 ' + span + '。' : '') + app.lifecycle.note)
}

export function tokenSummary() {
  if (!app.lifecycle?.byId) return waitForReports()
  const rows = Object.values(app.lifecycle.byId).filter(v => v.reports.some(r => r.kind !== 'proposal'))
  const total = key => rows.reduce((sum, v) => sum + (v[key] || 0), 0)
  const count = total('receipts')
  const text = rows.length ? receipts({ tokens: count ? total('tokens') : null, receipts: count, tasks: total('tasks') })
    : app.db.demo ? '暂无演示回执' : '暂无可归属的报告'
  return `<div class="life-tokens">
    <div class="row-title"><b>全库评测用量</b><span>${text}</span>${refresh()}</div>
    <small>${reportScope()} 日常用量未知。</small></div>`
}

export function tokenCell(x) {
  const value = valueOf(x)
  let text = '—'
  if (value) {
    if (Number.isInteger(value.tokens)) text = (value.receipts < value.tasks ? '已知 ' : '') + n(value.tokens) + ' Token'
    else text = value.tasks ? '用量未知' : '暂无回执'
  }
  return `<div class="life-amount"><span>${text}</span>
    ${value?.tasks ? `<small>回执 ${n(value.receipts)} / ${n(value.tasks)}</small>` : ''}</div>`
}

function reportDetail(r, summary, tag) {
  const pair = r.kind === 'pair'
  const method = pair ? '原版与副本' : r.kind === 'proposal' ? '修订建议'
    : ({ attached: '直接提供', optional: '按需读取' }[r.mode] || '提供方式未知')
  const stamp = r.started?.slice(0, 16).replace('T', ' ')
  const source = { saved: '首次输入快照已核对', reconstructed: '旧报告 · 按摘要核对' }[r.inputSource]
  const tone = r.verdict === 'keep' ? 'teal' : ['execution', 'unverified', 'incomplete'].includes(r.status) ? 'warn' : ''
  const invalid = r.reviewed - r.better - r.same - r.worse
  const addressed = summary?.includes(r.reason)
  const showCounts = r.reviewed && !(addressed && ['keep', 'inspect', 'mixed'].includes(r.verdict))
  const outcomes = [
    (pair ? '副本更好 ' : '提供后更好 ') + n(r.better),
    '相近 ' + n(r.same),
    (pair ? '原版更好 ' : '提供后更差 ') + n(r.worse),
    invalid > 0 ? '无法判断 ' + n(invalid) : '',
  ].filter(Boolean).join(' · ')
  return `<article class="life-report">
    <div class="row-title">${badge(tag || r.label, tone)}
      <b>${h([r.model || '模型未知', r.effort].filter(Boolean).join(' · '))}</b></div>
    <small>${h([stamp, method, source].filter(Boolean).join(' · '))}</small>
    ${addressed ? '' : `<p>${h(r.reason)}</p>`}
    ${r.kind === 'proposal' ? '' : `<p>人工复核 ${n(r.reviewed)} / ${n(r.questions)} 题${showCounts ? ' · ' + outcomes : ''}</p>`}
    <div class="row-title"><small>${receipts(r)}</small>${link('查看原报告', 'life-report', r.id, 'ArrowUpRight')}</div>
  </article>`
}

function marks(x) {
  const m = meta(x)
  const undo = Object.hasOwn(m, 'previousIntent')
  const intent = (key, label) => btn(label, key === 'undo' ? 'Undo2' : null, 'life-intent', x.id,
    'small' + (m.intent === key ? ' chosen' : ''), attr('intent', key) + (m.intent === key ? ' disabled' : ''))
  return `<div class="life-actions">
    ${intent('regular', '常用')}${intent('reserve', '备用')}${intent('archive', '归档')}
    ${undo ? intent('undo', '撤销标记') : ''}</div>`
}

const defer = x => link(later(x) ? '恢复查看' : '7 天后再看', 'life-later', x.id)
const compare = (x, v) => get(v.otherId)
  ? btn('对比同名', 'GitCompare', 'compare', x.id, 'small', attr('other', v.otherId)) : ''

export function valueDetail(x) {
  const v = valueOf(x)
  if (!v) return section('价值建议', waitForReports())
  const chosen = v.reports.find(r => r.id === v.reportId) || v.reports[0]
  const todo = v.reports.find(r => r.id === v.actionReportId && r !== chosen)
  const others = v.reports.filter(r => r !== chosen && r !== todo)
  return section('价值建议', `<div class="life-value">
    <div class="row-title"><b>${h(v.title)}</b>${later(x) ? badge(meta(x).laterUntil + ' 再看') : ''}</div>
    <p>${h(v.reason)}</p>
    ${chosen ? reportDetail(chosen, v.reason, chosen.label === v.title ? '建议依据' : '') : ''}
    ${v.actionReason && !v.reason.includes(v.actionReason) ? `<p>下一步 · ${h(v.actionReason)}</p>` : ''}
    ${todo ? reportDetail(todo, v.actionReason, '待处理 · ' + todo.label) : ''}
    ${compare(x, v)}
    ${others.length ? `<details><summary>其他报告 · ${n(others.length)} 份</summary>${others.map(r => reportDetail(r)).join('')}</details>` : ''}
    <details><summary>评测统计范围${v.tasks ? ' · ' + receipts(v) : ''}</summary>
      <p>${reportScope()}</p><p>不同模型和版本分别看。附件对照只说明材料差异，评测用量无法推算日常用量。</p></details>
    ${app.db.readOnly ? '' : `<div class="life-actions">${marks(x)}${defer(x)}</div>
      <small>只记在${app.db.demo ? '演示库' : '本机'}，归档保留文件和开关。</small>`}
  </div>`, app.page === 'lifecycle' ? refresh() : link('维护清单', 'page', 'lifecycle', 'ClipboardList'))
}

function nextStep(x, v) {
  if (app.lifeCategory === 'duplicate') return compare(x, v)
  if (v.category === 'health') return btn('查看体检', 'ShieldCheck', 'health-detail', x.id, 'small')
  if (v.category === 'duplicate') return compare(x, v)
  const report = v.actionReportId || v.reportId
  if (['execution', 'review', 'retest'].includes(v.category) && report)
    return btn('查看报告', 'FileText', 'life-report', report, 'small')
  return ''
}

function sharedDependency({ x, v }) {
  if (v.category !== 'health' || v.priority !== 1) return
  const problems = findings(x).filter(p => p.level === 'problem')
  const issue = problems[0]
  if (problems.length === 1 && issue.code === 'dependency-off' && issue.agent && get(issue.related)) return issue
}

function queueRow(row) {
  const { x, v } = row
  const m = meta(x)
  const delayed = later(x)
  const heading = [priorities[v.priority], categoryNames[v.category]].join(' · ')
  const dependency = sharedDependency(row)
  const reason = dependency ? platform(dependency.agent) + ' · ' + get(dependency.related).name + ' 已关闭。使用前可预览启用依赖。' : v.actionReason
  return `<article class="life-row" data-id="${h(x.id)}">
    <div class="life-name"><div class="row-title">
      <button type="button"${action('detail', x.id)}>${h(title(x))}</button>
      ${badge(heading, delayed ? '' : v.priority === 1 ? 'warn' : v.priority === 2 ? 'blue' : '')}
      ${m.intent ? badge(intentNames[m.intent], 'accent') : ''}
      ${delayed ? badge(m.laterUntil + ' 再看') : ''}</div>
      <small title="${h(x.path)}">${h(scopes[x.scope])} · ${h(shortPath(x.path))}</small></div>
    <div class="life-why"><b>${h(v.actionTitle || categoryNames[v.category])}</b>
      ${reason && reason !== v.actionTitle ? `<p>${h(reason)}</p>` : ''}</div>
    <div class="life-options">
      <div class="life-actions">${nextStep(x, v)}${btn('查看依据', null, 'detail', x.id, 'small')}</div>
      ${app.db.readOnly ? '' : `<div class="life-actions">${defer(x)}
        <details ${Object.hasOwn(m, 'previousIntent') ? 'open' : ''}><summary>本机标记</summary>${marks(x)}</details></div>`}
    </div></article>`
}

// A shared dependency is one cause, but every affected entry keeps its own checks and actions.
// Filter by skill before grouping. A direct search always shows the matching entries.
function queueList(rows) {
  const groups = new Map(), ordered = []
  for (const row of rows) {
    const { x, v } = row
    const issue = !app.q && !v.reports.length && !later(x) && !meta(x).intent && sharedDependency(row)
    if (!issue) {
      ordered.push({ members: [row] })
      continue
    }
    const key = [issue.agent, x.scope, issue.related].join(':')
    if (!groups.has(key)) {
      const group = { key, issue, members: [] }
      groups.set(key, group)
      ordered.push(group)
    }
    groups.get(key).members.push(row)
  }
  const page = ordered.slice(0, app.limit)
  const remaining = rows.length - page.reduce((count, g) => count + g.members.length, 0)
  const content = page.map(({ key, issue, members }) => {
    if (members.length === 1) return queueRow(members[0])
    const open = app.lifeExpanded.has(key)
    const label = members.every(({ x }) => isLark(x)) ? '飞书套件' : '共同依赖'
    return `<button type="button" class="life-stack"${action('life-expand', key)} aria-expanded="${open}">
      ${ico(open ? 'ChevronDown' : 'ChevronRight', 16)}
      <span><b>${label} · ${n(members.length)} 份</b> ${badge('优先处理 · 体检', 'warn')}
        <small>${h(platform(issue.agent))} · ${h(get(issue.related).name)} 已关闭</small></span>
      <span>${open ? '收起' : '展开查看'}</span></button>${open ? members.map(queueRow).join('') : ''}`
  }).join('')
  return content + (remaining ? `<div class="load-more">${btn('继续显示 · 还有 ' + n(remaining) + ' 份', 'ChevronDown', 'more')}</div>` : '')
}

export function lifecyclePage() {
  if (!app.lifecycle?.byId) return `<section class="card padded life-queue">${waitForReports()}</section>`
  const rows = allSkills().map(x => ({ x, v: valueOf(x) }))
    .filter(({ x, v }) => v && (app.lifeScope ? app.lifeScope === 'all' || app.lifeScope === x.scope :
      ['user', 'project', 'source'].includes(x.scope) || v.reports.length || meta(x).intent || later(x)))
  const tests = {
    all: () => true,
    urgent: ({ x, v }) => v.priority === 1 && !later(x),
    later: ({ x }) => later(x),
    marked: ({ x }) => !!meta(x).intent,
  }
  const selected = app.lifeCategory
  const matches = ({ x, v }) => {
    if (selected === 'reports') return v.reports.length > 0
    if (selected === 'duplicate') return !!v.otherId
    if (selected === 'pending') return v.priority === 2
    if (selected === 'optional') return v.priority === 3
    if (Object.hasOwn(intentNames, selected)) return meta(x).intent === selected
    return !selected || selected === v.category
  }
  const subset = rows.filter(matches).filter(({ x }) => queryMatches(x, app.q))
  const filters = Object.fromEntries(Object.entries({
    all: '全部', urgent: '优先', later: '稍后再看', marked: '已标记',
  }).map(([k, label]) => [k, label + ' ' + subset.filter(tests[k]).length]))
  const shown = subset.filter(tests[app.lifeFilter])
  shown.sort((a, b) => Number(later(a.x)) - Number(later(b.x)) ||
    a.v.priority - b.v.priority || Number(!!b.v.reports.length) - Number(!!a.v.reports.length) ||
    title(a.x).localeCompare(title(b.x), 'zh'))
  const categories = {
    '': '所有类别', ...categoryNames, reports: '有评测报告',
    pending: '待核对', optional: '可选', ...intentNames,
  }
  const scopeOptions = { '': '日常范围', all: '全库', ...scopes }
  const hint = {
    all: '按优先级排序，稍后再看排在最后。',
    urgent: '暂缓的项目在「稍后再看」里。',
    later: '到期自动恢复原来的优先级。',
    marked: '仅显示已标记使用计划的技能。',
  }
  return `<section class="card life-queue">
    <div class="list-tools">${tabs(filters, app.lifeFilter, 'life-filter')}
      <div class="tools">${select('lifeScope', '维护范围', scopeOptions, app.lifeScope)}
        ${select('lifeCategory', '维护类别', categories, selected)}${search(app.q)}</div></div>
    <div class="results" aria-live="polite">匹配 ${n(shown.length)} 份 · ${hint[app.lifeFilter]}${refresh()}</div>
    ${queueList(shown) ||
      empty('SearchX', '没有匹配的技能', '可以调整类别、筛选或搜索词。', btn('清除筛选', 'RotateCcw', 'reset-filter'))}
    </section>
    <div class="caption">日常范围含个人、项目、开发副本及有报告或本机标记的其他技能。切到「全库」可查看全部扫描到的技能。${reportScope()}</div>`
}

// All facts come from a snapshot. Draft switches stay in memory until confirmed.
export const platforms = ['codex', 'claude', 'gemini']
export const agentNames = {
  codex: 'Codex',
  claude: 'Claude Code',
  gemini: 'Gemini CLI',
  antigravity: 'Antigravity',
  tabbit: 'Tabbit',
  cursor: 'Cursor',
  cherry: 'Cherry Studio',
  grok: 'Grok',
  opencode: 'OpenCode',
  codebuddy: 'CodeBuddy',
  workbuddy: 'WorkBuddy',
  copilot: 'Copilot',
  mewcode: 'MewCode',
  orca: 'Orca',
}
export const scopes = {
  user: '个人',
  project: '项目',
  system: '系统内置',
  plugin: '插件缓存',
  market: '市场缓存',
  source: '开发副本',
}
export const stateNames = {
  on: '启用',
  off: '关闭',
  manual: '仅手动',
  'name-only': '仅名称',
  available: '发现入口',
  broken: '需检查',
  unknown: '待核对',
  shadowed: '被覆盖',
}
export const intentNames = { regular: '常用', reserve: '备用', archive: '已归档' }
export const kinds = { read: '读取', invoked: '调用', mixed: '读取 / 调用', unknown: '未知' }
export const contexts = { user: '个人', project: '项目', extras: '系统与插件', all: '全部' }
export const app = {
  db: null,
  index: new Map(),
  groups: new Map(),
  page: 'library',
  scope: 'user',
  q: '',
  agent: '',
  status: '',
  source: '',
  folderScope: '',
  sort: 'recent',
  order: 1,
  limit: 65,
  expand: false,
  issueFilter: 'all',
  healthScope: 'user',
  healthFilter: 'all',
  healthCategory: '',
  analyticsAgent: 'codex',
  lifecycle: null,
  lifeFilter: 'all',
  lifeCategory: '',
  lifeScope: '',
  lifeExpanded: new Set(),
  pending: new Map(),
  panel: null,
  panelTab: 'info',
  dialog: null,
  projectDraft: null,
  sceneDraft: null,
  editorQuery: '',
  sceneLabel: '',
}
export const get = (id) => app.index.get(id)
export const meta = (x) => app.db.annotations[x.id] || {}
export const usage = (x) => app.db.usage[x.id] || {}
export const states = (x) => app.db.states[x.id] || {}
export const findings = (x, agent = '') => (app.db.health[x.id] || [])
  .filter(i => !agent || !i.agent || i.agent === agent)
export const platform = (k) => agentNames[k] || k
export const isOn = (mode) => ['on', 'manual', 'name-only'].includes(mode)
export const today = () => localDay(new Date())
export function localDay(d) {
  const fmt = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${fmt(d.getMonth() + 1)}-${fmt(d.getDate())}`
}
export function age(iso) {
  if (!iso) return NaN
  return Math.round((Date.parse(today()) - Date.parse(iso.slice(0, 10))) / 86400000)
}
export function shortPath(path) {
  if (!path) return ''
  return path.startsWith(app.db.home + '/') ? '~' + path.slice(app.db.home.length) : path
}
export function dateLabel(day) {
  if (!day) return '暂无记录'
  const d = age(day)
  if (d === 0) return '今天'
  if (d === 1) return '昨天'
  if (d > 1 && d <= 7) return d + ' 天前'
  return day.slice(0, 4) === today().slice(0, 4)
    ? Number(day.slice(5, 7)) + ' 月 ' + Number(day.slice(8, 10)) + ' 日'
    : day.slice(0, 10)
}
export const isPersonal = (x) => x.kind === 'skill' && x.scope === 'user'
export const isLark = (x) => /^(lark|feishu)[-_:]/i.test(x.name)
export const allSkills = () => app.db.items.filter((x) => x.kind === 'skill')
export const personal = () => app.db.items.filter(isPersonal)
export const groupFor = (x) => (x.kind === 'rule' ? [x] : app.groups.get(x.name) || [x])
export const forAgent = (a, items = personal()) => items.filter((x) => states(x)[a])
export const writable = (a) => forAgent(a).filter((x) => states(x)[a].writable)
export function larkDocs(a) {
  const files = writable(a).filter(isLark)
  const wanted = new Set(['lark-doc'])
  for (const name of wanted) {
    const x = files.find((item) => item.name === name)
    for (const required of x?.requiredSkills || [])
      if (files.some((item) => item.name === required)) wanted.add(required)
  }
  return files.filter((x) => wanted.has(x.name))
}
export const costs = (x, a, s) => {
  const k = a === 'claude' && s === 'name-only' ? 'claudeNameOnly' : a
  return ['on', 'name-only'].includes(s) ? app.db.costs[x.id]?.[k] || 0 : 0
}
export function install(snapshot) {
  app.db = snapshot
  app.index = new Map(snapshot.items.map((x) => [x.id, x]))
  app.groups = groupSkills(allSkills())
  app.pending.clear()
  app.sceneLabel = ''
  app.projectDraft = null
}
export function groupSkills(items) {
  const groups = new Map()
  for (const x of items) {
    if (!groups.has(x.name)) groups.set(x.name, [])
    groups.get(x.name).push(x)
  }
  return groups
}
export function scopeItems(scope = app.scope) {
  if (scope === 'user') return personal()
  if (scope === 'all') return allSkills()
  return allSkills().filter((x) =>
    scope === 'project'
      ? ['project', 'source'].includes(x.scope)
      : ['plugin', 'system', 'market'].includes(x.scope),
  )
}
// The ID and the actual file title stay visible. Short labels are presentation only.
const shortNames = {
  'model-eval': '模型评测',
  'skill-creator': '创建技能',
  'find-skills': '查找技能',
  'lark-doc': '飞书文档',
  'lark-drive': '飞书云盘',
  'lark-sheets': '飞书表格',
  'lark-shared': '飞书共享规则',
}
export function title(x) {
  if (x.kind === 'rule') return x.name
  const first = x.description?.match(/^([\u4e00-\u9fffA-Za-z0-9 ·（）]{2,15})[：:。]/)
  return (
    meta(x).alias ||
    x.displayName ||
    (isPersonal(x) && shortNames[x.name]) ||
    (first && /[\u4e00-\u9fff]/.test(first[1]) && !/^(用于|当|使用|帮助|如果)/.test(first[1])
      ? first[1]
      : x.name)
  )
}
export function description(x) {
  const s = (x.description || '').trim(),
    label = title(x)
  const summary = meta(x).purpose
  if (summary) return summary
  return (
    (s.startsWith(label) && /[。：:]/.test(s[label.length]) && s.length > label.length + 5
      ? s.slice(label.length + 1).trim()
      : s) || '暂无用途说明'
  )
}
export function queryMatches(x, query) {
  if (!query.trim()) return true
  const m = meta(x)
  const haystack = [
    x.name,
    x.displayName,
    title(x),
    x.description,
    description(x),
    x.path,
    x.source,
    x.project,
    x.author,
    x.version,
    x.compatibility,
    m.origin,
    m.note,
    m.tags,
    intentNames[m.intent],
    isLark(x) ? '飞书 lark' : '',
    ...x.entries.flatMap((e) => [e.path, ...e.agents.map((a) => platform(a))]),
  ]
    .join(' ')
    .normalize('NFKC')
    .toLowerCase()
  return query
    .trim()
    .normalize('NFKC')
    .toLowerCase()
    .split(/\s+/)
    .every((q) => haystack.includes(q))
}
export const pendingKey = (x, a) => x.id + '@' + a
export const current = (x, a) => app.pending.get(pendingKey(x, a))?.state || states(x)[a]?.state
export function stage(x, a, mode) {
  const s = states(x)[a]
  if (!s?.writable || !s.options.includes(mode)) return
  if (mode === s.state) app.pending.delete(pendingKey(x, a))
  else app.pending.set(pendingKey(x, a), { id: x.id, agent: a, state: mode })
  app.sceneLabel = ''
}
export const enabledMode = (x, a) => states(x)[a].options.find((s) => isOn(s))
export function toggle(x, a) {
  const s = states(x)[a]
  if (!s?.writable) return
  stage(x, a, isOn(current(x, a)) ? 'off' : isOn(s.state) ? s.state : enabledMode(x, a))
}
export function totals(a) {
  const found = forAgent(a).filter((x) => ['on', 'off', 'manual', 'name-only'].includes(states(x)[a].state))
  const on = found.filter((x) => isOn(current(x, a)))
  const estimate = (x) => costs(x, a, current(x, a))
  return {
    total: found.length,
    on: on.length,
    manual: on.filter((x) => current(x, a) === 'manual').length,
    tokens: on.reduce((n, x) => n + estimate(x), 0),
    changed: found.some((x) => current(x, a) !== states(x)[a].state),
  }
}
export function delta(changes) {
  return Array.from(changes).reduce((n, c) => {
    const x = get(c.id)
    return n + costs(x, c.agent, c.after || c.state) - costs(x, c.agent, c.before || states(x)[c.agent].state)
  }, 0)
}
export const evidenceFor = (x, agent) => usage(x).evidence?.find(e => e.agent === agent)
const recentDate = (x) => app.agent ? evidenceFor(x, app.agent)?.last : usage(x).last
export const sortRecent = (group) =>
  group
    .map((x) => recentDate(x) || '')
    .sort()
    .at(-1) || ''
export function recentFile(group) {
  const last = sortRecent(group)
  return group.find(x => last && recentDate(x) === last)
    || group.find(x => app.agent ? evidenceFor(x, app.agent) : usage(x).count)
    || group[0]
}
export function representative(group) {
  return group.find((x) => meta(x).favorite) || group.find((x) => meta(x).alias) || group[0]
}
export function matchesStatus(x, agent, status) {
  const modes = (agent ? [agent] : Object.keys(states(x))).map((a) => current(x, a))
  if (agent && !states(x)[agent]) return false
  switch (status) {
    case 'on':
      return modes.some(isOn)
    case 'off':
      return modes.includes('off')
    case 'idle':
      return age(agent ? evidenceFor(x, agent)?.last : usage(x).last) > 30
    case 'unknown':
      return agent ? !evidenceFor(x, agent) : !usage(x).count
    case 'risk':
      return findings(x, agent).length > 0
    case 'favorite':
      return meta(x).favorite
    case 'manual':
      return modes.includes('manual')
    case 'variants':
      return groupFor(x).length > 1
    default:
      return !status || meta(x).intent === status
  }
}
export function filteredGroups(items) {
  const q = app.q.trim()
  const visible = items.filter(
    (x) =>
      (!app.source || app.source === x.scope) &&
      (!app.folderScope || x.entries.some((e) => e.path.startsWith(app.folderScope + '/'))),
  )
  const groups = Array.from(groupSkills(visible).values()).filter((g) =>
    g.some((x) => queryMatches(x, q) && matchesStatus(x, app.agent, app.status)),
  )
  const ranking = (g) => {
    if (app.sort === 'name') return g[0].name
    if (app.sort === 'updated')
      return g
        .map((x) => x.packageModified || x.modified)
        .sort()
        .at(-1)
    if (app.sort === 'entries') return g.reduce((n, x) => n + x.entries.length, 0)
    return sortRecent(g)
  }
  return groups.sort((a, b) => {
    const l = ranking(a),
      r = ranking(b)
    if (!l && r) return 1
    if (!r && l) return -1
    const d = app.sort === 'name' ? l.localeCompare(r, 'zh-CN') : l > r ? -1 : l < r ? 1 : 0
    return d * app.order || a[0].name.localeCompare(b[0].name)
  })
}
export const issueKinds = {
  different: '版本差异',
  copy: '相同副本',
  platform: '平台开关',
  similar: '相似用途',
}
export function packageState(group) {
  if (new Set(group.map((x) => x.hash)).size > 1) return 'different'
  if (group.some((x) => !x.packageHash)) return 'partial'
  if (new Set(group.map((x) => x.packageHash)).size > 1) return 'resources'
  return 'same'
}
export function issues() {
  let rows = []
  const add = (kind, group, reason, score = '') => {
    const key = [kind, ...group.map((x) => x.id + '-' + (x.packageHash || x.hash).slice(0, 8)).sort()].join(
      '|',
    )
    const seal =
      kind === 'platform'
        ? group.flatMap((x) => Object.entries(states(x)).map(([k, v]) => k + v.state)).join('')
        : ''
    rows.push({ kind, group, reason, score, key: (key + '|' + seal).slice(0, 320) })
  }
  for (const g of groupSkills(
    allSkills().filter((x) => ['user', 'source', 'project'].includes(x.scope)),
  ).values()) {
    if (g.length > 1) {
      const state = packageState(g)
      add(
        state === 'same' ? 'copy' : 'different',
        g,
        {
          same: '入口文件和已检查的配套资源相同，保留多份可能是为了各平台独立使用。',
          partial: '入口文件相同，配套资源尚未完整核对。',
          different: '同一名称下的 SKILL.md 内容有差异，可以对照原文。',
          resources: 'SKILL.md 一致，配套脚本或其他资源存在差异。',
        }[state],
      )
    }
    const modes = g
      .flatMap((x) => Object.entries(states(x)))
      .filter(([, s]) => s.state === 'off' || isOn(s.state))
    if (modes.some(([, s]) => isOn(s.state)) && modes.some(([, s]) => s.state === 'off')) {
      add(
        'platform',
        g,
        [...new Set(modes.map(([a, s]) => platform(a) + ' ' + stateNames[s.state]))].join(' · '),
      )
    }
  }
  for (const { a, b, reason, score } of app.db.similar)
    add('similar', [get(a), get(b)], reason, Math.round(100 * score) + '%')
  return rows.filter((r) => !app.db.dismissed.includes(r.key))
}
export function sceneChanges(scene) {
  let changes = [],
    missing = []
  for (const [a, ids] of Object.entries(scene.targets)) {
    const available = writable(a)
    const temporary = app.db.temporary?.[a]?.members || []
    const chosen = new Set([...ids, ...temporary.map((m) => m.id)])
    for (const id of ids)
      if (!available.some((x) => x.id === id)) missing.push(platform(a) + ' · ' + (scene.labels[id] || id))
    for (const x of available) {
      const s = states(x)[a]
      const state = chosen.has(x.id) ? (isOn(s.state) ? s.state : enabledMode(x, a)) : 'off'
      if (state !== s.state) changes.push({ id: x.id, agent: a, state })
    }
  }
  return { changes, missing }
}
export function recipes(agent = 'codex') {
  const list = [
    ['产品与评测', 'ClipboardList', agent, (x) => ['product-prd', 'model-eval'].includes(x.name)],
    ['内容创作', 'Feather', agent, (x) => /headline|xhs|wechat|writing|writer|copywriting/i.test(x.name)],
    ['飞书办公', 'Layers3', agent, (x) => isLark(x)],
  ]
  return list
    .map(([name, icon, a, matches], i) => {
      const ids = writable(a)
        .filter(matches)
        .map((x) => x.id)
      return { name, icon, id: 'starter' + i, targets: { [a]: ids }, preset: true }
    })
    .filter((x) => x.targets[agent].length > 0)
}

import {
  app,
  platforms,
  platform,
  contexts,
  meta,
  title,
  description,
  isLark,
  scopes,
  intentNames,
  stateNames,
  states,
  shortPath,
  personal,
  allSkills,
  scopeItems,
  groupSkills,
  filteredGroups,
  representative,
  recentFile,
  evidenceFor,
  issues,
  issueKinds,
  totals,
  current,
  delta,
  costs,
  isOn,
  recipes,
  sceneChanges,
  get,
  queryMatches,
  groupFor,
  age,
  dateLabel,
  packageState,
  localDay,
  matchesStatus,
  findings,
} from './library.js'
import { healthPage, healthRows, scanned } from './health.js'
import { evaluationPage } from './evaluation.js'
import { activityCell, activityScope, lifecyclePage, recentRecord, tokenCell, tokenSummary } from './lifecycle.js'
import {
  h,
  n,
  ico,
  btn,
  ib,
  link,
  action,
  attr,
  badge,
  search,
  tabs,
  select,
  disabled,
  empty,
  alert,
  brand,
  logo,
  tile,
  nameBlock,
  matrixCell,
  pathLine,
  section,
} from './ui.js'

export const pages = {
  library: ['技能库', 'Layers3'],
  favorites: ['我的收藏', 'Star'],
  rules: ['规则文件', 'FileText'],
  scenes: ['工作场景', 'LayoutGrid'],
  health: ['Skill 体检', 'ShieldCheck'],
  evaluation: ['Codex 评测', 'FlaskConical'],
  audit: ['版本与去重', 'ScanSearch'],
  usage: ['使用分析', 'ChartNoAxesColumn'],
  lifecycle: ['维护清单', 'ClipboardList'],
  history: ['变更记录', 'History'],
  settings: ['设置', 'Settings'],
}
const themeLabel = { system: '跟随系统', light: '浅色', dark: '深色' }
export function sidebar() {
  const count = issues().length
  const attention = healthRows('user','',true).filter(r=>r.issues.length).length
  const nav = (key, num) => {
    const [label, icon] = pages[key]
    const active = app.page === key || (key === 'usage' && app.page === 'lifecycle')
    return `<button type="button" class="nav-item ${active ? 'active' : ''}" ${active ? 'aria-current="page"' : ''}${action('page', key)}>${ico(icon, 18)}<span>${label}</span>${num ? `<small>${num}</small>` : ''}</button>`
  }
  return `<div class="brand">${brand()}${ib('X', '关闭导航', 'menu', null, '', 'mobile')}</div>
    <nav aria-label="技能管理">
      <div class="nav-label">工作空间</div>
      ${nav('library')}${nav('favorites', allSkills().filter((x) => meta(x).favorite).length)}${nav('rules')}
      <div class="nav-label">管理</div>
      ${nav('scenes')}${nav('health',attention)}${nav('evaluation')}${nav('audit', count)}${nav('usage')}
    </nav>
    <div class="nav-end">
      ${app.db.demo ? (document.documentElement.dataset.live === '1' ? `<a class="demo-box" href="/">${ico('ArrowLeft', 16)} 返回本机技能库</a>` : badge('独立演示环境', 'warn')) : `<a class="demo-box" href="/demo" target="_blank" rel="noopener">${ico('CirclePlay', 17)} 试用演示库 ${ico('ArrowUpRight', 14)}</a>`}
      ${nav('history')}${nav('settings')}
      <div class="status-foot">
        <div class="local"><span class="status-dot"></span>${app.db.demo ? '演示环境' : app.db.readOnly ? '只读模式' : '本机运行'}</div>
        <button type="button" class="theme-cycle" title="切换主题，当前${themeLabel[app.theme]}" aria-label="切换主题"${action('theme')}>${ico(app.theme === 'system' ? 'Monitor' : app.theme === 'light' ? 'Sun' : 'Moon', 16)}</button>
      </div>
    </div>`
}
function header(sub, actions = '') {
  const [name] = pages[app.page]
  const db = app.db
  return `<div class="top-mobile"><button class="brand" type="button"${action('menu')}>${ico('Menu', 20)}${brand()}</button>${ib('Sun', '切换主题', 'theme')}</div>
    ${db.demo ? `<div class="demo-banner">${ico('FlaskConical', 17)}<span>演示库 · 只改动临时样本，重启服务后重置</span>${document.documentElement.dataset.live === '1' ? '<a href="/">回到本机</a>' : ''}</div>` : ''}
    ${db.readOnly ? alert('只读模式，已停用保存和切换。') : ''}
    <div class="page-head"><div class="page-intro"><h1>${name}</h1><p>${sub}</p></div>
      <div class="head-actions">${actions}</div>
    </div>`
}
const refreshBtn = () =>
  btn(
    '重新扫描',
    'RefreshCw',
    'refresh',
    null,
    'refresh',
    `title="上次扫描于 ${h(app.db.scannedAt.slice(0, 19).replace('T', ' '))}"`,
  )
function platformCards() {
  return `<div class="platforms">${platforms
    .map((a) => {
      const t = totals(a),
        checked = app.agent === a
      return `<button type="button" class="agent-card ${a} ${checked ? 'chosen' : ''}" aria-pressed="${checked}" aria-label="筛选 ${platform(a)} 个人技能" title="${h(platform(a))} 个人配置。${t.manual ? '含 ' + t.manual + ' 项仅手动。' : ''}点击筛选，重复点击取消"${action('agent', a)}>
      <div class="agent-top">${logo(a, 25)}<b>${platform(a)}</b>${t.changed ? badge('预览', 'accent') : ''}${ico(checked ? 'Check' : 'ArrowUpRight', 16)}</div>
      <div class="agent-metrics"><div class="number"><strong>${t.on}</strong><span>/ ${t.total}</span><small>已启用</small></div>
      <span class="tokens">≈ ${n(t.tokens)} <span>tokens</span></span></div>
      <div class="meter"><div style="width:${(100 * t.on) / (t.total || 1)}%"></div></div>
    </button>`
    })
    .join('')}</div>`
}
const statusMap = {
  '': '所有状态',
  on: '已启用',
  off: '已关闭',
  manual: '仅手动',
  idle: '上次记录超 30 天',
  unknown: '暂无记录',
  variants: '同名多份',
  risk: '需检查',
  favorite: '已收藏',
  regular: '标为常用',
  reserve: '标为备用',
  archive: '已归档',
}
const sortNames = { recent: '最近记录', name: '技能名称', updated: '最新维护', entries: '入口数量' }
function filters() {
  const found = [...new Set(allSkills().flatMap((x) => Object.keys(states(x))))].sort()
  const agents = Object.fromEntries([['', '所有平台'], ...found.map((a) => [a, platform(a)])])
  const sources = [...new Set(scopeItems().map((x) => x.scope))]
  const directories = app.db.settings.projects
  const total = [
    app.status,
    app.agent,
    app.source,
    app.folderScope,
    app.sort !== 'recent' || app.order === -1,
  ].filter(Boolean).length
  return `<div class="tools">${search(app.q)}
      <button type="button" aria-expanded="${!!app.filters}" class="btn filter-btn ${total || app.filters ? 'chosen' : ''}"${action('filters')}>${ico('SlidersHorizontal', 15)}筛选${total ? `<i>${total}</i>` : ''}</button></div>
    ${
      app.filters
        ? `<div class="filter-panel">
      <div><label for="agentFilter">平台</label>${select('agentFilter', '平台', agents, app.agent)}</div>
      <div><label for="stateFilter">状态</label>${select('stateFilter', '状态', statusMap, app.status)}</div>
      ${app.page === 'library' && sources.length > 1 ? `<div><label for="sourceFilter">来源</label>${select('sourceFilter', '来源', { '': '所有来源', ...Object.fromEntries(sources.map((k) => [k, scopes[k]])) }, app.source)}</div>` : ''}
      ${app.page === 'library' && ['project', 'all'].includes(app.scope) && directories.length ? `<div class="folder-filter"><label for="folderFilter">目录</label>${select('folderFilter', '项目目录', { '': '所有目录', ...Object.fromEntries(directories.map((d) => [d, shortPath(d)])) }, app.folderScope)}</div>` : ''}
      <div><label for="sortFilter">排序</label><div class="inline">${select('sortFilter', '排序', sortNames, app.sort)}
       ${ib(app.order === 1 ? 'ArrowDown' : 'ArrowUp', '反向排序', 'reverse')}</div></div>
      ${link('重置', 'reset-filter')}
    </div>`
        : ''
    }`
}
function row(group) {
  const match = group.filter((i) => queryMatches(i, app.q) && matchesStatus(i, app.agent, app.status))
  const x = representative(match.length ? match : group)
  const latest = recentFile(group)
  const managed = ['user'].includes(x.scope)
  const warn = group.some((i) => findings(i,app.agent).length)
  const sub = meta(x).intent ? intentNames[meta(x).intent] : ''
  const suffix = [
    group.length > 1 ? badge(group.length + ' 份') : null,
    sub ? badge(sub, 'accent') : null,
    !managed ? badge(scopes[x.scope]) : null,
  ]
    .filter(Boolean)
    .join('')
  const other = [
    ...new Set(group.flatMap((i) => Object.keys(states(i)).filter((a) => !platforms.includes(a)))),
  ].map(platform)
  const noMain = group.every((i) => !Object.keys(states(i)).some((a) => platforms.includes(a)))
  const purpose = description(x)
  const detail = x
  return `<div class="skill-row grid-row" data-open="${detail.id}">
    <button type="button" class="cell-name" aria-label="查看 ${h(title(x))}"${action('detail', detail.id)}>${nameBlock(x, '', { warn, tag: suffix })}</button>
    <div class="cell-purpose"><p title="${h(purpose)}">${h(purpose)}</p>${noMain && other.length ? `<small>${h(other.join(' · '))}</small>` : ''}</div>
    ${platforms.map((a) => `<div class="cell-switch"><span>${platform(a)}</span>${matrixCell(group, a)}</div>`).join('')}
    <div class="cell-usage">${recentRecord(latest)}</div>
    <div class="end-cell">${ib(meta(x).favorite ? 'Star' : 'Star', meta(x).favorite ? '取消收藏' : '收藏', 'star', x.id, disabled(), meta(x).favorite ? 'starred' : 'star-action')}${ico('ChevronRight', 15, 'chev')}</div>
  </div>`
}
function flight(grouped) {
  const files = grouped.flat(),
    recent = recentFile(files)
  return `<div class="skill-row grid-row lark-row" data-do="expand">
    <button type="button" class="cell-name" aria-expanded="${app.expand}"${action('expand')}><div class="name-block"><span class="tile blue">${ico('Send', 18)}</span><div class="min"><div class="name-line"><b>飞书套件</b>${badge(grouped.length + ' 项', 'blue')}</div><small>lark-*</small></div></div></button>
    <div class="cell-purpose"><p>文档、表格、日历等飞书能力</p>${app.scope === 'user' && !app.db.readOnly && files.some((x) => platforms.some((a) => states(x)[a]?.writable)) ? link('批量管理', 'lark-manage', '', 'SlidersHorizontal') : ''}</div>
    ${platforms
      .map((a) => {
        const members = files.filter(
          (x) => states(x)[a] && ['on', 'off', 'manual', 'name-only'].includes(current(x, a)),
        )
        const count = members.filter((x) => isOn(current(x, a))).length
        const clickable =
          app.scope === 'user' && !app.db.readOnly && members.some((x) => states(x)[a].writable)
        const fraction = clickable
          ? `<button type="button" class="fraction"${action('lark-manage', a)} title="管理 ${platform(a)} 的飞书技能">${count} / ${members.length}</button>`
          : `<b class="fraction">${count} / ${members.length}</b>`
        return `<div class="cell-switch"><span>${platform(a)}</span>${members.length ? fraction : '<span class="dash">—</span>'}</div>`
      })
      .join('')}
    <div class="cell-usage">${recentRecord(recent)}</div>
    <div class="end-cell">${ico(app.expand ? 'ChevronUp' : 'ChevronDown', 16)}</div>
  </div>`
}
function table(groups) {
  const lark = groups.filter((g) => isLark(g[0]))
  const fold = !app.q && lark.length > 1
  let shown = 0,
    folded = false
  const sort = (key, text) =>
    `<button type="button" class="table-sort"${action('sort', key)}>${text}${ico(app.sort === key ? (app.order === 1 ? 'ArrowDown' : 'ArrowUp') : 'ChevronsUpDown', 13)}</button>`
  const list = []
  for (const g of groups) {
    if (fold && isLark(g[0])) {
      if (!folded) {
        list.push(flight(lark))
        if (app.expand) for (const member of lark) if (shown++ < app.limit) list.push(row(member))
      }
      folded = true
      continue
    }
    if (shown++ < app.limit) list.push(row(g))
  }
  return `<div class="skill-table">
    <div class="grid-row table-head">
      ${sort('name', '技能名称')}<span>用途</span>${platforms.map((a) => `<span class="center">${platform(a)}</span>`).join('')}
      ${sort('recent', '最近记录')}<span></span>
    </div>
    ${list.join('')}
    ${shown > app.limit ? `<div class="load-more">${btn('继续显示 · 还有 ' + (shown - app.limit) + ' 项', 'ChevronDown', 'more')}</div>` : ''}
    <div class="table-footer"><span>共 ${n(groups.length)} 项技能</span><div><span class="dash">—</span> 未发现入口 <span class="legend-circle">${ico('CircleCheck', 14)}</span> 仅发现文件 ${link('状态说明', 'explain', '', 'CircleHelp')}</div></div>
  </div>`
}
export function library() {
  const fav = app.page === 'favorites'
  const items = fav ? allSkills().filter((x) => meta(x).favorite) : scopeItems()
  const count = groupSkills(items).size
  const groups = filteredGroups(items)
  const elsewhere =
    !fav && app.q.trim() && app.scope !== 'all'
      ? groupSkills(allSkills().filter((x) => !items.includes(x) && queryMatches(x, app.q))).size
      : 0
  const intro = `<span><b>${n(count)}</b> 项技能</span><i></i><span>${n(items.length)} 份文件</span><i></i><span>${n(items.reduce((p, x) => p + x.entries.length, 0))} 个入口</span>`
  const actions = refreshBtn() + btn('切换场景', 'Layers3', 'page', 'scenes', 'primary')
  let blank = empty(
    'SearchX',
    '没有匹配的技能',
    '试试更短的关键词，或清除筛选条件。',
    btn('清除筛选', 'RotateCcw', 'reset-filter'),
  )
  if (!items.length)
    blank = fav
      ? empty(
          'Star',
          '还没有收藏',
          '点击技能旁的星标，把常用技能放在这里。',
          btn('浏览技能库', 'Layers3', 'page', 'library'),
        )
      : empty(
          'FolderSearch',
          '这个范围里暂时没有技能',
          '在设置中添加项目目录，或检查当前的扫描范围。',
          btn('扫描设置', 'Settings', 'page', 'settings'),
        )
  return (
    header(intro, actions) +
    (fav ? '' : platformCards()) +
    `${app.db.warnings.length ? `<div class="scan-warning">${ico('CircleAlert')}扫描有 ${n(app.db.warnings.length)} 条提示 ${link('查看详情', 'page', 'settings')}</div>` : ''}
    <section class="card listings">
      <div class="list-tools">${fav ? '<h3>已收藏的技能</h3>' : tabs(contexts, app.scope, 'scope')}${filters()}</div>
      ${app.q || app.agent || app.status || app.source || app.folderScope ? `<div class="results"><span>找到 ${groups.length} 项</span>${app.agent ? badge(platform(app.agent), 'accent') : ''}${app.status ? badge(statusMap[app.status]) : ''}${app.source ? badge(scopes[app.source]) : ''}${app.folderScope ? badge(shortPath(app.folderScope)) : ''}${link('清除', 'reset-filter')}${elsewhere ? link('其他范围也有 ' + elsewhere + ' 项，查看全部', 'scope', 'all', 'Search') : ''}</div>` : ''}
      ${groups.length ? table(groups) : blank}
    </section>
    ${fav ? '' : `<div class="caption">上方卡片按个人配置统计，目录 Token 为估算值。${link('查看计算方式', 'page', 'usage')}</div>`}`
  )
}

function rulesPage() {
  const rules = app.db.items.filter((x) => x.kind === 'rule' && queryMatches(x, app.q))
  return (
    header('按作用目录查看 Agent 的长期指令。规则没有技能开关。', refreshBtn()) +
    `<section class="card"><div class="list-tools"><h3>规则文件 <small>${n(rules.length)}</small></h3>${search(app.q, 'query', '搜索文件名、平台或路径')}</div>
    ${
      rules.length
        ? rules
            .map(
              (x) => `<button type="button" class="line-item rule-item"${action('detail', x.id)}>
      ${tile(x)}<div class="grow"><div class="row-title">${h(x.name)} ${badge(scopes[x.scope])} ${Object.keys(
        states(x),
      )
        .map((a) => badge(platform(a), 'blue'))
        .join('')}</div><code>${h(shortPath(x.path))}</code></div>
      <span class="date-text">${h(dateLabel(x.modified))}</span>${ico('ChevronRight')}</button>`,
            )
            .join('')
        : empty(
            'FileText',
            '没有匹配的规则',
            '扫描支持 AGENTS.md、CLAUDE.md 和 GEMINI.md 等本地规则。',
            btn('管理目录', 'FolderPlus', 'page', 'settings'),
          )
    }
    </section>`
  )
}
function auditPage() {
  const rows = issues()
  const filters = {
    all: '全部 ' + rows.length,
    ...Object.fromEntries(
      Object.entries(issueKinds).map(([k, v]) => [k, v + ' ' + rows.filter((r) => r.kind === k).length]),
    ),
  }
  const shown = rows.filter((r) => app.issueFilter === 'all' || r.kind === app.issueFilter)
  const icons = {
    different: 'FileDiff',
    copy: 'Copy',
    platform: 'SlidersHorizontal',
    similar: 'GitCompareArrows',
  }
  const tones = { different: 'violet', copy: 'sky', platform: 'teal', similar: 'indigo' }
  return (
    header('对照同名版本、配套脚本和平台设置。共享链接已合并，不会自动删除文件。', refreshBtn()) +
    `<div class="card audit"><div class="tabpad">${tabs(filters, app.issueFilter, 'issue-filter')}</div>
    ${
      shown.length
        ? shown
            .map((r) => {
              const [a, b] = r.group
              const other =
                r.group.find((x) => x.hash !== a.hash) ||
                r.group.find((x) => x.packageHash !== a.packageHash) ||
                b
              const namelist = [...new Set(r.group.map((x) => x.name))]
              return `<div class="line-item issue">
        <span class="tile ${tones[r.kind]}">${ico(icons[r.kind], 18)}</span>
        <div class="grow"><div class="row-title"><b>${h(namelist.join('  ↔  '))}</b>${badge(issueKinds[r.kind] + (r.score ? ' ' + r.score : ''), tones[r.kind])}${r.group.length > 1 && r.kind !== 'similar' ? badge(r.group.length + ' 份') : ''}</div>
        <p>${h(r.reason)}</p>
        ${r.kind === 'platform' ? '' : `<small>${h(shortPath(a.path))}</small>`}</div>
        <div class="item-actions">${other && r.kind !== 'platform' ? btn('对比', 'GitCompare', 'compare', a.id, 'small', attr('other', other.id)) : ''}
          ${btn('查看', null, 'detail', a.id, 'small')}${ib('X', '忽略本条检查结果', 'dismiss', r.key, disabled())}</div>
      </div>`
            })
            .join('')
        : empty('CircleCheck', '这一组检查已完成', '没有发现待核对的条目。')
    }
    </div>
    <div class="caption">检查覆盖个人、项目与开发副本。词组相似度仅供筛选，同一套件的不同入口可能很像。
     ${app.db.dismissed.length ? link('恢复已忽略的 ' + app.db.dismissed.length + ' 项', 'reset-dismissed') : ''}</div>`
  )
}
function sceneCard(scene) {
  const { changes, missing } = sceneChanges(scene)
  const agents = Object.entries(scene.targets),
    ids = [...new Set(Object.values(scene.targets).flat())]
  const names = ids.slice(0, 5).map((id) => (get(id) ? title(get(id)) : scene.labels?.[id] || '已移走'))
  return `<div class="card scene">
    <div class="scene-title"><span class="tile ${scene.preset ? 'blue' : 'teal'}">${ico(scene.icon || 'Layers3', 20)}</span>
    <h3>${h(scene.name)}</h3>${scene.preset ? '' : ib('Pencil', '编辑场景', 'edit-scene', scene.id, disabled()) + ib('Trash2', '删除场景', 'delete-scene', scene.id, disabled())}</div>
    <div class="scene-agents">${agents.map(([a, ids]) => `<span class="inline">${logo(a, 16)}${h(platform(a))} · ${ids.length} 项</span>`).join('')}</div>
    <p>${h(names.join('、'))}${ids.length > names.length ? ' 等 ' + ids.length + ' 项' : ''}</p>
    ${missing.length ? alert('有 ' + missing.length + ' 个入口不可管理，请编辑后使用。') : ''}
    <div class="scene-bottom">${scene.preset ? link('按此新建', 'edit-scene', scene.id, 'Plus') : `<small>${h(scene.updated?.slice(0, 10))} 更新</small>`}
    ${btn(changes.length ? '预览 ' + changes.length + ' 项变更' : '已匹配', changes.length ? 'Play' : 'Check', 'load-scene', scene.id, 'small', !changes.length || missing.length || app.db.readOnly ? 'disabled' : '')}</div>
  </div>`
}
function scenesPage() {
  const saved = app.db.scenes,
    starters = recipes()
  return (
    header(
      '选择今天需要的技能。每个平台各自保存一份清单。',
      btn('新建场景', 'Plus', 'edit-scene', null, 'primary', disabled()),
    ) +
    `${alert('应用场景时，所选平台中未勾选的可管理个人技能会关闭。其他平台、项目、系统和插件保持原样。', 'neutral', 'Info')}
    ${section('我的场景', saved.length ? `<div class="scene-grid">${saved.map(sceneCard).join('')}</div>` : `<button type="button" class="new-scene"${action('edit-scene')} ${disabled()}><span class="tile teal">${ico('Plus', 21)}</span><div><b>创建第一个场景</b><p>从当前配置开始，或只挑选需要的技能。</p></div>${ico('ChevronRight')}</button>`)}
    ${starters.length ? section('从已有技能开始', `<div class="scene-grid">${starters.map(sceneCard).join('')}</div>`, badge('推荐组合')) : ''}
    <div class="caption">如果临时需要飞书，可在技能库搜索 lark-doc，单独打开。再次应用原场景就能恢复所选范围。</div>`
  )
}
function usagePage() {
  const a = app.analyticsAgent,
    t = totals(a)
  const list = personal()
    .filter((x) => isOn(current(x, a)))
    .sort((x, y) => costs(y, a, current(y, a)) - costs(x, a, current(x, a)))
  const seen = list.map(x => evidenceFor(x, a)).filter(Boolean),
    older = seen.filter(e => age(e.last) > 30)
  const max = Math.max(1, ...list.map((x) => costs(x, a, current(x, a))))
  const status = app.db.coverage[a]?.status
  const known = count => status === 'ok' ? n(count) : count ? '已知 ' + n(count) : '—'
  const codex = a === 'codex'
  const scope = activityScope(a).replace(/。$/, '') + '。'
    + (codex && seen.length ? '同轮读正文和资料只算 1 轮。' : '') + '没有记录的技能仍可能被使用。'
  return (
    header('按平台查看个人技能的目录估算和本机记录。', refreshBtn() +
      btn('维护清单', 'ClipboardList', 'page', 'lifecycle', 'primary')) +
    `<div class="card analytics ${codex ? 'life-codex' : ''}"><div class="list-tools">${tabs(Object.fromEntries(platforms.map((a) => [a, platform(a)])), a, 'analytics')}${t.changed ? badge('含待应用变更', 'warn') : ''}</div>
    <div class="metric-grid">${[
      [n(t.on) + ' / ' + n(t.total), '个人技能已启用'],
      ['≈ ' + n(t.tokens), '目录 Token 估算'],
      [known(seen.length), '有本平台记录'],
      [known(older.length), '上次记录超 30 天'],
    ]
      .map(([v, s]) => `<div><strong>${v}</strong><span>${s}</span></div>`)
      .join('')}</div>
    <div class="analytics-info">${alert(scope, 'neutral')}${codex ? tokenSummary() : ''}</div>
    <div class="usage-row data-head"><span>已启用技能</span><span>目录估算</span><span>本平台记录</span>${codex ? '<span>评测用量</span>' : ''}<span>配置</span></div>
    ${
      list
        .map((x) => {
          const number = costs(x, a, current(x, a))
          return `<div class="usage-row" data-open="${x.id}"><button class="cell-name" type="button"${action('detail', x.id)}>${nameBlock(x, '', { size: 'small' })}</button>
        <div class="bar-wrap"><div class="meter"><div style="width:${(number * 100) / max}%"></div></div><span>≈ ${n(number)}</span></div>
        ${activityCell(x, a)}${codex ? tokenCell(x) : ''}
        <div>${matrixCell([x], a)}</div></div>`
        })
        .join('') || empty('ChartNoAxesColumn', '没有已启用的个人技能', '在技能库中查看此平台的配置。')
    }
    </div>
    <div class="caption">${h(app.db.method)} 读取仅代表文件被打开过，调用记录也无法证明任务完成。</div>`
  )
}
function historyPage() {
  return (
    header('每次应用都会先备份原配置。只有当前内容与备份记录匹配时才能撤销。', refreshBtn()) +
    (app.db.historyError ? alert(app.db.historyError) : '') +
    `<div class="card history">${
      app.db.history
        .map(
          (record) => `<article>
      <div class="line-item"><span class="tile ${record.undone ? 'gray' : 'teal'}">${ico(record.undone ? 'Undo2' : 'History')}</span>
      <div class="grow"><div class="row-title"><b>${record.agents.map((a) => h(platform(a))).join(' · ')}</b>${badge(record.count + ' 项变更')}</div>
      <p>${h(record.time.slice(0, 19).replace('T', ' '))} ${h(record.reason)}</p></div>
      ${record.canUndo ? btn('撤销', 'Undo2', 'undo', record.id, '', disabled()) : ''}</div>
      ${record.details?.length ? `<details><summary>查看变更明细</summary>${record.details.map((d) => `<p>${h(platform(d.agent))} · ${h(d.name)}　${h(stateNames[d.before])} → ${h(stateNames[d.after])}</p>`).join('')}</details>` : ''}
    </article>`,
        )
        .join('') ||
      empty(
        'History',
        '还没有变更',
        '确认应用平台开关后，可以在这里查看明细和撤销。',
        btn('回到技能库', 'Layers3', 'page', 'library'),
      )
    }</div>
    <div class="caption">显示最近 50 条记录。修改收藏、备注和场景清单不会写入平台配置。</div>`
  )
}
function settingsPage() {
  const db = app.db,
    s = db.settings
  const draft = app.projectDraft || { ...s, projects: [...s.projects] }
  const changed = JSON.stringify(draft) !== JSON.stringify(s)
  const item = (key, label, desc) =>
    `<label class="setting"><div><b>${h(label)}</b><small>${h(desc)}</small></div><input type="checkbox" class="check-switch" data-setting="${key}" ${draft[key] ? 'checked' : ''} ${disabled()}></label>`
  return (
    header('管理本机扫描范围、使用统计和界面主题。', refreshBtn()) +
    `<div class="settings-grid"><div>
     <section class="card padded"><div class="section-head"><h3>扫描范围</h3>${badge(s.projects.length + ' 个项目目录')}</div>
     <p>默认检查个人目录下的 Agent 技能目录、系统内置技能和规则文件。可以另选开发目录，识别项目里的技能、开发副本和规则。</p>
     <div class="folder-list">${draft.projects.map((p, i) => `<div class="folder-line">${ico('Folder', 16)}<code title="${h(p)}">${h(shortPath(p))}</code>${ib('X', '移出扫描范围', 'remove-project', i, disabled())}</div>`).join('')}</div>
     <div class="add-folder"><input id="folder" type="text" placeholder="~/Projects 或完整路径" aria-label="项目文件夹路径" value="${h(app.folder || '')}" ${disabled()}>${db.native ? ib('FolderOpen', '选择文件夹', 'folder-picker', null, disabled()) : ''}${btn('添加', 'Plus', 'add-project', null, '', disabled())}</div>
     ${item('plugins', '插件与扩展缓存', '显示缓存中的候选文件，不把缓存当成已启用。')}
     ${item('market', '插件市场缓存', '可能包含大量未安装的条目，单独标明来源。')}
     ${item('activity', '读取本地使用统计', '查询 Codex 的本机读取索引与 Claude Code 按名称汇总的调用数据。关闭后不再查询。')}
     <div class="form-footer">${changed ? link('放弃修改', 'reset-settings') : ''}${btn('保存并扫描', 'Check', 'save-settings', null, 'primary', !changed || db.readOnly ? 'disabled' : '')}</div>
     </section>
     <section class="card padded"><h3>外观</h3><div class="theme-choices">${['system', 'light', 'dark'].map((t) => btn(themeLabel[t], { system: 'Monitor', light: 'Sun', dark: 'Moon' }[t], 'theme', t, app.theme === t ? 'chosen' : '')).join('')}</div></section>
     </div><div>
     <section class="card padded"><div class="section-head"><h3>扫描概况</h3>${badge(db.elapsed + ' 秒', 'accent')}</div>
       <div class="stats-list">${Object.entries(scopes)
         .map(([k, v]) => `<p>${v}<b>${n(allSkills().filter((x) => x.scope === k).length)}</b></p>`)
         .join('')}<p>规则文件<b>${db.items.filter((x) => x.kind === 'rule').length}</b></p></div>
       <small>扫描于 ${h(db.scannedAt.slice(0, 19).replace('T', ' '))}</small>
       ${db.warnings.length ? `<details open><summary>${db.warnings.length} 条提示</summary>${db.warnings.map((w) => `<p>${h(w)}</p>`).join('')}</details>` : ''}</section>
     <section class="card padded about"><h3>本机数据</h3>
       <p>偏好、场景和备份保存在本机。备份含原配置，请妥善保管。扫描不会执行技能脚本。</p>${pathLine(db.dataDir)}
       <p>SkillShelf v${h(document.documentElement.dataset.version)} · <a href="/LICENSE-lucide.txt" target="_blank" rel="noopener">图标许可</a></p>
       ${db.demo ? '' : '<a class="textbtn" href="/demo" target="_blank" rel="noopener">打开隔离演示库 ↗</a>'}</section>
     </div></div>`
  )
}
export function content() {
  return {
    library,
    favorites: library,
    audit: auditPage,
    health: () => header('上次扫描 '+h(scanned())+' · 查看文件、工具和平台依赖，修改后可重新体检。',
      btn('重新体检','RefreshCw','recheck',null,'primary')) + healthPage(),
    evaluation: () => header('用同一模型比较有无技能的表现，或在独立副本里试改并复测。') + evaluationPage(),
    usage: usagePage,
    lifecycle: () => header('按证据安排下一步。标记只保存在本机，归档保留原文件和开关。',
      refreshBtn() + btn('使用分析', 'ArrowLeft', 'page', 'usage', 'primary')) + lifecyclePage(),
    scenes: scenesPage,
    rules: rulesPage,
    settings: settingsPage,
    history: historyPage,
  }[app.page]()
}
export function pendingBar() {
  if (!app.pending.size) return ''
  const change = delta(app.pending.values())
  return `<div class="draftbar"><div class="draftsummary">${ico('SlidersHorizontal', 19)}<div><b>${app.pending.size} 项待应用</b>
    <span>${app.sceneLabel ? h(app.sceneLabel) + ' · ' : ''}目录估算 ${change > 0 ? '+' : ''}${n(change)} tokens</span></div></div>
    <div class="end-actions">${btn('放弃', null, 'discard', null, 'bare')}${btn('预览变更', 'ArrowRight', 'preview', null, 'light')}</div></div>`
}

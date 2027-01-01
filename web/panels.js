import {
  app,
  get,
  title,
  meta,
  states,
  groupFor,
  scopes,
  stateNames,
  platform,
  platforms,
  isOn,
  current,
  enabledMode,
  pendingKey,
  shortPath,
  localDay,
  costs,
  delta,
  personal,
  writable,
  queryMatches,
  packageState,
  description,
  intentNames,
  today,
  isPersonal,
  totals,
  isLark,
  larkDocs,
  findings,
} from './library.js'
import { healthDetail, enablingWarnings } from './health.js'
import { activityDetail, valueDetail } from './lifecycle.js'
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
  options,
  select,
  disabled,
  empty,
  alert,
  logo,
  tile,
  nameBlock,
  pathLine,
  section,
  info,
} from './ui.js'

export const dateTime = (iso) => (iso ? iso.slice(0, 16).replace('T', ' ') : '')
export const modalHead = (text, sub = '') =>
  `<div class="modal-head"><div class="grow"><h2 id="modal-title">${h(text)}</h2>${sub ? `<p>${h(sub)}</p>` : ''}</div>${ib('X', '关闭对话框', 'close-modal')}</div>`
export const modalFoot = (confirm = '', cancel = '取消', extra = '') =>
  `<div class="modal-foot">${extra}${btn(cancel, null, 'close-modal')}${confirm}</div>`
export const body = (html) => `<div class="modal-body">${html}</div>`
export function basicDialog(heading, text, buttons, cancel, extra = '') {
  return (
    modalHead(heading) + body(`<p class="dialog-copy">${h(text)}</p>${extra}`) + modalFoot(buttons, cancel)
  )
}
function detailState(x) {
  const ss = states(x)
  const keys = [...platforms.filter((a) => ss[a]), ...Object.keys(ss).filter((a) => !platforms.includes(a))]
  if (!keys.length) return alert('只发现开发文件，没有识别到平台安装入口。', 'neutral')
  return keys
    .map((a) => {
      const s = ss[a],
        value = current(x, a),
        change = app.pending.has(pendingKey(x, a))
      const estimated = costs(x, a, value)
      return `<div class="agent-detail">
      <div class="inline">${logo(a, 20)}<strong>${h(platform(a))}</strong>${change ? badge('待应用', 'warn') : ''}
      ${estimated ? `<small>目录 ≈ ${estimated} Token</small>` : ''}</div>
      ${s.writable && !app.db.readOnly ? `<label class="select-wrap"><select aria-label="${h(platform(a))} 调用方式" data-mode="${h(a)}" data-id="${x.id}">${options(Object.fromEntries(s.options.map((s) => [s, stateNames[s]])), value)}</select>${ico('ChevronDown', 14)}</label>` : badge(stateNames[value] || '未知', isOn(value) ? 'accent' : '')}
      <small class="span">${h((change ? '当前配置 · ' : '') + s.reason)}</small>
    </div>`
    })
    .join('')
}
function requirements(x) {
  const required = x.requiredSkills || [],
    tools = x.requiredTools || []
  if (!required.length && !tools.length) return ''
  const skills = required
    .map((name) => {
      const match = (app.groups.get(name) || []).filter((i) => isPersonal(i))
      const agents = platforms.filter((a) => states(x)[a])
      const summary = agents.map((a) => {
        const item = match.find((i) => states(i)[a])
        return platform(a) + ' · ' + (item ? stateNames[current(item, a)] : '未发现个人入口')
      })
      return `<div class="requirement"><div class="row-title">${ico('Link2', 15)}${match.length ? link(name, 'detail', match[0].id) : h(name)}</div><small>${h(summary.join('　') || '请核对项目内的依赖')}</small></div>`
    })
    .join('')
  const commands = tools
    .map((name) => {
      const found = app.db.tools?.[name]
      return `<div class="requirement"><div class="row-title">${ico('Terminal', 15)}${h(name)}</div><small>${found ? h(shortPath(found)) : app.db.demo ? '演示库跳过命令检查' : '未在常用目录中找到，请核对本机路径'}</small></div>`
    })
    .join('')
  return section(
    '声明的依赖',
    skills + commands + '<p class="fine">根据文件头和本地路径检查，未运行命令或验证授权。</p>',
  )
}
function detailInfo(x, result) {
  const problems = findings(x,app.page==='health' && states(x)[app.agent] ? app.agent : '')
  const m = meta(x),
    isSkill = x.kind === 'skill'
  const peers = groupFor(x)
  const infoDate = result?.git || {}
  const dev =
    m.started || x.developmentDay || (infoDate.first ? '最早提交于 ' + infoDate.first.slice(0, 10) : '')
  return `${
    peers.length > 1
      ? `<div class="version-switch">
    <div class="row-title">同名文件 · ${peers.length} 份 ${link('路径和差异', 'panel-tab', 'versions', 'GitCompare')}</div>
    <label class="select-wrap"><select id="detail-file" aria-label="切换同名文件">
    ${options(Object.fromEntries(peers.map((y) => [y.id, (y === x ? '当前 · ' : '') + versionCaption(y) + ' · ' + shortPath(y.path)])), x.id)}
    </select>${ico('ChevronDown', 15)}</label>
    <small>下面只展示所选文件的状态和记录。</small></div>`
      : ''
  }
    <div class="summary-section"><div class="row-title">${badge(isSkill ? 'SKILL.md' : x.name, 'accent')}${badge(scopes[x.scope])}${x.version ? badge('v' + x.version) : ''}${m.intent ? badge(intentNames[m.intent], 'accent') : ''}</div>
    ${m.purpose ? `<p class="description"><b>用途</b>　${h(m.purpose)}</p>` : ''}
    <p class="description">${h(x.description || '暂无用途说明')}</p>
    ${x.compatibility ? `<p class="compat">兼容要求　${h(x.compatibility)}</p>` : ''}
    ${isSkill && x.valid && !app.db.readOnly ? `<div class="ev-terms">${link('用 Codex 对照评测','evaluate',x.id,'FlaskConical')}
      ${link('维护这份技能','maintain',x.id,'Copy')}</div>` : ''}
    ${problems.length?`<div class="health-info">${alert(problems[0].title)}
      ${link('查看体检 · '+problems.length+' 项','panel-tab','health','ChevronRight')}</div>`:''}</div>
    ${isSkill ? valueDetail(x) : ''}
    ${section(isSkill ? '平台状态' : '适用平台', detailState(x), isSkill ? link('状态说明', 'explain', '', 'CircleHelp') : '')}
    ${requirements(x)}
    ${isSkill ? section('使用记录', activityDetail(x)) : ''}
    ${section(
      '文件与来源',
      `${pathLine(x.path)}<dl>
      ${info('文件来源', x.source)}${x.author ? info('作者', x.author) : ''}${x.project ? info('所属目录', shortPath(x.project)) : ''}
      ${isSkill ? info('开发平台', (m.origin || x.developmentPlatform || '未知 · 可手动补充') + (m.origin ? '（手动）' : x.developmentPlatform ? '（文件声明）' : '')) : ''}
      ${isSkill ? info('开发日期', dev ? dev + (m.started ? '（手动）' : x.developmentDay ? '（文件声明）' : '') : '未知 · 可手动补充') : ''}
      ${info('本地创建', dateTime(x.created))}${x.installedAt ? info('安装时间', dateTime(x.installedAt)) : ''}
      ${info('文件修改', dateTime(x.modified))}${x.packageModified ? info('含资源更新', dateTime(x.packageModified)) : ''}
      ${infoDate.last ? info('最近提交', dateTime(infoDate.last)) : ''}${info('文件大小', n(x.size) + ' 字节')}
      ${info('内容摘要', x.hash.slice(0, 16))}</dl><p class="fine">文件创建时间可能来自复制或安装。开发平台只采用明确记录，Git 日期只反映当前路径的提交。</p>`,
      app.db.native ? link('在访达中显示', 'reveal', x.id, 'FolderOpen') : '',
    )}
    ${isSkill ? section('我的标记', `<p class="note-copy">${h(m.note || '还没有备注')}</p>${m.tags ? `<p>${h(m.tags)}</p>` : ''}`, link('编辑', 'panel-tab', 'edit', 'Pencil')) : ''}`
}
const versionCaption = (x) =>
  [scopes[x.scope], Object.keys(states(x)).map(platform).join(' / '), x.version ? 'v' + x.version : '']
    .filter(Boolean)
    .join(' · ')
function versionView(x) {
  const group = groupFor(x)
  const explanation = {
    different: '同名文件的正文有差异，可逐份对照。',
    partial: '入口文件相同，配套资源未完整核对。',
    same: '入口文件和已检查的配套资源相同。',
    resources: '入口文件相同，配套脚本或资源不同。',
  }
  return `${section('实际文件', pathLine(x.path), app.db.native ? link('在访达中显示', 'reveal', x.id, 'FolderOpen') : '')}
    ${section(
      '访问入口 · ' + x.entries.length,
      `${x.entries
        .map(
          (e) => `<div class="entry">
      <div class="row-title">${ico(e.link ? 'Link2' : 'FileText', 16)}${h(e.agents.map(platform).join(' / ') || scopes[e.scope])} ${badge(e.link ? '链接' : '直接文件')}${e.disabledFile ? badge('已改名', 'warn') : ''}</div>
      ${pathLine(e.path)}</div>`,
        )
        .join('')}
      <p class="fine">这些路径指向同一份实体文件。修改文件可能同时影响多个平台。</p>`,
    )}
    ${
      x.kind === 'skill'
        ? section(
            '同名版本 · ' + group.length,
            group.length === 1
              ? '<p class="muted">当前范围内只有这一份文件。</p>'
              : alert(explanation[packageState(group)], 'neutral') +
                  group
                    .map(
                      (other) => `<div class="version">
          <div class="row-title"><b>${h(versionCaption(other))}</b>${x === other ? badge('当前', 'accent') : ''}</div>${pathLine(other.path)}
          <small>${h(dateTime(other.modified))} · ${h(other.hash.slice(0, 10))}</small>
          ${x === other ? '' : `<div class="link-row">${link('查看此版本', 'detail', other.id)}<button type="button" class="textbtn"${action('compare', x.id)} data-other="${other.id}">${ico('GitCompare', 15)} 对比当前版本</button></div>`}
        </div>`,
                    )
                    .join(''),
          )
        : ''
    }`
}
function editView(x) {
  const m = meta(x)
  const field = (key, label, placeholder = '', type = 'text') =>
    `<label class="form-field">${label}<input name="${key}" value="${h(m[key])}" type="${type}" placeholder="${h(placeholder)}" maxlength="160" ${type === 'date' ? 'max="' + today() + '"' : ''}></label>`
  return `<form id="edit-meta" data-id="${x.id}">
    ${alert('标记只保存在本机，不改动源文件或平台开关。', 'neutral', 'Bookmark')}
    ${field('alias', '显示名称', x.displayName || x.name)}
    ${field('purpose', '一句话用途', description(x).slice(0, 65))}
    <label class="form-field">使用计划<select name="intent">${options({ '': '暂不标记', ...intentNames }, m.intent || '')}</select></label>
    <div class="field-pair">${field('origin', '开发平台', x.developmentPlatform || '例如 Codex')}${field('started', '开发日期', '', 'date')}</div>
    ${field('tags', '标签', '例如 产品、评测、写作')}
    <label class="form-field">备注<textarea rows="5" name="note" maxlength="1000" placeholder="上次改了什么，之后打算怎么用…">${h(m.note)}</textarea></label>
    <div class="form-footer">${btn('返回概览', null, 'panel-tab', 'info')}<button type="submit" class="btn primary" ${disabled()}>${ico('Check', 16)}保存标记</button></div>
  </form>`
}
function sourceText(text) {
  if (!app.focusLine) return h(text)
  const lines = text.split(/\r?\n/)
  if (app.focusLine>lines.length) return alert('目标行超出预览，请查看原文件。')+h(text)
  return lines.map((s,i) => i+1===app.focusLine ? `<mark id="source-hit">${h(s)}</mark>` : h(s)).join('\n')
}
export function drawer(x, result) {
  const m = meta(x),
    group = groupFor(x)
  const options = {
    info: '概览',
    ...(x.kind==='skill'?{health:'体检'}:{}),
    versions: '路径与版本' + (group.length > 1 ? ' ' + group.length : ''),
    raw: '原文',
  }
  if (x.kind === 'skill') options.edit = '标记'
  const raw =
    result?.body !== undefined
      ? `${result.truncated ? alert('只显示原文的前 24 万个字符。') : ''}<pre class="raw">${sourceText(result.body)}</pre>`
      : result?.error
        ? alert(result.error)
        : '<p class="muted">正在读取原文…</p>'
  return `<div class="panel-top"><div class="drawer-title">${tile(x, 'large')}<div class="grow"><h2 id="drawer-title">${h(title(x))}</h2><small>${h(x.name === title(x) ? scopes[x.scope] : x.name)}</small></div>
    ${x.kind === 'skill' ? ib('Star', m.favorite ? '取消收藏' : '收藏', 'star', x.id, disabled(), m.favorite ? 'starred' : '') : ''}${ib('X', '关闭详情', 'close-panel')}</div>
    ${tabs(options, app.panelTab, 'panel-tab')}</div>
    <div class="drawer-scroller">${app.panelTab === 'health' ? healthDetail(x) : app.panelTab === 'edit' ? editView(x) : app.panelTab === 'versions' ? versionView(x) : app.panelTab === 'raw' ? raw : detailInfo(x, result)}</div>
    ${app.pending.size ? `<div class="drawer-footer"><span>${app.pending.size} 项待应用</span>${btn('预览变更', 'ArrowRight', 'preview', null, 'primary')}</div>` : ''}`
}
export function diffDialog(a, b, result) {
  const files = groupFor(a)
  const selectVariant = files.length > 2 && a.name === b.name
  const picker = selectVariant
    ? `<label class="form-field">与当前文件 A 比较<select id="diff-other" data-id="${a.id}">${options(Object.fromEntries(files.filter((x) => x !== a).map((x) => [x.id, shortPath(x.path)])), b.id)}</select></label>`
    : ''
  const changes = result.resources?.changes || []
  const resources = result.resources?.available
    ? changes.length
      ? `<details open><summary>配套资源有 ${changes.length} 项变化</summary>${changes.map((r) => `<div class="resource-row">${badge({ added: '新增', removed: '移除', changed: '改动' }[r.kind])}<code>${h(r.path)}</code></div>`).join('')}</details>`
      : '<p class="muted">已检查的配套资源相同。</p>'
    : '<p class="muted">配套资源未完整核对，以下只比较入口文件。</p>'
  const filesHTML = [a, b]
    .map(
      (x, i) =>
        `<div class="diff-path"><b>${i ? 'B' : 'A'}</b><div class="grow">${pathLine(x.path)}<small>${h(versionCaption(x))}　${h(dateTime(x.modified))}</small></div></div>`,
    )
    .join('')
  return (
    modalHead('版本对比', '以 A 为基准，查看 B 中增加和移除的内容。') +
    body(
      filesHTML +
        picker +
        resources +
        (result.same
          ? alert('两份入口文件内容完全相同。', 'neutral', 'Check')
          : !result.lines.length
            ? alert('文件摘要不同，脱敏后的可见行相同。请核对换行符或原文件。')
            : `<div class="diff">${result.lines.map((line) => `<div class="${line.startsWith('@@') ? 'offset' : line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : ''}">${h(line) || ' '}</div>`).join('')}</div>`) +
        (result.truncated ? alert('只显示前 700 行差异。') : ''),
    ) +
    modalFoot('', '完成')
  )
}

export function explainDialog() {
  return (
    modalHead('如何读懂状态') +
    body(
      `<div class="explainer"><p><b>已启用 / 关闭</b> 按个人配置判断。项目策略、客户端版本和已打开的会话可能影响实际效果。</p>
    <p><b>仅手动</b> 保留手动调用。<b>仅名称</b> Claude Code 只在目录列出名称，仍可能调用。点进详情可以调整调用方式。</p>
    <p><b>${ico('CircleCheck', 15)} 发现入口</b> 仅发现文件，无法确定当前是否加载。<b>—</b> 未发现此平台的安装入口。其他平台详情可在「路径与版本」查看。</p>
    <p><b>最近记录</b> Codex 成功读取正文或资料的轮数，同轮只计一次。Claude Code 按名称统计调用次数。多份文件显示最近有记录的一份。暂无记录的技能也可能用过。</p>
    <p><b>目录估算</b> ${h(app.db.method)}</p>
    <p><b>常用、备用、归档</b> 只记录个人计划，不改变平台设置。开关需经预览确认才会写入。</p></div>`,
    ) +
    modalFoot('', '知道了')
  )
}
export function larkDialog(selected) {
  const agents = platforms.filter((a) => writable(a).some(isLark))
  const a = agents.includes(selected) ? selected : agents[0]
  if (!a) return basicDialog('飞书套件', '没有可管理的飞书个人技能。', '', '知道了')
  const files = writable(a).filter(isLark),
    count = files.filter((x) => isOn(current(x, a))).length
  const docs = larkDocs(a)
  const choice = (
    mode,
    label,
    desc,
    key,
  ) => `<button class="batch-option" type="button"${action('set-lark', mode)} data-agent="${a}">
      <span class="tile teal">${ico(key, 18)}</span><div class="grow"><b>${h(label)}</b><small>${h(desc)}</small></div>${ico('ChevronRight', 16)}</button>`
  return (
    modalHead('批量管理飞书', '按平台调整全部可管理的个人飞书技能，不受列表筛选影响。') +
    body(`<div class="batch-tabs">${tabs(Object.fromEntries(agents.map((k) => [k, platform(k)])), a, 'lark-manage')}</div>
      <p class="muted">${h(platform(a))} 中已启用 ${count} / ${files.length} 项，含尚未应用的变更。</p>
      ${docs.length ? choice('doc', docs.length > 1 ? '保留文档及依赖' : '只保留飞书文档', '保留 ' + docs.map((x) => x.name).join('、') + '，关闭其他飞书入口。', 'FileText') : ''}
      ${choice('off', '全部关闭', '保留文件，日后可以重新打开。', 'CircleOff')}
      ${choice('on', '全部启用', '恢复该平台可管理的飞书入口。', 'CircleCheck')}
      <p class="fine">选择后先加入待应用列表，确认预览前不会写入配置。相关工具、授权和依赖仍需可用。</p>`) +
    modalFoot('', '取消')
  )
}
export function sceneEditor() {
  const s = app.sceneDraft,
    available = platforms.filter((a) => writable(a).length)
  const active = Object.keys(s.targets)
  if (!available.length)
    return basicDialog('暂无可切换的技能', '请检查平台权限或试用隔离演示库。', '', '知道了')
  const choices = available
    .map(
      (a) =>
        `<label class="pick-agent"><input type="checkbox" name="agent" value="${a}" ${active.includes(a) ? 'checked' : ''}>${logo(a, 17)}${platform(a)}</label>`,
    )
    .join('')
  const missing = active.flatMap((a) =>
    s.targets[a]
      .filter((id) => !writable(a).some((x) => x.id === id))
      .map((id) => (s.labels?.[id] || id) + ' · ' + platform(a)),
  )
  return (
    modalHead(s.id ? '编辑场景' : '新建场景', '只保存组合。应用时，所选平台的其他可管理个人技能会关闭。') +
    body(`<div class="scene-fields">
      <label class="form-field">场景名称<input id="sceneName" maxlength="32" placeholder="例如 产品评审" value="${h(s.name)}"></label>
      <div class="form-field">管理哪些平台<div class="pick-agents">${choices}</div></div></div>
      ${missing.length ? alert('有不可管理的入口，保存时需移除。' + missing.join('、')) + link('移除失效项', 'prune-scene') : ''}
      ${active.some((a) => !s.targets[a].length) ? alert('有平台未选任何技能，应用时该平台的全部可管理个人技能会关闭。') : ''}
      <div class="editor-tools">${search(app.editorQuery, 'editorQuery', '搜索需要保留的技能')}
        <div>${link('沿用当前', 'select-scene', 'current')}${link('全选匹配', 'select-scene', 'all')}${link('清空匹配', 'select-scene', 'none')}</div></div>
      <div id="sceneChoices">${sceneOptions()}</div>`) +
    modalFoot(
      btn(
        '保存场景',
        'Check',
        'save-scene',
        null,
        'primary',
        missing.length || !active.length ? 'disabled' : '',
      ),
      '取消',
      '<small id="sceneTotal">' + sceneTotal() + '</small>',
    )
  )
}
export function sceneTotal() {
  return Object.entries(app.sceneDraft.targets)
    .map(([a, ids]) => platform(a) + ' ' + ids.length)
    .join(' · ')
}
export function sceneOptions() {
  const s = app.sceneDraft
  const active = platforms.filter((a) => s.targets[a])
  if (!active.length) return alert('至少选择一个要管理的平台。')
  const list = personal().filter(
    (x) => active.some((a) => states(x)[a]?.writable) && queryMatches(x, app.editorQuery),
  )
  return `<div class="editor-grid" style="--cols:${active.length}"><div class="scene-choice labels"><span>保留的技能</span>${active.map((a) => `<span>${platform(a)}</span>`).join('')}</div>
    ${
      list
        .map(
          (x) => `<div class="scene-choice">
      ${nameBlock(x, groupFor(x).length > 1 ? shortPath(x.path) : '', { size: 'small' })}
      ${active
        .map((a) =>
          states(x)[a]?.writable
            ? `<label><input type="checkbox" data-scene-agent="${a}" value="${x.id}" aria-label="${h(platform(a) + ' ' + title(x))}" ${s.targets[a].includes(x.id) ? 'checked' : ''}></label>`
            : '<span class="dash">—</span>',
        )
        .join('')}
      </div>`,
        )
        .join('') || empty('Search', '没有匹配项', '试试其他关键词。')
    }</div>`
}
function previewAfter(a) {
  const t = totals(a)
  const before = personal().filter((x) => isOn(states(x)[a]?.state))
  const beforeTokens = before.reduce((sum, x) => sum + costs(x, a, states(x)[a].state), 0)
  const kept = personal().filter((x) => isOn(current(x, a)))
  const retained = kept
    .map(
      (x) =>
        `<span title="${h(shortPath(x.path))}">${h(title(x))}${current(x, a) === 'manual' ? '（仅手动）' : ''}</span>`,
    )
    .join('')
  return `<div class="preview-after">
    <div><span>个人启用</span><b>${before.length} ${ico('ArrowRight', 14)} ${t.on} 项</b></div>
    <div><span>目录估算</span><b>${n(beforeTokens)} ${ico('ArrowRight', 14)} ${n(t.tokens)} tokens</b></div>
    <div class="after-list">${
      !kept.length
        ? '<b class="warn-text">应用后没有已启用的个人技能</b>'
        : kept.length > 7
          ? `<details><summary>查看应用后启用的 ${kept.length} 项</summary><div>${retained}</div></details>`
          : `<div>${retained}</div>`
    }</div>
  </div>`
}
export function previewDialog(result) {
  const total = delta(result.changes),
    off = result.changes.filter((c) => c.after === 'off').length
  const warning=enablingWarnings(result.changes)
  const blocks = platforms
    .map((a) => {
      const rows = result.changes.filter((c) => c.agent === a)
      if (!rows.length) return ''
      const notes = [...new Set(rows.map((c) => c.note).filter(Boolean))]
      const lines = rows
        .map(
          (
            c,
          ) => `<div class="change-row"><div class="grow"><b>${h(c.name)}</b>${groupFor(get(c.id)).length > 1 ? `<small>${h(shortPath(c.path))}</small>` : ''}</div>
        <span>${h(stateNames[c.before])}</span>${ico('ArrowRight', 14)}${badge(stateNames[c.after], isOn(c.after) ? 'accent' : 'warn')}</div>`,
        )
        .join('')
      return `<section class="change-group"><div class="row-title">${logo(a, 19)}${platform(a)} ${badge(rows.length + ' 项变更')}</div>
      ${previewAfter(a)}
      ${pathLine(rows[0].file)}
      ${rows.length > 10 ? `<details class="preview-lines"><summary>查看 ${rows.length} 项变更明细</summary>${lines}</details>` : lines}
      <div class="config-help">${notes.map((t) => `<p>${h(t)}</p>`).join('')}</div></section>`
    })
    .join('')
  return (
    modalHead(
      (app.db.demo ? '演示 · ' : '') + '预览变更',
      app.sceneLabel
        ? '场景「' + app.sceneLabel + '」只影响下列平台。'
        : '确认后才会备份并更新以下个人配置。',
    ) +
    body(`<div class="preview-summary"><b>${result.changes.length} 项变更</b><span>关闭 ${off} 项</span><span>启用或调整 ${result.changes.length - off} 项</span><strong>≈ ${total > 0 ? '+' : ''}${n(total)} tokens</strong></div>
    ${app.db.demo ? alert('演示操作只写入临时样本。', 'neutral', 'FlaskConical') : alert('备份保存在本机，可能包含原配置中的密钥。应用后可在「变更记录」撤销。', 'neutral', 'ShieldCheck')}
    ${(result.impacts || []).map((item) => alert(platform(item.agent) + ' 的 ' + item.dependency + ' ' + item.reason + '，' + item.users.slice(0, 4).join('、') + (item.users.length > 4 ? ' 等 ' + item.users.length + ' 项' : '') + '声明依赖它。请核对是否需要保留。', 'warn', 'TriangleAlert')).join('')}
    ${warning?alert(warning):''}
    ${blocks}<p class="fine">目录估算为各平台变化量之和，未计入正文、插件、系统规则或缓存。预览 10 分钟内有效。</p>`) +
    modalFoot(
      btn(app.db.demo ? '确认应用到演示库' : '确认应用到本机', 'Check', 'apply', null, 'primary'),
      '返回调整',
    )
  )
}
export function finishDialog(changes) {
  const agents = [...new Set(changes.map((c) => c.agent))]
  return (
    modalHead(app.db.demo ? '演示配置已更新' : '已更新个人配置') +
    body(
      `<div class="finish">${ico('CircleCheck', 32)}<p>已应用 ${changes.length} 项变更并完成备份。</p></div>${
        app.db.demo
          ? alert('仅修改了演示样本。可以在变更记录中撤销本次操作。', 'neutral')
          : agents
              .map(
                (a) =>
                  `<p class="dialog-copy"><b>${platform(a)}</b>　${h({ codex: '重启 Codex 后核对技能列表。', gemini: '在 Gemini CLI 执行 /skills reload。', claude: '新建 Claude Code 会话，用 /skills 核对。' }[a])}</p>`,
              )
              .join('')
      }`,
    ) +
    modalFoot(btn('查看变更记录', 'History', 'go-history', null, 'primary'), '完成')
  )
}

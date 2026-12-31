import {
  app,
  platform,
  platforms,
  meta,
  title,
  isLark,
  shortPath,
  states,
  current,
  stateNames,
  isOn,
  usage,
  age,
  dateLabel,
  kinds,
  pendingKey,
} from './library.js'

export const $ = (s, el = document) => el.querySelector(s)
export const $$ = (s, el = document) => [...el.querySelectorAll(s)]
export const h = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
export const n = (x) => Number(x || 0).toLocaleString('en-US')
export const ico = (key, size = 17, cls = '') =>
  `<svg class="ico ${cls}" width="${size}" height="${size}" aria-hidden="true"><use href="/icons.svg#${key}"></use></svg>`
export const attr = (k, v) => (v == null ? '' : ` data-${k}="${h(v)}"`)
export const action = (what, id) => ' data-do="' + what + '"' + attr('id', id)
export const ib = (key, desc, doIt, id, extra = '', cls = '') =>
  `<button type="button" class="iconbtn ${cls}" aria-label="${h(desc)}" title="${h(desc)}"${action(doIt, id)} ${extra}>${ico(key, 17)}</button>`
export const btn = (text, key, doIt, id, cls = '', extra = '') =>
  `<button type="button" class="btn ${cls}"${action(doIt, id)} ${extra}>${key ? ico(key, 16) : ''}<span>${h(text)}</span></button>`
export const link = (text, doIt, id, icon = '') =>
  `<button type="button" class="textbtn"${action(doIt, id)}>${icon ? ico(icon, 15) : ''}${h(text)}</button>`
export const badge = (text, tone = '') => `<span class="badge ${tone}">${h(text)}</span>`
export const options = (obj, selected) =>
  Object.entries(obj)
    .map(([k, v]) => `<option value="${h(k)}" ${k === selected ? 'selected' : ''}>${h(v)}</option>`)
    .join('')
export const disabled = () => (app.db.readOnly ? 'disabled' : '')
export function select(id, label, values, value, cls = '') {
  return `<label class="select-wrap ${cls}"><select aria-label="${h(label)}" id="${id}">${options(values, value)}</select>${ico('ChevronDown', 14)}</label>`
}
export function search(value, id = 'query', hint = '搜索名称、用途或路径') {
  return `<label class="search">${ico('Search', 16)}<input id="${id}" type="search" value="${h(value)}" autocomplete="off" aria-label="${h(hint)}" placeholder="${h(hint)}">${value ? ib('X', '清空搜索', 'clear-query', id) : id === 'query' ? '<kbd>/</kbd>' : ''}</label>`
}
export const empty = (icon, heading, copy, buttons = '') =>
  `<div class="empty"><span class="empty-icon">${ico(icon, 29)}</span><h3>${h(heading)}</h3><p>${h(copy)}</p>${buttons}</div>`
export const alert = (msg, tone = 'warn', icon = 'Info') =>
  `<div class="note ${tone}">${ico(icon, 16)}<div>${h(msg)}</div></div>`
export const info = (label, value, cls = '') =>
  `<div class="kv ${cls}"><dt>${h(label)}</dt><dd>${h(value || '未知')}</dd></div>`
export const brand = () => `<img src="/mark.svg" width="35" height="35" alt=""><strong>SkillShelf</strong>`
export function logo(a, size = 24) {
  // Generic platform abbreviations, with names shown beside them.
  const mark = { codex: ['CX', '#235eb0'], claude: ['CC', '#92532a'], gemini: ['GM', '#584b9f'] }[a]
  if (!Array.isArray(mark)) return ico('Box', size)
  const [letters, fill] = mark
  return `<svg class="logo" aria-hidden="true" focusable="false" width="${size}" height="${size}" viewBox="0 0 32 32">
    <rect width="32" height="32" rx="8" fill="${fill}"/>
    <text x="16" y="21" fill="#fff" text-anchor="middle" font-size="14" font-weight="650">${letters}</text></svg>`
}
export function tileData(x) {
  if (x.kind === 'rule') return ['FileText', 'gray']
  if (isLark(x)) return ['Send', 'blue']
  const styles = [
    [/model-eval|eval|test|review-kit/, 'FlaskConical', 'violet'],
    [/xhs|image|design|poster|video|media/, 'SwatchBook', 'pink'],
    [/headline|write|copywriting|article/, 'Feather', 'amber'],
    [/orca|code|script|cli\b|program/, 'SquareTerminal', 'blue'],
    [/browser|tabbit|web|search/, 'Globe', 'sky'],
    [/product-prd|roadmap|product-plan/, 'ClipboardList', 'teal'],
    [/page-prd|canvas|prototype|frontend/, 'LayoutTemplate', 'indigo'],
    [/rag|doc|file|word|project|note/, 'Files', 'blue'],
    [/learn|study|concept/, 'GraduationCap', 'amber'],
    [/archive|organize/, 'Archive', 'amber'],
    [/job|work/, 'BriefcaseBusiness', 'sky'],
    [/product|scout|discover/, 'Compass', 'violet'],
    [/skill|tool|plugin/, 'Boxes', 'teal'],
    [/report|sheet|stat|metric/, 'ChartNoAxesColumn', 'teal'],
    [/chat|wechat/, 'MessageCircle', 'teal'],
  ]
  const match = styles.find((s) => s[0].test(x.name.toLowerCase()))
  return match
    ? match.slice(1)
    : ['Component', ['violet', 'blue', 'teal', 'pink', 'amber'][x.name.length % 5]]
}
export const tile = (x, size = '') => {
  const [icon, tone] = tileData(x)
  return `<span class="tile ${tone} ${size}">${ico(icon, size === 'large' ? 24 : size === 'small' ? 15 : 18)}</span>`
}
export function nameBlock(x, sub = '', opts = {}) {
  const label = title(x)
  return `<div class="name-block">${tile(x, opts.size)}<div class="min"><div class="name-line">
    <b title="${h(label)}">${h(label)}</b>${meta(x).favorite ? ico('Star', 13, 'starred') : ''}${opts.warn ? ico('TriangleAlert', 14, 'warn-text') : ''}${opts.tag || ''}</div>
    ${sub || label !== x.name ? `<small class="truncate" title="${h(sub || x.name)}">${h(sub || x.name)}</small>` : ''}
    </div></div>`
}
export function usageLabel(x) {
  const rec = usage(x)
  if (!rec?.count)
    return `<span class="unknown" title="未在可用统计里找到记录，不能据此判定从未使用">暂无记录</span>`
  return `<div class="used ${age(rec.last) > 30 ? 'old' : ''}" title="${h(rec.last || '日期未知')} · ${h(kinds[rec.type])} ${n(rec.count)} 条"><span>${h(rec.last ? dateLabel(rec.last) : '日期未知')}</span><small>${h(kinds[rec.type])} ${n(rec.count)} 次</small></div>`
}
export function matrixCell(group, a) {
  const found = group.filter((x) => states(x)[a])
  if (!found.length) return '<span class="dash" title="本次扫描未发现此平台入口">—</span>'
  const editable = found.filter((x) => states(x)[a].writable)
  if (editable.length > 1)
    return `<button type="button" class="multi" title="分别管理同名版本"${action('detail', editable[0].id)}>${editable.filter((x) => isOn(current(x, a))).length}/${editable.length} ${ico('ChevronRight', 12)}</button>`
  const x = editable[0] || found[0],
    s = states(x)[a]
  if (!editable.length) {
    return `<button type="button" class="known ${s.state}" title="${h(s.reason)}" aria-label="${h(platform(a) + ' ' + s.reason)}"${action('detail', x.id)}>${s.state === 'available' ? ico('CircleCheck', 16) : h(stateNames[s.state])}</button>`
  }
  const state = current(x, a),
    active = isOn(state)
  const changed = app.pending.has(pendingKey(x, a))
  const hint = `${platform(a)} · ${stateNames[state]}${changed ? '（待应用）' : ''}。${s.reason}${found.length > 1 ? ' 仅切换个人目录中的这一份。' : ''}`
  return `<button type="button" role="switch" aria-checked="${active}" aria-label="${h(title(x) + ' · ' + platform(a))}" title="${h(hint)}" class="toggle ${changed ? 'changed' : ''} ${state}"${action('toggle', x.id)} data-agent="${a}" ${disabled()}><span></span>${['manual', 'name-only'].includes(state) ? `<em>${state === 'manual' ? '手' : '名'}</em>` : ''}</button>`
}
export function pathLine(path, copy = true) {
  return `<div class="pathline"><code title="${h(path)}">${h(shortPath(path))}</code>${copy ? ib('Copy', '复制完整路径', 'copy', path) : ''}</div>`
}
export function section(title, html, action = '') {
  return `<section class="section"><div class="section-head"><h3>${h(title)}</h3>${action}</div>${html}</section>`
}
export function tabs(map, selected, what) {
  return `<div class="tabs">${Object.entries(map)
    .map(
      ([k, label]) =>
        `<button type="button" aria-pressed="${k === selected}" class="${k === selected ? 'active' : ''}"${action(what, k)}>${h(label)}</button>`,
    )
    .join('')}</div>`
}
export const platformLegend = () =>
  platforms.map((a) => `<span class="inline">${logo(a, 16)}${platform(a)}</span>`).join('')

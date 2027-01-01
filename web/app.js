import { api, channel } from './transport.js'
import { enterEvaluation, evaluationAction } from './evaluation.js'
import { hasCopyEdits } from './maintenance.js'
import {
  app,
  get,
  install,
  meta,
  today,
  platform,
  platforms,
  states,
  current,
  isOn,
  stage,
  toggle,
  recipes,
  sceneChanges,
  writable,
  queryMatches,
  findings,
  shortPath,
  isLark,
  enabledMode,
  larkDocs,
} from './library.js'
import { $, $$, h, btn, ico, alert } from './ui.js'
import { pages, sidebar, content, pendingBar } from './views.js'
import {
  drawer,
  diffDialog,
  basicDialog,
  explainDialog,
  previewDialog,
  finishDialog,
  sceneEditor,
  sceneOptions,
  sceneTotal,
  modalHead,
  body,
  modalFoot,
  larkDialog,
} from './panels.js'

const html = document.documentElement
const panel = $('#panel'),
  modal = $('#modal')
let activeDetail = null,
  preview = null,
  toasting,
  busy = false,
  requestSerial = 0,
  continuation = null

const evidencePage = () => ['usage', 'lifecycle'].includes(app.page)
let evidenceRequest = 0

// A report may change independently of a scan (review, cancellation, replacement).
// Never let a late response overwrite a newer library or an in-progress edit.
async function loadEvidence() {
  const request = ++evidenceRequest, snapshot = app.db
  let result
  try {
    result = await api('lifecycle')
    if (result.revision !== snapshot.revision)
      result = { error: '清单已变化，请重新扫描后查看依据。' }
  } catch (error) {
    result = { error: error.message || '暂时无法读取本机报告。' }
  }
  if (request !== evidenceRequest || snapshot !== app.db) return
  app.lifecycle = result
  if (evidencePage()) {
    if (document.activeElement?.id === 'query') inputRender('query', renderMain)
    else renderMain()
  }
  if (app.panel && app.panelTab === 'info') panelRender()
}

function installSnapshot(snapshot) {
  install(snapshot)
  app.lifecycle = null
  if (evidencePage()) loadEvidence()
}

function toast(message, fail = false) {
  clearTimeout(toasting)
  const node = $('#toast')
  const top = modal.open ? modal : panel.open ? panel : document.body
  top.append(node)
  node.className = fail ? 'fail' : ''
  node.innerHTML = ico(fail ? 'CircleAlert' : 'CircleCheck', 17) + `<span>${h(message)}</span>`
  node.hidden = false
  toasting = setTimeout(hideToast, fail ? 6500 : 2800)
}
function hideToast() {
  const node = $('#toast')
  if (node) {
    node.hidden = true
    document.body.append(node)
  }
}
async function run(fn) {
  if (busy) return
  busy = true
  const wait = setTimeout(() => {
    $('#working').hidden = false
  }, 180)
  try {
    await fn()
  } catch (e) {
    toast(e.message || '操作失败，请稍后重试。', true)
  } finally {
    busy = false
    clearTimeout(wait)
    $('#working').hidden = true
  }
}
function setTheme(value) {
  app.theme = ['light', 'dark', 'system'].includes(value) ? value : 'system'
  html.dataset.theme =
    app.theme === 'system'
      ? matchMedia('(prefers-color-scheme: dark)').matches
        ? 'dark'
        : 'light'
      : app.theme
  try {
    localStorage.setItem('skillshelf.theme', app.theme)
  } catch {}
}
try {
  setTheme(localStorage.getItem('skillshelf.theme') || 'system')
} catch {
  setTheme('system')
}
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
  if (app.theme === 'system') setTheme('system')
})
function renderMain() {
  $('#main').innerHTML = content()
  $('#pending').innerHTML = pendingBar()
  document.body.classList.toggle('has-draft', !!app.pending.size)
}
function render() {
  $('#sidebar').innerHTML = sidebar()
  renderMain()
  document.title = (app.db.demo ? '演示 · ' : '') + pages[app.page][0] + ' · SkillShelf'
}
function showModal(markup, kind = 'basic') {
  hideToast()
  app.dialog = kind
  modal.className = kind
  modal.innerHTML = markup
  if (!modal.open) modal.showModal()
  modal.scrollTop = 0
  $('.modal-body', modal)?.scrollTo(0, 0)
}
function closeModal() {
  hideToast()
  if (modal.open) modal.close()
  app.dialog = null
  continuation = null
  preview = null
}
function closePanel() {
  hideToast()
  requestSerial++
  if (panel.open) panel.close()
  app.panel = null
  activeDetail = null
}
function panelRender(keep = true) {
  if (!app.panel) return
  const top = keep ? $('.drawer-scroller', panel)?.scrollTop || 0 : 0
  const readingFiles = keep && !!$('details.life-references[open]', panel)
  hideToast()
  panel.innerHTML = drawer(get(app.panel), activeDetail)
  const files = $('details.life-references', panel)
  if (readingFiles && files) files.open = true
  $('.drawer-scroller', panel).scrollTop = top
  if (app.focusLine) $('#source-hit', panel)?.scrollIntoView({ block:'center' })
}
function focusReferences() {
  const files = $('details.life-references', panel)
  if (files) {
    files.open = true
    $('summary', files)?.focus({ preventScroll: true })
    files.scrollIntoView({ block: 'center' })
  }
}
function openDetail(id, tab = 'info', showReferences = false) {
  if (!get(id)) throw Error('该技能已移走，请重新扫描。')
  const serial = ++requestSerial
  app.panel = id
  app.focusLine = null
  app.panelTab = tab
  activeDetail = null
  if (!evidencePage()) app.lifecycle = null
  panelRender(false)
  if (!panel.open) panel.showModal()
  if (showReferences) focusReferences()
  if (get(id).kind === 'skill' && !evidencePage()) loadEvidence()
  api('detail', { id })
    .catch((e) => ({ error: e.message }))
    .then((data) => {
      if (serial !== requestSerial || app.panel !== id) return
      activeDetail = data
      if (['info', 'raw'].includes(app.panelTab)) panelRender()
      if (showReferences && app.panelTab === 'info' && $('details.life-references[open]', panel))
        focusReferences()
    })
}
function resetFilter() {
  Object.assign(app, {
    q: '',
    agent: '',
    status: '',
    source: '',
    folderScope: '',
    sort: 'recent',
    order: 1,
    limit: 65,
    expand: false,
    filters: false,
    healthScope: 'user',
    healthFilter: 'all',
    healthCategory: '',
    lifeFilter: 'all',
    lifeCategory: '',
    lifeScope: '',
    lifeExpanded: new Set(),
  })
}
function go(page, skill='', extra='') {
  if (!pages[page]) return
  closeModal()
  closePanel()
  document.body.classList.remove('menu-open')
  if (app.page !== page) {
    resetFilter()
    app.issueFilter = 'all'
    if (page === 'library') app.scope = 'user'
  }
  app.page = page
  if(page==='evaluation')enterEvaluation(skill,extra)
  if (evidencePage()) {
    if (page === 'usage' && platforms.includes(extra)) app.analyticsAgent = extra
    app.lifecycle = null
    loadEvidence()
  }
  if (location.hash !== '#' + page) history.pushState({}, '', '#' + page)
  render()
  window.scrollTo(0, 0)
  if (evidencePage() && skill) openLinkedSkill(skill)
}
window.addEventListener('popstate', () => {
  const [page, skill, extra] = location.hash.slice(1).split('/')
  if (app.db && (page === 'usage' || page === 'lifecycle') && (skill || extra))
    history.replaceState({}, '', '#' + page)
  if (app.db) go(Object.hasOwn(pages, page) ? page : 'library', skill, extra)
})
function openLinkedSkill(skill) {
  if (get(skill)?.kind === 'skill') openDetail(skill, app.page === 'health' ? 'health' : 'info')
  else toast('该入口已移走，请核对最新清单。')
}
function withCleanDraft(fn) {
  if (!app.pending.size) return fn()
  continuation = fn
  showModal(
    basicDialog(
      '有尚未应用的开关',
      '继续后将放弃当前 ' + app.pending.size + ' 项待应用变更。已保存的配置不受影响。',
      btn('放弃并继续', null, 'continue', null, 'primary'),
    ),
  )
}
async function load(action = 'library', data = {}) {
  const snapshot = await api(action, data)
  closeModal()
  closePanel()
  installSnapshot(snapshot)
  render()
}
async function patch(action, data) {
  Object.assign(app.db, await api(action, data))
  render()
}
async function preparePreview() {
  if (!app.pending.size) return
  const result = await api('preview', { revision: app.db.revision, changes: [...app.pending.values()] })
  preview = result
  showModal(previewDialog(result), 'preview')
}
async function applyChanges() {
  if (!preview) return
  const { changes, token } = preview
  const snapshot = await api('apply', { revision: app.db.revision, token, confirm: true })
  closeModal()
  closePanel()
  installSnapshot(snapshot)
  render()
  showModal(finishDialog(changes))
}
function findScene(id) {
  return [...app.db.scenes, ...recipes()].find((s) => s.id === id)
}
function sceneStart(id) {
  const s = findScene(id)
  const a = platforms.find((a) => writable(a).length)
  app.sceneDraft = s
    ? JSON.parse(JSON.stringify(s))
    : {
        name: '',
        targets: a
          ? {
              [a]: writable(a)
                .filter((x) => isOn(states(x)[a].state))
                .map((x) => x.id),
            }
          : {},
      }
  if (s?.preset) delete app.sceneDraft.id
  app.editorQuery = ''
  showModal(sceneEditor(), 'scene-editor')
}
function syncEditor() {
  const old = $('.modal-body', modal)?.scrollTop || 0
  const listTop = $('#sceneChoices', modal)?.scrollTop || 0
  showModal(sceneEditor(), 'scene-editor')
  $('.modal-body', modal).scrollTop = old
  if ($('#sceneChoices')) $('#sceneChoices').scrollTop = listTop
}
function selectSceneRows(mode) {
  const targets = app.sceneDraft.targets
  for (const a of Object.keys(targets)) {
    const list = new Set(targets[a])
    for (const x of writable(a)) {
      if (!queryMatches(x, app.editorQuery)) continue
      if (mode === 'all' || (mode === 'current' && isOn(states(x)[a].state))) list.add(x.id)
      else list.delete(x.id)
    }
    targets[a] = [...list]
  }
  syncEditor()
}
async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value)
    toast('已复制完整路径')
  } catch {
    showModal(
      basicDialog(
        '复制路径',
        '浏览器未授权剪贴板，请选中下方完整路径复制。',
        '',
        '完成',
        `<textarea readonly class="fallback-path">${h(value)}</textarea>`,
      ),
    )
    $('.fallback-path').select()
  }
}
function editSettings() {
  if (!app.projectDraft) app.projectDraft = { ...app.db.settings, projects: [...app.db.settings.projects] }
  return app.projectDraft
}
function addFolder(value) {
  value = value.trim().replace(/\/+$/, '')
  if (!value) throw Error('请输入或选择一个项目目录。')
  if (value.startsWith('~/')) value = app.db.home + value.slice(1)
  if (!value.startsWith('/')) throw Error('请输入完整路径，例如 ~/Projects。')
  const projects = editSettings().projects
  if (!projects.includes(value)) projects.push(value)
  app.folder = ''
  renderMain()
}
function filterUpdate() {
  app.limit = 65
  renderMain()
}
function inputRender(id, fn) {
  const el = $('#' + id)
  const start = el?.selectionStart,
    end = el?.selectionEnd
  fn()
  const replacement = $('#' + id)
  if (replacement) {
    replacement.focus({ preventScroll: true })
    if (start !== null && start !== undefined) replacement.setSelectionRange(start, end)
  }
}
async function handle(action, id, el) {
  if(action==='evaluate')return go('evaluation',id)
  if(action==='maintain')return go('evaluation','maintain',id)
  if(action.startsWith('ev-'))return evaluationAction(action,id)
  const x = get(id),
    a = el.dataset.agent
  switch (action) {
    case 'reload':
      location.reload()
      break
    case 'menu':
      document.body.classList.toggle('menu-open')
      break
    case 'theme':
      setTheme(
        id ||
          {
            system: matchMedia('(prefers-color-scheme: dark)').matches ? 'light' : 'dark',
            dark: 'light',
            light: 'dark',
          }[app.theme],
      )
      render()
      break
    case 'page':
      go(id)
      break
    case 'go-history':
      go('history')
      break
    case 'scope':
      Object.assign(app, { scope: id, expand: false, agent: '', status: '', source: '', folderScope: '' })
      filterUpdate()
      break
    case 'refresh':
      return withCleanDraft(async () => {
        await load('refresh')
        toast(`扫描完成，共 ${app.db.items.length} 份文件 · ${app.db.elapsed} 秒`)
      })
    case 'recheck':
      return withCleanDraft(async () => {
        const previous = x ? findings(x).length : null
        await load('refresh')
        if (id && get(id)) {
          openDetail(id,'health')
          const count = findings(get(id)).length
          toast(count ? '已重新体检，当前有 '+count+' 项发现' : previous ? '复查完成，之前的问题已排除' : '本地检查未见异常')
        } else {
          toast(id ? '原入口已移走，请核对最新清单。' : '体检完成，已更新本地结果。')
        }
      })
    case 'health-reset':
      resetFilter()
      renderMain()
      break
    case 'health-filter':
      app.healthFilter=id
      filterUpdate()
      break
    case 'agent':
      app.scope = 'user'
      app.source = ''
      app.folderScope = ''
      app.agent = app.agent === id ? '' : id
      filterUpdate()
      break
    case 'analytics':
      app.analyticsAgent = id
      renderMain()
      break
    case 'life-refresh':
      return loadEvidence()
    case 'life-expand':
      if (!app.lifeExpanded.delete(id)) app.lifeExpanded.add(id)
      renderMain()
      $('.life-stack[data-id="' + CSS.escape(id) + '"]')?.focus({preventScroll: true})
      break
    case 'life-filter':
      app.lifeFilter = id
      filterUpdate()
      break
    case 'life-report':
      return go('evaluation', 'report', id)
    case 'life-references':
      return openDetail(id, 'info', true)
    case 'life-intent':
    case 'life-later': {
      const undo = el.dataset.intent === 'undo'
      const value = action === 'life-later'
        ? { later: !(meta(x).laterUntil > today()) }
        : undo ? { undoIntent: true } : { intent: el.dataset.intent, rememberIntent: true }
      await patch('annotate', { id, value })
      if (panel.open && app.panelTab === 'info') panelRender()
      toast(action === 'life-later'
        ? value.later ? '已推迟到 ' + meta(x).laterUntil + '，可在「稍后再看」恢复' : '已恢复查看'
        : undo ? '已撤销上次标记' : '已更新使用计划，文件和开关保持原样')
      break
    }
    case 'issue-filter':
      app.issueFilter = id
      renderMain()
      break
    case 'filters':
      app.filters = !app.filters
      renderMain()
      break
    case 'reset-filter':
      resetFilter()
      renderMain()
      break
    case 'clear-query':
      if (id === 'editorQuery') {
        app.editorQuery = ''
        syncEditor()
      } else {
        app.q = ''
        filterUpdate()
      }
      $('#' + id)?.focus()
      break
    case 'sort':
      app.order = app.sort === id ? -app.order : 1
      app.sort = id
      filterUpdate()
      break
    case 'reverse':
      app.order = -app.order
      filterUpdate()
      break
    case 'more':
      app.limit += 100
      renderMain()
      break
    case 'expand':
      app.expand = !app.expand
      renderMain()
      break
    case 'lark-manage':
      showModal(larkDialog(id))
      break
    case 'set-lark': {
      let changes = 0
      const docs = new Set(larkDocs(a))
      for (const item of writable(a).filter(isLark)) {
        const keep = id === 'on' || (id === 'doc' && docs.has(item))
        const was = current(item, a)
        const desired = keep ? (isOn(was) ? was : enabledMode(item, a)) : 'off'
        if (was !== desired) {
          stage(item, a, desired)
          changes++
        }
      }
      closeModal()
      renderMain()
      toast(changes ? '已调整 ' + changes + ' 个飞书开关，预览后再应用' : '这些开关已是所选状态')
      break
    }
    case 'detail':
      openDetail(id)
      break
    case 'health-detail':
      openDetail(id,'health')
      break
    case 'source-line':
      app.focusLine=Number(id)
      app.panelTab='raw'
      panelRender(false)
      break
    case 'panel-tab':
      app.focusLine=null
      app.panelTab = id
      panelRender(false)
      break
    case 'close-panel':
      closePanel()
      break
    case 'explain':
      showModal(explainDialog())
      break
    case 'reveal':
      await api('reveal', { id })
      break
    case 'copy':
      await copyText(id)
      break
    case 'compare': {
      const b = el.dataset.other
      const data = await api('compare', { a: id, b })
      showModal(diffDialog(x, get(b), data), 'compare')
      break
    }
    case 'star': {
      const favorite = !meta(x).favorite
      await patch('annotate', { id, value: { favorite } })
      if (panel.open && app.panelTab !== 'edit') panelRender()
      else if (panel.open) $('.drawer-title .iconbtn')?.classList.toggle('starred', favorite)
      toast(favorite ? '已加入我的收藏' : '已取消收藏')
      break
    }
    case 'toggle':
      toggle(x, a)
      renderMain()
      break
    case 'dismiss':
      await patch('dismiss', { key: id })
      toast('已忽略这条检查，可在本页底部恢复')
      break
    case 'reset-dismissed':
      await patch('dismiss', { key: '', clear: true })
      toast('已恢复检查结果')
      break
    case 'discard':
      app.pending.clear()
      app.sceneLabel = ''
      renderMain()
      panelRender()
      break
    case 'preview':
      await preparePreview()
      break
    case 'apply':
      await applyChanges()
      break
    case 'continue': {
      const fn = continuation
      closeModal()
      app.pending.clear()
      app.sceneLabel = ''
      renderMain()
      await fn?.()
      break
    }
    case 'close-modal':
      closeModal()
      break
    case 'edit-scene':
      sceneStart(id)
      break
    case 'prune-scene': {
      const targets = app.sceneDraft.targets
      for (const a of Object.keys(targets)) {
        const list = writable(a)
        if (!list.length) delete targets[a]
        else targets[a] = targets[a].filter((id) => list.some((x) => x.id === id))
      }
      syncEditor()
      break
    }
    case 'select-scene':
      selectSceneRows(id)
      break
    case 'save-scene': {
      const { id: ident, name, targets } = app.sceneDraft
      await patch('scene', { id: ident, name, targets })
      closeModal()
      toast('已保存场景，平台配置未改变')
      break
    }
    case 'delete-scene': {
      const s = findScene(id)
      showModal(
        basicDialog(
          '删除场景',
          '删除「' + s.name + '」的清单？平台配置和技能文件保持原样。',
          btn('删除场景', null, 'confirm-delete', id, 'danger'),
        ),
      )
      break
    }
    case 'confirm-delete':
      await patch('scene', { id, delete: true })
      closeModal()
      toast('场景已删除')
      break
    case 'load-scene':
      return withCleanDraft(async () => {
        const s = findScene(id),
          { changes, missing } = sceneChanges(s)
        if (missing.length) throw Error('部分技能已移动或不可管理，请先编辑场景。')
        for (const c of changes) stage(get(c.id), c.agent, c.state)
        app.sceneLabel = s.name
        renderMain()
        await preparePreview()
      })
    case 'undo': {
      const record = app.db.history.find((r) => r.id === id)
      return withCleanDraft(() => {
        showModal(
          basicDialog(
            '撤销这次变更',
            '恢复 ' +
              record.agents.map(platform).join('、') +
              ' 的原配置，共 ' +
              record.count +
              ' 项。应用后若配置已发生变化，将中止恢复。',
            btn('确认撤销', 'Undo2', 'confirm-undo', id, 'primary'),
          ),
        )
      })
    }
    case 'confirm-undo':
      await load('undo', { revision: app.db.revision, id, confirm: true })
      showModal(
        basicDialog(
          '配置已恢复',
          app.db.demo ? '已恢复演示库中的原配置。' : '请重启受影响的客户端或重新加载技能，让原配置生效。',
          '',
          '完成',
        ),
      )
      break
    case 'add-project':
      addFolder($('#folder').value)
      break
    case 'folder-picker': {
      const data = await api('choose-folder')
      if (data.path) addFolder(data.path)
      break
    }
    case 'remove-project':
      editSettings().projects.splice(Number(id), 1)
      renderMain()
      break
    case 'reset-settings':
      app.projectDraft = null
      app.folder = ''
      renderMain()
      break
    case 'save-settings':
      return withCleanDraft(async () => {
        if (app.folder?.trim()) addFolder(app.folder)
        await load('settings', editSettings())
        toast('已保存设置并重新扫描')
      })
  }
}

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-do]')
  if (el) {
    e.preventDefault()
    if (!el.disabled) run(() => handle(el.dataset.do, el.dataset.id, el))
    return
  }
  if (e.target.closest('input,button,a,select,textarea,label,summary')) return
  const row = e.target.closest('[data-open]')
  if (row && !window.getSelection()?.toString()) openDetail(row.dataset.open)
})
document.addEventListener('change', (e) => {
  const el = e.target
  if (el.id === 'lifeCategory' || el.id === 'lifeScope') {
    app[el.id] = el.value
    filterUpdate()
  }
  if (el.id === 'healthScope' || el.id === 'healthCategory') {
    app[el.id]=el.value
    app.healthFilter='all'
    filterUpdate()
  }
  if (el.id === 'agentFilter') {
    app.agent = el.value
    filterUpdate()
  }
  if (el.id === 'stateFilter') {
    app.status = el.value
    filterUpdate()
  }
  if (el.id === 'detail-file') {
    openDetail(el.value,app.panelTab==='health'?'health':'info')
  }
  if (el.id === 'sourceFilter') {
    app.source = el.value
    filterUpdate()
  }
  if (el.id === 'folderFilter') {
    app.folderScope = el.value
    filterUpdate()
  }
  if (el.id === 'sortFilter') {
    app.sort = el.value
    app.order = 1
    filterUpdate()
  }
  if (el.id === 'diff-other')
    run(async () => {
      const a = el.dataset.id,
        b = el.value
      showModal(diffDialog(get(a), get(b), await api('compare', { a, b })), 'compare')
    })
  if (el.dataset.setting) {
    editSettings()[el.dataset.setting] = el.checked
    renderMain()
  }
  if (el.dataset.mode) {
    stage(get(el.dataset.id), el.dataset.mode, el.value)
    renderMain()
    panelRender()
  }
  if (el.name === 'agent' && app.dialog === 'scene-editor') {
    const s = app.sceneDraft.targets
    if (el.checked)
      s[el.value] = writable(el.value)
        .filter((x) => isOn(states(x)[el.value].state))
        .map((x) => x.id)
    else delete s[el.value]
    syncEditor()
  }
  if (el.dataset.sceneAgent) {
    const s = app.sceneDraft.targets,
      a = el.dataset.sceneAgent
    const wasEmpty = !s[a].length
    s[a] = el.checked ? [...s[a], el.value] : s[a].filter((k) => k !== el.value)
    if (wasEmpty !== !s[a].length) syncEditor()
    else $('#sceneTotal').textContent = sceneTotal()
  }
})
function onText(el) {
  if (el.id === 'query' && app.q !== el.value) {
    app.q = el.value
    inputRender('query', filterUpdate)
  }
  if (el.id === 'sceneName') app.sceneDraft.name = el.value
  if (el.id === 'editorQuery' && app.editorQuery !== el.value) {
    app.editorQuery = el.value
    inputRender('editorQuery', syncEditor)
    if ($('#sceneChoices')) $('#sceneChoices').scrollTop = 0
  }
  if (el.id === 'folder') app.folder = el.value
}
document.addEventListener('input', (e) => {
  if (!e.isComposing) onText(e.target)
})
document.addEventListener('compositionend', (e) => onText(e.target))
document.addEventListener('submit', (e) => {
  e.preventDefault()
  if (e.target.id === 'edit-meta') {
    run(async () => {
      const form = e.target
      await patch('annotate', { id: form.dataset.id, value: Object.fromEntries(new FormData(form)) })
      app.panelTab = 'info'
      panelRender(false)
      toast('标记已保存到本机')
    })
  }
})
document.addEventListener('keydown', (e) => {
  if (e.isComposing) return
  if (modal.open) return
  if (!panel.open && document.body.classList.contains('menu-open') && e.key === 'Escape') {
    document.body.classList.remove('menu-open')
    return
  }
  if (e.target.id === 'folder' && e.key === 'Enter') {
    e.preventDefault()
    run(() => addFolder(e.target.value))
    return
  }
  if (panel.open || e.target.closest('input,textarea,select,[contenteditable]')) return
  if (e.key === '/' || (e.key === 'k' && (e.metaKey || e.ctrlKey))) {
    e.preventDefault()
    if (!$('#query')) go('library')
    $('#query').focus()
  }
})
for (const node of [panel, modal]) {
  const exit = node === panel ? closePanel : closeModal
  node.addEventListener('cancel', (e) => {
    e.preventDefault()
    if (!busy) exit()
  })
  node.addEventListener('click', (e) => {
    if (busy || e.target !== node) return
    const rect = node.getBoundingClientRect()
    if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom)
      exit()
  })
}
window.addEventListener('beforeunload', (e) => {
  if (app.pending.size || hasCopyEdits()) {
    e.preventDefault()
    e.returnValue = true
  }
})
channel?.addEventListener('message', async e => {
  if (e.data === 'evaluation' && app.db && (evidencePage() || app.panelTab === 'info' && panel.open))
    return loadEvidence()
  if (e.data!=='changed' || !app.db) return
  // Never throw away a draft if the user is working in the other window.
  const dirty=()=>busy || modal.open || panel.open || app.pending.size || app.projectDraft
  if (dirty()) return toast('快捷面板已更新。请保留当前草稿，完成后重新扫描。')
  try {
    const latest=await api('library')
    if (!dirty()) { installSnapshot(latest); render() }
  } catch (error) { toast(error.message, true) }
})
async function start() {
  try {
    const [page,skill,agent] = location.hash.slice(1).split('/')
    app.page = Object.hasOwn(pages, page) ? page : 'library'
    if (page === 'usage' && platforms.includes(agent)) app.analyticsAgent = agent
    installSnapshot(await api('library'))
    if (app.page==='evaluation') {
      enterEvaluation(skill,agent)
      if(skill)history.replaceState({},'','#evaluation')
    }
    const linked = page==='health' && get(skill)?.kind==='skill'
    if (linked && platforms.includes(agent) && states(get(skill))[agent]) app.agent=agent
    render()
    $('#startup').hidden = true
    $('.layout').hidden = false
    if ((page === 'health' || evidencePage()) && (skill || agent)) {
      history.replaceState({}, '', '#' + page)
      if (skill) openLinkedSkill(skill)
    }
  } catch (e) {
    $('#startup').innerHTML =
      `<img src="/mark.svg" width="46" height="46" alt=""><b>无法打开技能库</b><span>${h(e.message)}</span>${btn('重新载入', 'RefreshCw', 'reload', null, 'primary')}`
  }
}
start()

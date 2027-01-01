import { api, channel } from './transport.js'
import { app, get, platform, platforms, install, personal, states, enabledMode, description,
  meta, title, isLark, isOn, queryMatches, recipes, sceneChanges, shortPath, stateNames, writable, evidenceFor } from './library.js'
import { h, ico, logo, tile, action } from './ui.js'
import { healthRows, platformNotes, scanned, checkLabel, diagnosis, enablingWarnings } from './health.js'

// The panel and library use the same server and confirmation tokens. Only non-sensitive
// layout metrics (never file paths, CLI output, or arbitrary commands) cross the native bridge.
const root = document.documentElement
const bridge = window.webkit?.messageHandlers?.shelfPanel
if (bridge) root.dataset.native = '1'
const page = document.getElementById('page')
const foot = document.querySelector('footer')
const demo = root.dataset.scope === 'sample'
const library = demo ? '/demo' : '/'
let agent = 'codex', project = '', screen = 'home', busy = false, draft = null, lastReport = null
let q = '', mode = 'basic', limit = 32, contextChosen = false, focusOnOpen = false, reopened = false
let version = 0, lastChange = '', syncing = false
let allHealth = false, healthLimit = 24
let evaluation=null, evalTimer, evalSerial=0, canStop=false, hiddenResult=''
const evaluating=()=>['running','stopping'].includes(evaluation?.state)
const db = () => app.db
const status = x => states(x)[agent]
const users = () => personal().filter(status)
const active = () => users().filter(x => isOn(status(x).state))
const temp = () => db()?.temporary?.[agent]
const isAdded = x => temp()?.members.some(m => m.added && m.id === x.id)
const memberLabel = m => get(m.id) ? title(get(m.id)) : m.name
const reportItem = x => lastReport?.items.find(i => i.id === x.id)
const changesFor = changes => ({ revision: db().revision, changes })
const btn = (go, text, kind = '', id = null, glyph = '') =>
  `<button class="btn ${kind}"${action(go, id)}>${glyph ? ico(glyph, 16) : ''}${h(text)}</button>`
const slim = (go, text, id = null) => `<button class="text"${action(go, id)}>${h(text)}</button>`
const link = (path, text, symbol) => `<a href="${path}" target="_blank">${ico(symbol, 14)}${h(text)}</a>`
const pair = (go, text, back = 'home') =>
  `<div class="tools">${btn(back, '取消', 'narrow')}${btn(go, text, 'primary')}</div>`
const paragraph = text => `<p class="para">${h(text)}</p>`
const path = value => `<p class="path">${h(shortPath(value))}</p>`
const heading = (text, back = 'home') =>
  `<div class="head"><div class="cluster flex"><button class="back" aria-label="返回"${action(back)}>${ico('ArrowLeft',16)}</button>
   <h2 class="cut">${h(text)}</h2></div><span class="tiny ${demo?'warm':''}">${demo?'演示库':platform(agent)}</span></div>`
const notice = (text, go = '', kind = '', symbol = '') => {
  const el = go ? 'button' : 'div'
  return `<${el} class="notice ${kind}"${go ? action(go) : ''}>${ico(symbol || (kind === 'safe' ? 'CircleCheck' : 'CircleAlert'),16)}
    <span class="flex">${h(text)}</span>${go ? ico('ChevronRight',15) : ''}</${el}>`
}
const row = (go, id, top, detail, icon, selected = false) =>
  `<button class="row"${action(go,id)}>${icon}<span class="flex"><b class="cut">${h(top)}</b>
    <span class="sub">${h(detail)}</span></span>${ico(selected ? 'Check':'ChevronRight',16,selected?'mint':'muted')}</button>`
const countText = n => n + ' 项'
function footer() {
  foot.hidden = !db() || busy
  if (foot.hidden) return
  const canJump = root.dataset.live === '1'
  const label = demo ? '演示库 · 回本机' : '试演示'
  const swap = canJump ? `<a class="${demo?'demo':''}" data-do="swap" href="${demo?'/island':'/demo/island'}">${ico('FlaskConical',14)}${label}</a>` : '<span class="demo">隔离演示库</span>'
  foot.innerHTML = `<div class="cluster">${swap}<button data-do="refresh" title="重新扫描" aria-label="重新扫描">${ico('RefreshCw',14)}</button></div>
    <div class="cluster"><button data-do="history">${ico('History',14)}记录</button>${link(library, '完整技能库', 'ArrowUpRight')}</div>`
}
function sendSize() {
  if (!bridge) return
  const flag = temp() ? 'temporary' : lastReport?.items.some(i=>['other','different'].includes(i.status)) ? 'attention' : evaluating()?'evaluating':'normal'
  bridge.postMessage({height:Math.ceil(document.getElementById('body').getBoundingClientRect().height),
    count:db()?active().length:-1, flag, demo})
}
new ResizeObserver(sendSize).observe(document.getElementById('body'))
function show(name, contents) {
  screen = name
  page.innerHTML = contents
  page.scrollTop = 0
  footer()
  sendSize()
}
function setSnapshot(data) {
  if(!db() && !demo) agent = platforms.find(a=>data.temporary[a]) || agent
  if (lastReport?.revision !== data.revision) lastReport = null
  install(data)
  if (!contextChosen && demo)
    project = projects().find(p => p.endsWith('/Workbench')) || ''
}
function projects() {
  return [...new Set(db().items.flatMap(x => x.entries
    .filter(e => e.scope === 'project' && e.project && e.agents.includes('codex')).map(e => e.project)))].sort()
}
function scenes() {
  return [...db().scenes.filter(s => s.targets[agent]).map(s => ({...s,targets:{[agent]:s.targets[agent]}})),
    ...recipes(agent).filter(s => s.id !== 'starter0' || s.targets[agent].length === 2)]
}
function sceneName() {
  if (!writable(agent).length) return '个人技能'
  return scenes().find(s => {
    const preview = sceneChanges(s)
    return !preview.missing.length && !preview.changes.length
  })?.name || '自定义组合'
}
function home(search = false) {
  draft = null
  if (!search) { q = ''; mode = 'basic'; limit = 32 }
  const label = sceneName()
  const scope = demo ? '演示库' : (db().readOnly ? '只读' : '个人')
  show('home', `<div class="head">
    <button class="cluster flex" data-do="scenes" aria-label="切换场景"><h1 class="cut">${h(label)}</h1>${ico('ChevronDown',15,'muted')}</button>
    <button class="agent cluster" data-do="context" aria-label="平台与核对范围">${logo(agent,16)}${platform(agent)} · ${scope}${ico('ChevronDown',13)}</button></div>
    <label class="search">${ico('Search',16)}<input type="search" id="query" autocomplete="off" spellcheck="false"
    placeholder="${mode==='temp'?'搜索待临时启用的技能':'搜索名称、用途或路径'}" aria-label="搜索技能" value="${h(q)}"><kbd>⌘ K</kbd></label>
    <div id="list"></div>`)
  renderList()
  if (focusOnOpen) focusSearch()
}
function focusSearch() {
  const field = document.getElementById('query')
  if (field) { field.focus(); field.select(); focusOnOpen = false }
}
function entry(x) {
  const s = status(x), enabled = isOn(s.state), temporary = isAdded(x)
  const canEdit = s.writable && !db().readOnly
  const result = reportItem(x)
  const other = result?.others.length
  const badge = temporary ? '临时启用' : other ? '另有 ' + other + ' 个启用入口' :
    s.state === 'manual' || s.state === 'name-only' || !s.writable ? stateNames[s.state] : ''
  const display = title(x)
  const secondary = badge || (display === x.name ? description(x) : x.name)
  const modeButton = mode === 'temp' ? slim('start','临时启用',x.id) : temporary ? slim('end','临时') :
    canEdit ? `<button class="toggle" role="switch" aria-checked="${enabled}" aria-label="${h((enabled?'关闭':'启用')+display)}"${action('toggle',x.id)}></button>` :
      `<span class="tiny">${h(stateNames[s.state])}</span>`
  return `<div class="row"><button class="lead" ${action('item',x.id)}>${tile(x)}
    <span class="flex"><b class="cut">${h(display)}</b><span class="sub cut ${other?'warm':''}">${h(secondary)}</span></span></button>${modeButton}</div>`
}
function quickActions() {
  const group = temp()
  if (group) {
    const [main,...deps] = group.members.filter(m=>m.added)
    const label = main ? memberLabel(main) + (deps.length ? '等 '+(deps.length+1)+' 项' : '') : '需核对'
    return notice(label+'　结束临时使用', 'end','safe','CircleOff')
  }
  if (db().readOnly) return notice('当前为只读模式，个人设置不会改变。','','plain','Info')
  const available = writable(agent).filter(x=>status(x).state==='off')
  if (!available.length) return ''
  const docs = available.find(x=>x.name==='lark-doc')
  return docs ? `<div class="tools">${btn('start','临时使用飞书文档','',docs.id,'Plus')}${btn('temporary','其他','narrow')}</div>`
              : btn('temporary','临时启用技能','',null,'Plus')
}
function verifyLine() {
  const area = agent === 'codex' && project ? project.split('/').pop() : '个人范围'
  if (!lastReport) return notice('核对客户端清单 · '+area,'verify','plain','ShieldCheck')
  if (!lastReport.items.length) return notice('没有可核对的个人入口','report','plain','Info')
  const issues = lastReport.items.filter(i=>i.status!=='match')
  const extras = lastReport.items.filter(i=>i.others.length)
  const message = issues.some(i=>i.status==='other') ? '个人版已关，仍有同名技能可用'
    : issues.length || lastReport.errors ? '清单待核对 · '+(issues.length+lastReport.errors)+' 项'
    : '个人清单已核对 · '+countText(lastReport.items.length)+(extras.length?'，另有同名入口':'')
  return notice(message,'report',issues.length || lastReport.errors || extras.length ? '' : 'safe','ShieldCheck')
}
function healthLine() {
  const count=healthRows('user',agent,true).filter(r=>r.issues.length).length
  const problem=count>0 || platformNotes(agent).length>0
  const detail=count?' · '+count:problem?' · 待查':''
  const button=`<button class="${problem?'needs-check':''}" data-do="health" aria-label="Skill 体检${detail}">${ico('ScanSearch',15)}体检${detail}</button>`
  const queue=link(library+'#lifecycle','维护清单','ClipboardList')
  const compare=db().readOnly?'':link(library+'#evaluation','Codex 评测','FlaskConical')
  return `<div class="ev-quick">${button}${queue}${compare}</div>`
}
function activityLink(x) {
  const entry=evidenceFor(x,agent)
  let detail='暂无可核对的记录'
  if (db().coverage?.[agent]?.status==='disabled') detail='本机统计已关闭'
  else if (entry?.type==='invoked') detail='按名称调用 '+entry.count+' 次'
  else if (entry?.bodyTurns!=null && entry?.referenceTurns!=null)
    detail='正文 '+entry.bodyTurns+' 轮 · 资料 '+entry.referenceTurns+' 轮'
  else if (entry?.count) detail='读取 '+entry.count+' 轮'
  return `<a class="row usage-link" href="${library}#usage/${x.id}/${agent}" target="_blank">
    ${ico('ChartNoAxesColumn',16)}<span class="flex">使用分析</span><span class="sub">${h(detail)}</span>${ico('ArrowUpRight',14)}</a>`
}
function assessmentLink(x) {
  return x?.valid && !db().readOnly ? `<div class="ev-open">${link(library+'#evaluation/'+x.id,'用 Codex 对照评测','FlaskConical')}
    ${link(library+'#evaluation/maintain/'+x.id,'维护这份技能','Copy')}</div>`:''
}
function evalProgress() {
  if(!evaluation || db()?.readOnly || hiddenResult===evaluation.id)return ''
  const r=evaluation
  const title=evaluating()?(r.state==='stopping'?'正在停止':r.step):r.state==='completed'?
    (r.kind==='pair'?'查看原版与副本':r.kind==='proposal'?'查看修订稿':'查看对照结果'):
    '查看未完成的任务'+(r.remaining?' · '+r.remaining+' 项未发送':'')
  const cancel=!evaluating()?slim('hide-eval','收起',r.id):
    canStop && r.state!=='stopping'?slim('stop-eval','停止',r.id):''
  return `<div class="ev-task"><div class="cluster"><b class="cut flex">${h(r.skill)} · 完成 ${r.done} / ${r.tasks}</b>${cancel}</div>
    ${link(library+'#evaluation/report/'+r.id,title,'ArrowUpRight')}</div>`
}
async function evalSync(){
  if(!db() || demo || db().readOnly)return
  const seq=++evalSerial
  clearTimeout(evalTimer)
  try {
    const data=await api('eval-status')
    if(seq!==evalSerial)return
    evaluation=data.latest
    canStop=data.canStop
    if(evaluating())hiddenResult=''
    const host=document.getElementById('eval-progress')
    if(host)host.innerHTML=evalProgress()
    sendSize()
  } catch { /* Opening the panel or the full report will check again. */ }
  if(evaluating())evalTimer=setTimeout(evalSync,1800)
}
async function stopEvaluation(id) {
  if(id!==evaluation?.id || !canStop)return
  ++evalSerial
  evaluation=await api('eval-stop',{id})
  channel?.postMessage('evaluation')
  home()
  await evalSync()
}
function healthPage(updated='') {
  const rows=healthRows('user',agent,!allHealth)
  const flagged=rows.filter(r=>r.issues.length)
  const n=flagged.filter(r=>r.level==='problem').length
  const notes=platformNotes(agent)
  const visible=allHealth?rows:flagged
  const attention=flagged.length||notes.length
  const summary=flagged.length?[n && n+' 份需处理',flagged.length>n && (flagged.length-n)+' 份待核对'].filter(Boolean).join('，'):
    notes.length?'平台状态待核对':!rows.length?'此范围没有可检查的入口':'本地检查未见异常'
  const label=allHealth?'个人范围 · '+rows.length+' 份':'个人已启用 '+active().length+' 项'
  const filter=(id,text,on)=>`<button aria-pressed="${on}"${action('health-filter',id)}>${text}</button>`
  const entries=visible.slice(0,healthLimit).map(r=>{
    const tag=r.item&&!isOn(status(r.item).state)?stateNames[status(r.item).state]+' · ':''
    return row('diagnosis',r.id,r.name,tag+checkLabel(r,agent),r.item?tile(r.item):ico('TriangleAlert',18,'warm'))
  })
  show('health',heading('Skill 体检')+
    `<div class="check-toggle">${filter('current','当前需留意',!allHealth)}${filter('all','全部个人',allHealth)}</div>
    <div class="health-result ${attention?'review':''}"><b>${ico(attention?'CircleAlert':'CircleCheck',19)}${h(summary)}</b>
    <span class="sub">${h(platform(agent))} · ${h(label)} · ${h(updated || scanned())}</span></div>`+
    notes.map(t=>notice(t)).join('')+
    (entries.length?`<div class="card">${entries.join('')}</div>`:'')+
    (visible.length>healthLimit?btn('health-more','继续显示'):'')+
    paragraph(allHealth?'含当前平台已关闭的技能。只核对已声明的依赖，不执行脚本或验证账号。':'仅提示启用、受限或无法读取的入口。已关闭的技能可在「全部个人」查看。未测试模型效果。')+
    `<div class="check-actions">${btn('recheck','重新体检','',null,'RefreshCw')}${link(library+'#health','完整报告','ArrowUpRight')}</div>`)
}
function healthItem(id,updated='') {
  const hit=healthRows('user',agent).find(r=>r.id===id)
  if(!hit) return healthPage()
  const x=hit.item
  const dependency=hit.issues.find(i=>i.code==='dependency-off' && i.related)
  const dep=dependency && get(dependency.related)
  const canEnable=dep && status(dep)?.state==='off' && status(dep).writable && !db().readOnly
  show('diagnosis',heading(hit.name,'health-return')+
    `<span class="tiny">${h(hit.status)} · ${h(updated || scanned())}</span>`+
    diagnosis(x,hit.issues,true,agent)+
    (x?`<details><summary>入口文件</summary>${path(x.path)}</details>`:'')+
    (canEnable?btn('toggle','预览启用依赖 · '+title(dep),'primary',dep.id):'')+
    assessmentLink(x)+
    `<div class="check-actions">${btn('recheck','重新体检','',x?.id,'RefreshCw')}${link(library+'#health'+(x?'/'+x.id+'/'+agent:''),x?'查看原文与详情':'完整报告','ArrowUpRight')}</div>`)
}
async function recheck(id) {
  const expected=version
  progress('正在核对技能文件和依赖…')
  setSnapshot(await api('refresh'))
  if(expected!==version) return home()
  if(id && get(id)) return healthItem(id,'刚刚重新体检')
  healthPage(id?'原入口已移走':'刚刚重新体检')
}
function renderList() {
  const container = document.getElementById('list')
  const all = users(), on = active()
  const query = q.trim()
  let rows = mode==='temp' ? writable(agent).filter(x=>status(x).state==='off') :
    mode==='active' ? on : !query && mode==='basic' ? on.filter(x=>!isAdded(x)) : all
  if (query) rows = rows.filter(x => queryMatches(x,q))
  function rank(x) {
    if (query && [title(x),x.name].some(v=>v.toLowerCase()===query.toLowerCase())) return -10
    if (meta(x).favorite) return -5
    if (x.name==='product-prd') return -3
    if (x.name==='model-eval') return -2
    if (isLark(x)) return 2
    return isOn(status(x).state) ? 0 : 1
  }
  rows = rows.slice().sort((a,b)=>rank(a)-rank(b)||title(a).localeCompare(title(b),'zh'))
  const basic = mode==='basic' && !query
  const shown = rows.slice(0, basic ? 3 : limit)
  const caption = basic ? '个人已启用 '+on.length+' / '+all.length : (query ? '找到 ' : mode==='temp' ? '可临时启用 ' : mode==='active'?'已启用 ':'全部个人技能 ')+countText(rows.length)
  const expand = basic ? slim('all','全部技能') : slim('home','返回')
  const extra = !basic && shown.length<rows.length ? btn('more','继续显示') : ''
  const empty = query ? '没有匹配项，试试其他名称或用途。' : !all.length ? '没有找到个人技能。' :
      mode==='temp' ? '没有待临时启用的技能。' : temp() ? '当前只启用了临时项。' : '个人技能已关闭，可从全部技能中启用。'
  const more = basic && rows.length>shown.length ? `<button class="row muted" data-do="active"><span>其余 ${rows.length-shown.length} 项已启用</span>${ico('ChevronRight',15)}</button>` : ''
  const analysis=basic?link(library+'#usage//'+agent,'使用分析','ChartNoAxesColumn'):''
  container.innerHTML=`<div class="label"><span>${caption}</span><div class="cluster">${analysis}${expand}</div></div>
    ${basic?'<div id="eval-progress">'+evalProgress()+'</div>':''}
    <div class="card">${shown.map(entry).join('') || `<p class="empty">${empty}</p>`}${more}</div>${extra}
    ${basic ? quickActions()+healthLine()+verifyLine() : ''}`
  sendSize()
}
function describe(x) {
  const s = status(x), result = reportItem(x)
  const switchable = s.writable && !db().readOnly
  const methods = isAdded(x) ? btn('end','结束临时使用','primary') : !switchable ? '' :
    `<div class="tools">${!isOn(s.state)&&!temp() ? btn('start','临时启用','',x.id) : ''}
     ${btn('toggle',isOn(s.state)?'关闭个人版':'启用个人版','primary',x.id)}</div>`
  const peers = db().items.filter(i=>i.name===x.name && i.id!==x.id && states(i)[agent])
  const pending = peers.filter(i=>i.scope==='project')
  show('item',heading(title(x),'return')+
    `<span class="tiny">${h(x.name)} · ${stateNames[s.state]}</span>`+paragraph(description(x))+
    `<div class="card"><div class="block">个人文件${path(x.path)}</div>
    ${result ? otherPaths(result) : pending.length ? `<div class="block">已发现同名项目文件 · 待核对${pending.map(i=>path(i.path)).join('')}</div>`:''}
    ${activityLink(x)}</div>`+
    paragraph(s.reason)+methods+
    assessmentLink(x)+
    `<button class="notice plain"${action('diagnosis',x.id)}>${ico('ScanSearch',16)}<span class="flex">查看这份技能的体检结果</span>${ico('ChevronRight',15)}</button>`+
    notice('查看客户端实际列出的入口','verify','plain','ShieldCheck'))
}
function context() {
  const agents = platforms.map(a=>row('agent',a,platform(a),
    countText(personal().filter(x=>isOn(states(x)[a]?.state)).length)+'个人技能已启用'+(db().temporary[a]?' · 有临时项':''),logo(a,22),a===agent)).join('')
  let folders=''
  if(agent==='codex') {
    const paths=projects()
    if(project && !paths.includes(project)) paths.unshift(project)
    folders=`<div class="label"><span>Codex 清单核对范围</span>${db().native?slim('choose','选文件夹'):''}</div>
      <div class="card">${row('project','', '个人目录','不指定工作项目',ico('Folder',18),!project)}
      ${paths.map(p=>row('project',p,p.split('/').pop(),shortPath(p),ico('FolderOpen',18),p===project)).join('')}</div>`
  }
  show('context', heading('平台与范围') + paragraph('开关会修改该平台的个人设置。选择项目只改变清单核对范围。')+
    `<div class="card">${agents}</div>`+folders)
}
function chooseScene() {
  const current = sceneName()
  const rows = scenes().map(s=>row('scene',s.id,s.name,'保留 '+countText(s.targets[agent].length)+' · '+platform(agent),ico(s.icon||'Layers3',18),current===s.name))
  show('scenes',heading('切换场景')+paragraph('仅调整 '+platform(agent)+' 的可管理个人技能，其他客户端保持原样。')+
    (temp()?notice('当前临时技能及相关依赖会保留。','','safe'):'')+
    (rows.length ? `<div class="card">${rows.join('')}</div>`:paragraph('此平台还没有可用的场景。'))+
    `<div class="tools">${link(library+'#scenes','管理或新建场景','ArrowUpRight')}</div>`)
}

function changeList(changes, reverse=false) {
  return `<div class="card changes">${changes.map(c=>{
    const x = get(c.id)
    const before = reverse?c.after:c.before, after = reverse?c.before:c.after
    return `<div class="row"><span class="flex"><b class="cut">${h(x?title(x):c.name)}</b>
      <span class="sub cut">${h(x?x.name:platform(c.agent))}</span></span>
      <span class="tiny">${stateNames[before]} → <b class="${isOn(after)?'mint':'warm'}">${stateNames[after]}</b></span></div>`
  }).join('')}</div>`
}
async function preview(kind, id) {
  const group = temp()
  let operation, titleText, label = '应用', payload, retained = ''
  if (kind==='scene') {
    const scene=scenes().find(s=>s.id===id)
    if(!scene) throw Error('场景已变化，请重新扫描。')
    const {changes,missing}=sceneChanges(scene)
    if(missing.length) throw Error('场景缺少 '+missing.join('、')+'，请在完整技能库更新。')
    if(!changes.length) return show('scene',heading(scene.name)+notice('当前开关已符合此场景。','','safe')+btn('home','完成'))
    titleText = scene.name
    const keep = new Set([...scene.targets[agent], ...(group?.members.map(m=>m.id)||[])])
    const names = writable(agent).filter(x=>keep.has(x.id)).map(title)
    retained = paragraph('应用后保留 '+names.length+' 项可管理技能'+(names.length<=4?' · '+names.join('、'):''))
    payload=changesFor(changes)
    operation='preview'
  } else if (kind==='start' || kind==='finish') {
    const start=kind==='start'
    titleText=start?'临时启用':'结束临时使用'
    label=titleText
    operation=start?'temporary-start':'temporary-end'
    payload={agent,id:start?id:group.id,revision:db().revision}
  } else {
    const x=get(id)
    if(!x || !status(x).writable) throw Error('这个入口当前不可修改。')
    const s=status(x)
    const state=isOn(s.state)?'off':enabledMode(x,agent)
    label=state==='off'?'关闭':'启用'
    titleText=label+title(x)
    operation='preview'
    payload=changesFor([{id,agent,state}])
  }
  const expectedVersion=version
  const result = await api(operation,payload)
  if(expectedVersion!==version) return home()
  draft={kind,token:result.token,changes:result.changes}
  const changes=result.changes, off=changes.filter(x=>x.after==='off')
  const displayOrder=kind==='scene'?[...changes.filter(x=>x.after!=='off'),...off]:changes
  const healthWarning=enablingWarnings(changes)
  const configured = new Set(changes.map(c=>c.name))
  const duplicates=db().items.filter(x=>x.scope==='project' && states(x)[agent] && configured.has(x.name))
  const impact = result.impacts.map(w=>notice(w.users.join('、')+' 依赖 '+w.dependency+'，'+w.reason+'。')).join('')
  const problem = duplicates.length ? notice('扫描到 '+duplicates.length+' 个同名项目入口。'+(agent==='codex'?'本次只改个人版，项目版可能仍然可用。':'按名称切换可能同时影响项目版。')) : ''
  const deps = changes.flatMap(c=>get(c.id)?.requiredTools||[])
  const tools = [...new Set(deps)]
  const scope=demo?'只修改演示样本。':'影响 '+platform(agent)+' 的个人设置，不限当前项目。'
  const tempNote = kind==='start'?'只加开列出的技能。'+(demo?'':'退出应用后仍保持。')+'用完请点「结束临时使用」。':
    kind==='finish'?'仅恢复本次加开的项目，保留其间其他改动。':'应用前会备份原配置，可在记录中撤销。'
  show('preview',heading(titleText)+`<p class="summary">${platform(agent)} 个人 · 开启 ${changes.length-off.length} 项，关闭 ${off.length} 项</p>`+
    retained + problem + changeList(displayOrder) + impact + (healthWarning?notice(healthWarning):'') +
    (tools.length && kind==='start'?paragraph('需用 '+tools.join('、')+'，工具授权需另行核对。'):'')+
    `<details><summary>查看配置与影响路径</summary>${path(changes[0].file)}${changes.map(c=>path(c.path)).join('')}
      ${result.warnings.map(paragraph).join('')}</details>`+paragraph(scope+tempNote)+
    pair('apply',demo?'确认应用到演示库':kind==='finish'?'确认恢复本机设置':'在本机'+label))
}
function endTemporary() {
  const group=temp()
  if(!group) return home()
  const members=group.members.map(m=>`<div class="block">${h(memberLabel(m))}
    <span class="sub">${m.added?'本次加开，结束时关闭':'原先已启用，将保留'}</span></div>`)
  show('end',heading('临时使用')+`<div class="card">${members.join('')}</div>`+
    btn('finish','预览恢复','primary')+`<div class="tools">${btn('keep','保留当前设置，清除临时标记')}</div>`)
}
function history() {
  const latest=db().history.find(r=>r.canUndo)
  const group=temp()
  show('history',heading('变更记录')+(group?notice('管理本平台的临时使用','end','safe','CircleOff'):'')+
    (db().historyError?notice(db().historyError):'')+
    (latest?btn('undo','预览撤销最近一次 · '+countText(latest.count),'',null,'Undo2'):'')+
    (db().history.length ? `<div class="card">${db().history.slice(0,6).map(r=>`<div class="block">
      ${h(r.agents.map(platform).join('、'))} · ${countText(r.count)}<span class="sub">${h(r.time.slice(5,16).replace('T',' '))} · ${h(r.reason||'可撤销')}</span>
      <span class="sub cut">${h(r.details.map(x=>x.name).join('、'))}</span></div>`).join('')}</div>`:paragraph('还没有开关变更。'))+
    `<div class="tools">${link(library+'#history','完整变更记录','History')}</div>`)
}
function undoPreview() {
  const entry = db().history.find(r=>r.canUndo)
  if(!entry) return history()
  draft={kind:'undo',id:entry.id,changes:entry.details}
  show('undo',heading('撤销最近一次','history')+
    paragraph('将从备份恢复 '+entry.agents.map(platform).join('、')+' 的 '+countText(entry.count)+'更改。')+
    changeList(entry.details,true)+paragraph('外部已修改过配置时，恢复会停止。')+
    pair('apply',demo?'确认撤销演示变更':'确认撤销本机变更','history'))
}
function otherPaths(i) {
  return i.others.map(o=>`<div class="block"><span class="warm">${o.scope==='repo'?'项目版':'其他入口'}仍启用</span>${path(o.path)}</div>`).join('')
}
function evidence(i) {
  const hit=get(i.id)
  const observed = i.visible===null?'未能确认':agent==='claude'?(i.visible?'命令已列出':'命令未列出'):(i.visible?'已启用':'已关闭')
  const tone=i.status==='match'?'mint':'warm'
  return `<div class="block"><div class="head"><b class="cut">${h(hit?title(hit):i.name)}</b>
    <span class="tiny ${tone}">${observed}</span></div>
    <span class="sub">个人配置 · ${h(stateNames[i.configured])}${i.status==='different'?'，与清单不一致':''}</span>
    ${hit?path(hit.path):''}${otherPaths(i)}</div>`
}
function report() {
  const r=lastReport
  if(!r) return home()
  const important=r.items.filter(i=>i.status!=='match'||i.others.length)
  const rows=r.items.filter(i=>!important.includes(i))
  const count=rows.length+important.filter(i=>i.status==='match'||i.status==='other').length
  const when=r.checkedAt.slice(11,19)
  const others=r.items.filter(i=>i.status==='other')
  const summary=others.length ? '个人版已关，仍有 '+others.length+' 个同名技能可用' :
    r.items.length?'个人设置与清单相符 '+count+' / '+r.items.length+' 项':'没有可核对的个人入口'
  const where=r.project?'所选项目 · '+shortPath(r.project):'个人范围'
  show('report',heading('客户端核对')+
    (lastChange?notice(lastChange,'','safe'):'')+
    notice(summary,'',!important.length&&r.items.length&&!r.errors?'safe':'')+
    `<p class="para">${h(where)} · ${h(when)}</p>`+
    (r.errors?notice('客户端报告 '+r.errors+' 个读取问题，请核对来源。'):'')+
    (important.length ? `<div class="label">需留意 · 同名入口或状态差异</div><div class="card">${important.map(evidence).join('')}</div>`:'')+
    (rows.length?`<details><summary>查看相符的 ${rows.length} 项</summary><div class="card">${rows.map(evidence).join('')}</div></details>`:'')+
    paragraph(r.scope+' 已打开的会话可能需要重载。')+
    `<div class="tools">${btn('verify','重新核对')}${btn('home','完成','primary')}</div>`)
}
async function verify(note='') {
  lastChange=note
  lastReport=null
  progress((note?note+'　':'')+'正在核对 '+platform(agent)+'…')
  try {
    lastReport=await api('verify',{agent,project:agent==='codex'?project:'',revision:db().revision})
    report()
  } catch(e) {
    show('unverified', heading('客户端待核对')+(note?notice(note,'','safe'):'')+
      notice(e.message)+paragraph('这里显示个人设置。无法核对时，仍可在新会话中查看技能清单。')+
      `<div class="tools">${btn('refresh','刷新设置')}${btn('verify','重新核对')}</div>`)
  }
}
async function apply() {
  if(!draft) throw Error('预览已失效。请重新预览。')
  const plan=draft, undo=plan.kind==='undo'
  draft=null
  progress('正在保存并回读设置…')
  const result=await api(undo?'undo':'apply',{revision:db().revision,confirm:true,token:plan.token,id:plan.id})
  setSnapshot(result)
  const a=plan.changes[0]?.agent
  if(undo && a) agent=a
  const affected = new Set(plan.changes.map(x=>x.agent))
  const note = (demo?'演示库':'本机配置')+(undo?'已撤销上次变更':plan.kind==='start'?'已临时启用':plan.kind==='finish'?'已结束临时使用':'已保存')+
      (affected.size>1?'，这里只核对 '+platform(agent):'')
  await verify(note)
}
function progress(message) {
  show('busy', `<div class="busy" role="status"><i></i>${h(message)}</div>`)
}
async function run(work) {
  if(busy) return
  busy=true
  const start=version
  const indicator=setTimeout(()=>{if(screen!=='busy')progress('正在读取个人设置…')},320)
  try {
    await work()
  } catch(e) {
    draft=null
    show('error',heading('操作未完成')+notice(e.message)+
      (temp()?btn('end','查看临时记录'):'')+`<div class="tools">${btn('refresh','重新扫描','primary')}</div>`)
  } finally {
    clearTimeout(indicator)
    busy=false
    if(start!==version && ['preview','undo'].includes(screen)) home()
    footer()
    sendSize()
    if(reopened){reopened=false; openPanel(focusOnOpen)}
  }
}
async function load(method='sync'){
  const snapshot=await api(method)
  setSnapshot(snapshot)
  home()
  evalSync()
}
function openPanel(focus=false) {
  evalSync()
  focusOnOpen=focus
  if(busy) { reopened=true; return }
  if(!db()) return run(()=>load())
  if(screen!=='home') home()
  if(focus)focusSearch()
  // A fast click must not be swallowed while we check for edits in another window.
  if(syncing) return
  const previous=db().revision, oldTemp=temp()?.id
  syncing=true
  api('sync').then(data=>{
    if(busy || screen!=='home' || db().revision!==previous) return
    const typing=document.activeElement?.id==='query'
    setSnapshot(data)
    if(previous!==data.revision || oldTemp!==temp()?.id) {
      home(true)
      if(typing) document.getElementById('query').focus()
    }
  }).catch(e=>{
    if(!busy&&screen==='home')show('error',heading('暂时无法刷新')+notice(e.message)+btn('refresh','重新扫描'))
  }).finally(()=>{syncing=false})
}
function closePanel(){
  version++
  draft=null
  focusOnOpen=false
  if(!busy&&db())home()
}
window.skillShelfPanel={open:openPanel,close:closePanel,
  fit:limit=>{root.style.setProperty('--limit',Math.max(160,Math.round(limit))+'px');sendSize()}}
const handlers={
  'stop-eval':stopEvaluation,
  'hide-eval':id=>{if(!evaluating()){hiddenResult=id;home()}},
  home:()=>db()?home():load(), return:()=>home(true), more:()=>{limit+=48;renderList()},
  all:()=>{mode='all';renderList()},active:()=>{mode='active';renderList()},
  temporary:()=>{mode='temp';q='';home(true);focusSearch()},
  refresh:()=>load('refresh'), context, item:id=>describe(get(id)), scenes:chooseScene,
  health:()=>{allHealth=false;healthLimit=24;healthPage()},
  'health-filter':id=>{allHealth=id==='all';healthLimit=24;healthPage()},
  'health-more':()=>{healthLimit+=40;healthPage()},
  'health-return':healthPage,diagnosis:healthItem,recheck,
  scene:id=>preview('scene',id),start:id=>preview('start',id),toggle:id=>preview('toggle',id),
  agent:id=>{agent=id;lastReport=null;home()},
  project:id=>{project=id||'';contextChosen=true;lastReport=null;home()},
  choose:async()=>{
    const selected=await api('choose-folder')
    if(selected.path) handlers.project(selected.path)
  },
  end:endTemporary,finish:()=>preview('finish'),apply,history,undo:undoPreview,
  keep:()=>show('keep',heading('保留当前设置','end')+paragraph('临时项将变成普通启用项。只清除临时记录，不改动 Agent 配置。')+pair('confirm-keep','确认保留','end')),
  'confirm-keep':async()=>{
    setSnapshot(await api('temporary-keep',{agent,id:temp().id,revision:db().revision,confirm:true}))
    home()
  },
  verify:()=>verify(),report
}
document.addEventListener('click',e=>{
  const button=e.target.closest('button[data-do]')
  if(!button || button.disabled || busy) return
  const fn=handlers[button.dataset.do]
  if(fn) run(()=>fn(button.dataset.id))
})
document.addEventListener('input',e=>{
  if(e.target.id!=='query')return
  q=e.target.value
  limit=32
  renderList()
})
document.addEventListener('keydown',e=>{
  if(e.isComposing || busy)return
  if(((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k')||(e.key==='/'&&e.target.tagName!=='INPUT')){
    e.preventDefault()
    if(db()){if(screen!=='home')home();focusSearch()}
  }
  if(e.key==='Escape'&&!bridge&&db()){e.preventDefault();home()}
})
channel?.addEventListener('message',e=>{
  if(e.data==='evaluation')evalSync()
  if(e.data==='changed'&&screen==='home'&&!busy)run(()=>load())
})
run(()=>load('library'))

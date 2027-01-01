// The island and full report share the same saved-state evidence. A draft is never
// counted as a fix. Each physical skill is counted once, even if several agents see it.
import { app, allSkills, get, findings, states, platform, platforms, isOn, stateNames,
  title, queryMatches, shortPath, scopes } from './library.js'
import { h, n, btn, link, ico, action, badge, select, search, alert, tile, empty, pathLine } from './ui.js'

const categories = { entry: '入口与格式', resource: '脚本与资源', dependency: '技能依赖',
  tool: '所需命令', access: '权限与环境' }
const levels = { problem: '需处理', review: '待核对', clear: '未见异常' }
const scopeLabels = { user: '个人技能', project: '项目与开发副本', extra: '系统与插件', all: '全部来源' }
const missed = { link: '链接失效或超出扫描范围', read: '入口不可读或编码异常',
  size: '文件过大或类型不支持', manifest: '链接目录没有技能入口' }

export const scanned = () => app.db.scannedAt.slice(5,16).replace('T',' ')
export const limits = '只检查本地文件、声明的依赖和已知策略。未运行脚本，未验证账号授权或模型效果。'

function inScope(scope, area) {
  return area === 'all' || (area === 'project' ? ['source','project'].includes(scope)
    : area === 'extra' ? ['plugin','system','market'].includes(scope) : scope === area)
}
export function platformNotes(agent='') {
  const messages = new Map()
  for (const item of allSkills()) {
    if (item.scope !== 'user') continue
    for (const [a,s] of Object.entries(states(item))) {
      if ((!agent || a===agent) && s.configurationUnavailable) messages.set(a, s.reason)
    }
  }
  return [...messages].map(([a,reason])=>platform(a)+' · '+reason)
}
export function levelOf(issues) {
  return !issues.length ? 'clear' : issues.some(i=>i.level==='problem') ? 'problem' : 'review'
}
function rowStatus(item,agent) {
  const pairs=Object.entries(states(item)).filter(([a])=>!agent || a===agent)
  if (item.scope!=='user') return scopes[item.scope]+' · '+(pairs.map(([a])=>platform(a)).join(' / ')||'未绑定平台')
  return pairs.map(([a,s])=>platform(a)+' '+(stateNames[s.state]||'待核对')).join(' · ')
}
export function healthRows(area='user', agent='', current=false) {
  const rows=[]
  for (const item of allSkills()) {
    if (!inScope(item.scope,area)) continue
    const configured=states(item)
    if (agent && !configured[agent]) continue
    const active=Object.entries(configured).filter(([a,s])=>(!agent||a===agent) &&
      !s.configurationUnavailable && (isOn(s.state)||s.restriction||s.state==='broken'||s.state==='unknown')).map(([a])=>a)
    if (current && !active.length) continue
    const issues=findings(item,agent).filter(i=>!current || !i.agent || active.includes(i.agent))
    const priority=issues.some(i=>i.agent?active.includes(i.agent):active.length)
    rows.push({item,id:item.id,name:title(item),path:item.path,status:rowStatus(item,agent),
      issues,level:levelOf(issues),priority})
  }
  for (const [index,entry] of app.db.missedSkills.entries()) {
    if (!inScope(entry.scope,area) || (agent && !entry.agents.includes(agent))) continue
    const issue={ level:'review', category:'entry', title:missed[entry.code]||'未能读取这个入口',
      evidence:shortPath(entry.path), hint:'请在原平台核对入口、链接目标和文件访问权限，处理后重新体检。' }
    rows.push({id:'unreadable-'+index,name:entry.name,path:entry.path,issues:[issue],priority:true,
      level:'review',status:scopes[entry.scope]+' · 未能读取'})
  }
  const rank={problem:0,review:1,clear:2}
  const downstream=r=>r.issues[0]?.code==='dependency-chain'
  return rows.sort((a,b)=>rank[a.level]-rank[b.level] || Number(b.priority)-Number(a.priority) ||
    Number(downstream(a))-Number(downstream(b)) ||
    a.name.localeCompare(b.name,'zh'))
}

export function checkLabel(row, agent='') {
  const [first, ...rest]=row.issues
  if (!first) return '本地检查未见异常'
  const client=first.agent && !agent ? platform(first.agent)+' · ' : ''
  const name=first.category==='dependency' ? ' · '+first.evidence : ''
  return client+first.title+name+(rest.length?'，另有 '+rest.length+' 项':'')
}
export function coverage(x,agent='') {
  const tools=x.requiredTools||[], deps=x.requiredSkills||[]
  const parts=['文件头',x.checks.references+' 处资源引用']
  if(tools.length) parts.push(tools.length+' 个命令')
  if(deps.length && x.scope==='user' && platforms.some(a=>(!agent||a===agent)&&states(x)[a]))
    parts.push(deps.length+' 个技能依赖')
  return parts.join(' · ')
}
function details(issue, compact, x) {
  const where=[categories[issue.category],issue.agent?platform(issue.agent):'',
    issue.line?'SKILL.md 第 '+issue.line+' 行':''].filter(Boolean).join(' · ')
  const row=issue.related && get(issue.related)
  const path=issue.found?`<p>在当前技能目录找到</p><code>${h(shortPath(issue.found))}</code>`:''
  const jump=compact || !x ? '' :
    (issue.line?link('定位到原文','source-line',String(issue.line),'FileText'):'')+
    (row?link('查看依赖 · '+title(row),issue.code==='dependency-chain'?'health-detail':'detail',row.id,'Link2'):'')
  return `<article class="finding ${issue.level}"><div class="finding-label">${h(where)}</div>
    <b>${h(issue.title)}</b><code>${h(issue.evidence)}</code>${path}<p>${h(issue.hint)}</p>${jump}</article>`
}
export function diagnosis(x, issues, compact=false, agent='') {
  const body=issues.length ? issues.map(v=>details(v,compact,x)).join('') :
    `<div class="finding clear">${ico('CircleCheck',17)} 本地检查未见异常</div>`
  if (!x) return body
  const tools=(x.requiredTools||[]).map(t=>app.db.tools[t]).filter(Boolean)
  const info = [x.checks.runtime?'声明的环境 · '+x.checks.runtime:'',
    x.checks.model?'声明的模型 · '+x.checks.model:'', x.compatibility?'兼容要求 · '+x.compatibility:'',
    ...tools.map(t=>'已找到命令 · '+shortPath(t))].filter(Boolean)
  const restrictions=Object.entries(states(x)).filter(([a,s])=>(!agent||a===agent) && s.configurationUnavailable)
    .map(([a,s])=>`<p class="check-extra">${h(platform(a)+' · '+s.reason)}</p>`).join('')
  return `<div class="check-summary">${h(coverage(x,agent))}</div>${body}${restrictions}
    ${info.map(t=>`<p class="check-extra">${h(t)}</p>`).join('')}
    <p class="check-extra">${h(limits)}</p>`
}
export function healthDetail(x) {
  const agent=app.page==='health' && states(x)[app.agent] ? app.agent : ''
  const issues=findings(x,agent)
  return `<div class="section-head"><h3>本地体检</h3>${btn('重新体检','RefreshCw','recheck',x.id,'small')}</div>
    <p class="fine">${h(rowStatus(x,agent))}</p>
    ${diagnosis(x,issues,false,agent)}
    ${x.valid&&!app.db.readOnly?btn('用 Codex 对照评测','FlaskConical','evaluate',x.id,'primary'):''}
    <section class="section"><div class="section-head"><h3>入口文件</h3>
    ${app.db.native?link('在访达中显示','reveal',x.id,'FolderOpen'):''}</div>${pathLine(x.path)}
    <p class="fine">上次扫描 · ${h(scanned())}</p></section>`
}

function reportItem(row) {
  if (!row.item) return `<details class="unreadable"><summary>${h(row.name)} · ${h(checkLabel(row))}</summary>
    ${diagnosis(null,row.issues)}</details>`
  const {item,issues,level}=row
  const detail=issues.length?checkLabel(row,app.agent):coverage(item,app.agent)
  return `<button type="button" class="report-row"${action('health-detail',row.id)}>
    ${tile(item)}<span class="grow"><span class="row-title"><b>${h(row.name)}</b>
    ${badge(levels[level],level==='problem'?'warn':level==='review'?'sky':'teal')}</span>
    <span class="report-desc">${h(detail)}</span><small>${h(row.status)}</small>
    <code>${h(shortPath(row.path))}</code></span>${ico('ChevronRight',16)}</button>`
}
function matches(row) {
  if(app.healthCategory && !row.issues.some(v=>v.category===app.healthCategory)) return false
  const q=app.q.trim().toLowerCase()
  if(!q || (row.item && queryMatches(row.item,q))) return true
  return [row.name,row.path,row.status,...row.issues.flatMap(i=>[i.title,i.evidence,i.found])]
    .join(' ').toLowerCase().includes(q)
}
export function healthPage() {
  const rows=healthRows(app.healthScope,app.agent).filter(matches)
  const visible=rows.filter(r=>app.healthFilter==='all'||r.level===app.healthFilter)
  const filters=Object.entries({all:'全部',...levels}).map(([value,label])=>{
    const count=value==='all'?rows.length:rows.filter(r=>r.level===value).length
    return `<button class="report-filter ${value}" aria-pressed="${app.healthFilter===value}"${action('health-filter',value)}>
      <span>${h(label)}</span><strong>${n(count)}</strong></button>`
  }).join('')
  const available=new Set([...platforms, ...allSkills().flatMap(x=>Object.keys(states(x))),
    ...app.db.missedSkills.flatMap(x=>x.agents)])
  const options=Object.fromEntries([...available].map(a=>[a,platform(a)]))
  const notes=['user','all'].includes(app.healthScope)?platformNotes(app.agent):[]
  const warnings=notes.map(t=>alert(t)).join('')
  return `<section class="card health-report">
    <div class="report-tools">
      ${search(app.q,'query','搜索技能、问题或路径')}
      ${select('healthScope','体检范围',scopeLabels,app.healthScope)}
      ${select('agentFilter','客户端',{'':'所有平台',...options},app.agent)}
      ${select('healthCategory','问题类型',{'':'所有问题类型',...categories},app.healthCategory)}
    </div><div class="report-filters">${filters}</div>${warnings}
    ${visible.length ? visible.slice(0,app.limit).map(reportItem).join('') :
       empty('ScanSearch','没有符合条件的条目','试试其他范围、平台或问题类型。',btn('清除筛选',null,'health-reset'))}
    ${visible.length>app.limit?btn('继续显示',null,'more',null,'report-more'):''}</section>
    <div class="caption">按实际文件统计，无法读取的入口单列。技能依赖按个人配置核对，项目和插件仅检查本地文件及工具。${h(limits)}</div>`
}

// A preview is an opportunity to see local file problems before switching an
// inactive skill on. Dependency impacts already come from the complete draft.
export function enablingWarnings(changes) {
  const warnings=[]
  for(const change of changes) {
    const x=get(change.id)
    if (!x || change.after==='off' || change.before!=='off') continue
    const issue=findings(x,change.agent).find(i=>i.category!=='dependency')
    if(issue) warnings.push(title(x)+' · '+issue.title)
  }
  if (!warnings.length) return ''
  return '启用前请留意 '+warnings.slice(0,2).join('、')+(warnings.length>2?' 等 '+warnings.length+' 项':'')+'。可先查看 Skill 体检。'
}

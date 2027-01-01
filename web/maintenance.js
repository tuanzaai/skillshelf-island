// A private copy is edited here. Calls to Codex and writes to SKILL.md have separate previews.
import { app, get, install, shortPath, title } from './library.js'
import { $, action, alert, badge, btn, empty, h, ib, ico, link, n, select } from './ui.js'
import { api, channel } from './transport.js'

const call=(verb,data={})=>api('eval-copy-'+verb,data)
const hint=s=>`<p class="ev-hint">${h(s)}</p>`
const when=s=>s?.slice(0,16).replace('T',' ') || ''
const fold=(label,s)=>`<details class="ev-fold"><summary>${h(label)}</summary><pre>${h(s)}</pre></details>`
const small=(s,key,id=null,icon=null)=>btn(s,icon,'ev-up-'+key,id,'small')
const primary=(s,key,icon='ArrowRight',disabled=false)=>btn(s,icon,'ev-up-'+key,null,'primary',disabled?'disabled':'')
const stateName={draft:'未替换',applied:'已替换',restored:'已恢复',conflict:'需核对',applying:'需核对',historical:'历史版本'}
const nameOf=(c,advice)=>advice?.matched && advice.route!==c.name?advice.route+' · '+c.name:c.name
export const fingerprints=(obj,files)=>obj.referenceInfo?
  Object.fromEntries(files.filter(f=>obj.referenceInfo[f]).map(f=>[f,obj.referenceInfo[f].digest])):undefined
const ref=obj=>({id:obj.id,revision:obj.revision})
const size=s=>Array.from(s).length
const tasks=r=>r.kind==='proposal'?'修订稿':r.kind==='pair'?'版本对照':'普通评测'
const changes=text=>`<pre class="up-diff">${text.split('\n').map(line=>`<span class="${line.startsWith('+')?'up-add':line.startsWith('-')?'up-del':''}">${h(line)}</span>`).join('\n')}</pre>`
let m={page:'list',rows:[]}
const edits=new Map()

function copyRows(rows) {
  return `<div class="up-list">${rows.map(x=>`<button type="button"${action('ev-up-open',x.id)}>
    ${ico(x.pinned?'Bookmark':'Files',18)}<div class="grow"><b>${h(x.skill.name)} · 副本 v${x.version}</b>
    <small>${h(when(x.updated))} · ${x.count} 道题 · ${x.changed?'已改正文':'材料方案'}</small></div>
    ${badge(x.pinned?'常用':stateName[x.status],x.pinned||x.status==='applied'?'teal':'')}${ico('ChevronRight',17)}</button>`).join('')}</div>`
}

function guide() {
  const g=m.info
  const object=get(g.skill.id)
  return `<section class="card ev-pane up-page">
    <div class="ev-head"><h3>${h(object?title(object):g.skill.name)}</h3>${badge('原件未改动','teal')}</div>
    <div class="ev-path">${h(shortPath(g.skill.path))}</div>
    <div class="up-notes"><b>维护建议</b>${g.notes.map(t=>`<p>${h(t)}</p>`).join('')}</div>
    ${g.copies.length?`<h4>已有副本</h4>${copyRows(g.copies)}`:''}
    <div class="ev-head"><h4>选择复测题目</h4>
      ${g.origin?small(m.history?'改用自选题':'沿用历史题目','toggle-source'):''}</div>
    ${m.history?`${hint('沿用 '+when(g.date)+' 的 '+g.model+' 记录。只取题目、核对标准和当时选择的材料。复测会直接附送，旧记录中的勾选不代表当时已读取。')}
      <div class="up-brief">${g.cases.map((c,i)=>fold((i+1)+'　'+nameOf(c),c.prompt)).join('')}</div>
      ${hint('原版材料 · '+['SKILL.md',...g.files].join('、'))}`:
      `${hint('可选 1 到 3 道题。原版固定使用这里勾选的附件，副本可逐题删减或补选。')}
        <div class="up-options">${g.presets.map((c,i)=>`<label><input type="checkbox" data-up-preset="${i}" ${m.presets.includes(i)?'checked':''}>${h(nameOf(c))}</label>`).join('')}</div>
        <textarea id="up-prompt" rows="2" maxlength="3000" aria-label="自定义复测题" placeholder="也可填写一道自定义任务…">${h(m.prompt)}</textarea>
        ${g.references.length?`<details class="ev-fold"><summary>原版附件 · 最多 5 份</summary>
          <div class="ev-files">${g.references.map((f,i)=>`<label><input type="checkbox" data-up-file="${i}" ${m.files.includes(f)?'checked':''}>${h(f)}</label>`).join('')}</div></details>`:''}`}
    <div class="ev-divider"></div>
    ${hint('在本机保存独立的正文、所选附件和题目。副本不在 Agent 扫描目录内，不改变个人开关。')}
    <div class="ev-end">${g.origin?btn('查看原报告','History','ev-report',g.origin):''}
      ${app.db.readOnly?'':primary('创建独立副本','create','Copy')}</div></section>`
}

function dirty() {
  const c=m.obj
  return !!c && (c.body!==m.body || c.cases.some((v,i)=>JSON.stringify(m.keep[i])!==JSON.stringify(v.keep)))
}
function remember() {
  if(!m.obj)return
  if(dirty())edits.set(m.obj.id,{body:m.body,keep:m.keep,revision:m.obj.revision,
    fingerprints:fingerprints(m.obj,m.keep.flat())})
  else edits.delete(m.obj.id)
}
export function hasCopyEdits(){return edits.size>0}
function readyCase(obj,i) {
  const a=obj.entries[i].advice
  return obj.entries[i].changed && (!a?.matched || a.recommended.every(f=>obj.cases[i].keep.includes(f)))
}
function openCopy(obj,notice='') {
  const pending=edits.get(obj.id)
  const recover=pending && pending.revision===obj.revision && obj.status==='draft'
  const available=obj.entries.map((v,i)=>v.changed?i:-1).filter(i=>i>=0)
  const first=available.find(i=>readyCase(obj,i))
  const dropped=new Set()
  // A cached checkbox is consent for the file seen then, never for a new file at the same path.
  const keep=obj.cases.map((c,i)=>recover?pending.keep[i].filter(f=>{
    if(c.keep.includes(f) || (obj.referenceInfo?.[f] && obj.referenceInfo[f].digest===pending.fingerprints?.[f]))return true
    dropped.add(f)
    return false
  }):[...c.keep])
  const warning=dropped.size?'附件已变化，未恢复临时勾选。请核对后重选 '+[...dropped].join('、'):''
  m={page:'copy',obj,body:recover?pending.body:obj.body,keep,
    notice,warning,goal:'',editor:!!recover || !available.length,selected:first==null?[]:[first],remove:false}
  if(recover)remember()
}
const canEdit=obj=>obj.status==='draft' && !app.db.readOnly && (!obj.problem || !!obj.staleExtras?.length)
const invalidSelection=()=>m.keep.some(files=>files.some(f=>m.obj.staleExtras?.includes(f)))
const sourceFiles=obj=>obj.references||obj.files
function caseSize(obj,i) {
  const len=size(m.body)+m.keep[i].reduce((sum,f)=>sum+obj.sizes[f],0)
  const diff=obj.size-len
  const same=obj.original===m.body && JSON.stringify(m.keep[i])===JSON.stringify(obj.files)
  return `${n(obj.size)} ${ico('ArrowRight',14)} ${n(len)} 字符
    ${len>32000?badge('超过 32,000 字符','warn'):diff?badge((diff>0?'−':'+')+n(Math.abs(diff)),diff>0?'teal':'warn'):
      badge(same?'材料相同':'内容有改动')}`
}
function materialAdvice(obj,i) {
  const a=obj.entries[i].advice
  const keep=m.keep[i], stale=obj.staleExtras||[]
  const actual=keep.length?keep.join('、'):'仅正文'
  const add=a?.extra.filter(f=>!keep.includes(f) && !stale.includes(f))||[]
  const unavailable=obj.status==='draft'?'缺失或不可用，无法随题附送 ':'未收录在这份快照中 '
  return `<div class="up-choice">
    ${a?.matched?`<span>建议</span><b>${h(a.recommended.join('、')||'仅正文')}</b>`:''}
    <span>副本</span><b>${h(actual)}</b></div>
    ${add.length && canEdit(obj)?hint('原版未带，可在下方手动补选 '+add.join('、')):''}
    ${a?.missing.length?alert((a.matched?'建议附件':'入口引用')+unavailable+a.missing.join('、')):''}
    ${keep.some(f=>stale.includes(f))?alert('这道题仍有失效附件。请取消勾选并保存，再核对是否重新添加。'):''}`
}
function attachmentOptions(obj,i) {
  const files=sourceFiles(obj), keep=m.keep[i]
  if(!files.length)return ''
  const suggested=obj.entries[i].advice?.recommended||[]
  const order=files.map((_,j)=>j).sort((a,b)=>Number(suggested.includes(files[b]))-Number(suggested.includes(files[a])))
  return `<details class="ev-fold up-files"><summary>副本附件 · 已选 ${keep.length} 份</summary>
    ${canEdit(obj)?hint('每题最多 5 份。勾选后保存到副本，原版附件保持不变。'):''}
    <div class="ev-files">${order.map(j=>{
      const f=files[j]
      const stale=obj.staleExtras?.includes(f), checked=keep.includes(f)
      const note=stale?'已失效':obj.files.includes(f)?'原版已带':obj.status==='historical'?'该版补选':'原版之外'
      const disabled=!canEdit(obj) || !checked && (stale || keep.length>=5)
      return `<label><input type="checkbox" data-up-case="${i}" data-up-ref="${j}" ${checked?'checked':''} ${disabled?'disabled':''}>
        <span>${h(f)}<small>${suggested.includes(f)?'本题建议 · ':''}${note} · ${n(obj.sizes[f])} 字符</small></span></label>`
    }).join('')}</div></details>`
}
function summaryCard(obj,i) {
  const c=obj.cases[i], item=obj.entries[i], advice=item.advice
  const proof=item.tested
  const rating={better:'副本更好',same:'差不多',worse:'原版更好',invalid:'无法判断'}
  const result=proof?(proof.totals.every(Number.isInteger)?proof.totals.map(n).join(' → ')+' tokens · ':'')+
    (rating[proof.review] || '待人工复核'):''
  const disabled=!item.changed || !!obj.problem || obj.status!=='draft' || app.db.readOnly
  return `<div class="up-case">
    <div class="ev-head"><label><input type="checkbox" data-up-index="${i}" ${m.selected.includes(i)?'checked':''} ${disabled?'disabled':''}>
    <b>${h(nameOf(c,advice))}</b></label><span class="up-size">${caseSize(obj,i)}</span></div>
    ${hint(advice?.reason || '按这道题所需的材料手动选择。')}
    <div class="up-selection" aria-live="polite">${materialAdvice(obj,i)}</div>
    <div class="up-toggles">${fold('查看原题',c.prompt)}
      ${advice?.evidence.length?fold(advice.matched?'选材依据':'入口提到的文件',advice.evidence.join('\n\n')):''}
      ${attachmentOptions(obj,i)}
      ${proof?link('已复测 · '+result,'ev-report',proof.id+'/case/'+i,'CircleCheck'):item.changed?badge('尚未复测'):''}</div>
  </div>`
}
function editor(obj) {
  return `<details class="ev-fold up-editor" ${m.editor?'open':''}><summary>${canEdit(obj)?'编辑副本正文':'查看副本正文'} · SKILL.md</summary>
    <textarea id="up-body" aria-label="副本正文" maxlength="64000" rows="12" spellcheck="false" ${canEdit(obj)?'':'readonly'}>${h(m.body)}</textarea>
    ${hint('保留文件头和 name。保存只更新副本，新版本需要重新复测。')}
    ${fold('查看创建副本时的原文',obj.original)}</details>
    ${obj.diff?`<details class="ev-fold"><summary>已保存的正文差异</summary>${changes(obj.diff)}</details>`:''}`
}
function modelPicker(e,obj) {
  if(app.db.demo)return hint('演示库可查看发送预览，无法启动模型或替换文件。')
  if(!e.connection)return `<div class="ev-head">${hint('连接仅检查登录、模型和额度，不发送材料。')}${small('连接 Codex','connect',null,'Link2')}</div>`
  const opts=Object.fromEntries(e.connection.models.map(x=>[x.name,x.name]))
  const effort=e.connection.models.find(x=>x.name===e.model)?.effort
  return `<div class="up-model"><span class="ev-ok">${ico('CircleCheck',16)}ChatGPT</span>
    ${select('ev-model','评测模型',opts,e.model)}<span>${h(effort)}</span>${ib('RefreshCw','重新检查连接','ev-up-connect')}</div>
    ${obj.model && e.model!==obj.model?hint('历史模型为 '+obj.model+'。本轮两边使用同一个新模型。'):''}`
}
function results(obj) {
  const runs=obj.runs
  if(!runs.length)return ''
  return `<h4>这份副本的记录</h4>${hint('显示最近的记录和本版已复测原题的依据。更早的记录可到评测历史查看。')}
    <div class="up-list">${runs.map(r=>`<button${action('ev-report',r.id)}>
      ${ico('History',17)}<div class="grow"><b>${tasks(r)} · v${r.copyVersion}</b>
      <small>${h(when(r.started))} · ${h(r.model)} · 完成 ${r.done} / ${r.tasks}</small></div>
      ${badge(r.revision===obj.revision?'当前版本':'旧版本')}${ico('ChevronRight',16)}</button>`).join('')}</div>`
}
function adoption(obj,run) {
  if(app.db.readOnly || app.db.demo)return ''
  if(obj.status==='applied')return `<div class="up-adopt">
    <b>已替换个人入口</b>${hint('可核对备份与当前文件的差异。若文件又有改动，恢复会停止。')}
    ${small('预览恢复','restore',null,'Undo2')}</div>`
  if(obj.status!=='draft'||obj.problem)return ''
  if(!run && !obj.pinned)return ''
  return `<div class="up-adopt"><b>${obj.diff?'复测后确认版本':'保留材料方案'}</b>
    ${hint(obj.diff?'替换只写入这份 SKILL.md。逐题附件仅用于本工具，不改模板、脚本或其他入口。':
      '正文没有变化，无需替换文件。常用方案会置顶在「维护副本」中，供下次复测。')}
    <div class="ev-terms">${run?btn('核对两份原答','FileText','ev-report',run.id,'small'):''}
    ${small(obj.pinned?'取消常用':'设为常用方案','pin',run?.id,'Bookmark')}
    ${obj.diff && run && !obj.installNote?small('预览替换','apply',run.id,'FileDiff'):''}</div>
    ${obj.diff && obj.installNote?hint(obj.installNote):''}</div>`
}

function editorFooter() {
  const edited=dirty()
  return `<div class="ev-confirm up-save" id="up-save" ${edited?'':'hidden'}>
     <span>修改尚未保存。已有对照只对应已保存的 v${m.obj.version}。</span><div>${small('放弃修改','reset')}
     ${btn('保存副本','Check','ev-up-save',null,'small',invalidSelection()||!canEdit(m.obj)?'disabled':'')}</div></div>`
}
function workspace(e) {
  const obj=m.obj
  const tested=obj.runs.find(r=>r.kind==='pair'&&r.revision===obj.revision&&r.state==='completed'&&r.comparable*2===r.tasks)
  const editing=obj.status==='draft'&&!obj.problem&&!app.db.readOnly
  const ready=app.db.demo || e.connection
  const count=obj.entries.filter(x=>x.tested).length
  const hide=m.obj.status==='conflict'?'原件已被改动。请先核对当前文件与备份，自动恢复已暂停。':obj.problem
  const canDelete=!app.db.readOnly && ['draft','restored'].includes(obj.status)
  return `<section class="card ev-pane up-page">
    <div class="ev-head"><h3>${h(obj.skill.name)}　副本 v${obj.version}</h3>
      ${badge(obj.pinned?'常用':stateName[obj.status],obj.pinned||obj.status==='applied'?'teal':'')}</div>
    <div class="ev-path">${h(shortPath(obj.skill.path))}</div>
    ${hide?alert(hide):''}${m.warning?alert(m.warning):''}${m.notice?alert(m.notice,'neutral','CircleCheck'):''}
    ${obj.status==='historical'?`<div class="ev-confirm"><span>这是报告对应的历史副本，内容只读。建议按留存的原版入口重新核对，实际附送内容请看报告中的首次输入。</span>${small('打开最新副本','open',obj.id,'ArrowRight')}</div>`:''}
    ${adoption(obj,tested)}
    <div class="ev-head"><h4>同题复测　${badge(count+' / '+obj.cases.length+' 题已有对照',count?'teal':'')}</h4>${badge(obj.diff?'已修改正文':'正文与原版相同')}</div>
    ${hint('同一模型分别收到原版和副本的正文与所选附件。直接附送只比较材料效果，无法判断模型平时会主动读什么。')}
    <div class="up-origin"><b>固定原版</b><span>${h(['SKILL.md',...obj.files].join('、'))}</span></div>
    ${obj.diff?hint('选材建议依据原版入口和原题。正文改写后，请重新核对副本引用的文件。'):''}
    ${obj.status==='draft'?link('重新核对附件','ev-up-open',obj.id,'RefreshCw'):''}
    <div id="up-cases">${obj.cases.map((_,i)=>summaryCard(obj,i)).join('')}</div>
    ${editor(obj)}${editorFooter()}
    ${editing?`<div class="ev-divider"></div>${modelPicker(e,obj)}
      <div class="up-next"><div><b id="up-count">已选 ${m.selected.length} 道题 · ${m.selected.length*2} 个任务</b>
        ${hint('材料相同的题不能勾选。字符数供预览，Token 以回执为准。再次测试会消耗额度，结果另存。')}</div>
      ${primary('预览同题复测','pair','GitCompareArrows',!ready||!m.selected.length||dirty())}</div>
      <details class="ev-fold up-rewrite" ${m.goal?'open':''}><summary>让 Codex 生成修订建议</summary>
        ${hint('单独发送当前副本正文和改进目标，使用 1 个任务。生成结果需你核对后才可载入编辑器。')}
        <textarea id="up-goal" rows="2" maxlength="800" aria-label="改进目标" placeholder="例如，合并重复说明，保留授权边界与异常检查…">${h(m.goal)}</textarea>
        ${btn('预览改写请求','Pencil','ev-up-propose',null,'small',!ready||dirty()?'disabled':'')}</details>`:''}
    ${results(obj)}
    <details class="ev-fold"><summary>本机存储与原版材料</summary>
      ${hint('副本存于 '+shortPath(obj.location))}${hint('原版 · '+['SKILL.md',...obj.files].join('、'))}
      ${hint('原版材料摘要　'+obj.baseDigest)}
      ${obj.backup?hint('原件备份 · '+shortPath(obj.backup)):''}
      ${obj.origin?link('查看来源报告','ev-report',obj.origin,'History'):''}</details>
    <div class="ev-end">${canDelete?(m.remove?small('取消','delete')+btn('确认删除本机副本','Trash2','ev-up-remove',null,'danger'):
      ib('Trash2','删除本机副本','ev-up-delete')):''}${small('全部副本','list',null,'Files')}</div>
    ${m.remove?hint('只删除此副本及其历史版本，原件、独立备份和评测报告继续保留。'):''}
    </section>`
}
function filePreview() {
  const p=m.file, restore=p.operation==='restore'
  return `<section class="card ev-pane up-page"><h3>${restore?'恢复备份':'替换个人 Skill'}</h3>
    ${alert(restore?'将用备份恢复下方文件。':'将先备份原件，再写入这一个文件。请逐行核对，尤其是授权、工具和触发条件。')}
    <div class="up-paths"><b>目标文件</b><span>${h(shortPath(p.path))}</span>
      <b>备份位置</b><span>${h(shortPath(p.backup))}</span></div>
    ${p.warnings.map(msg=>alert(msg)).join('')}
    ${changes(p.diff)}
    ${hint('只写入上方文件。脚本、模板和个人开关保持原样。请在新会话中核对生效情况。')}
    <div class="ev-end">${small('取消','cancel-file')+btn(restore?'确认恢复原件':'确认备份并替换',restore?'Undo2':'FileDiff','ev-up-confirm',null,'danger')}</div></section>`
}
export function maintenance(e) {
  if(m.page==='guide')return guide()
  if(m.page==='copy')return workspace(e)
  if(m.page==='file')return filePreview()
  const home=e.options && e.id!=='built-in-sample'
  return `<section class="card ev-pane up-page"><div class="ev-head"><h3>维护副本</h3>
    ${home?small('为当前技能创建','guide',e.id,'Plus'):small('选择技能','choose',null,'Plus')}</div>
    ${m.rows.length?copyRows(m.rows):empty('Copy','还没有副本','在个人技能详情或历史报告里点「维护这份技能」，先看建议，再创建副本。','')}
    ${hint('常用方案排在最前。副本不加入任何 Agent 的技能目录。')}</section>`
}
// Never present a bad counter or an impossible subtotal as a measured saving.
export function usageOf(run) {
  const u=run.usage
  const keys=['inputTokens','outputTokens','totalTokens','cachedInputTokens','reasoningOutputTokens']
  if(!u || typeof u!=='object' || !keys.slice(0,3).some(k=>k in u)) return null
  if(keys.some(k=>k in u && (!Number.isSafeInteger(u[k]) || u[k]<0))) return null
  const total=u.totalTokens ?? Number.MAX_SAFE_INTEGER
  const input=u.inputTokens ?? total, output=u.outputTokens ?? total
  return (u.cachedInputTokens ?? 0)<=input && input<=total &&
    (u.reasoningOutputTokens ?? 0)<=output && output<=total ? u : null
}
export function pairStats(r) {
  const valid=r.cases.filter(c=>c.comparable)
  if(!valid.length)return ''
  const items=[['inputTokens','输入'],['outputTokens','输出'],['totalTokens','总量']]
  return `<div class="up-stats">${items.map(([key,label])=>{
    const all=valid.every(c=>[c.baseline,c.withSkill].every(x=>x.state==='done' && usageOf(x)?.[key]!=null))
    if(!all)return `<div>${label}<b>用量未知</b></div>`
    const sum=side=>valid.reduce((total,c)=>total+c[side].usage[key],0)
    const a=sum('baseline'),b=sum('withSkill')
    const delta=a===b?'持平':(b>a?'增加 ':'减少 ')+n(Math.abs(b-a))+(a?' · '+(100*Math.abs(b-a)/a).toFixed(1)+'%':'')
    return `<div><span>${label} Token</span><b>${n(a)} ${ico('ArrowRight',14)} ${n(b)}</b><small>${delta}</small></div>`
  }).join('')}</div>${hint('仅汇总 '+valid.length+' 道可比题，按原版 → 副本排列。数量变化不代表质量变化或订阅费用。')}`
}
export function pairFiles(r,i) {
  const v=r.pair.variants[i], files=a=>['SKILL.md',...a].join('、')
  return `<div class="up-materials"><div>原版 · ${n(r.pair.size)} 字符<small>${h(files(r.files))}</small></div>
    <div>副本 · ${n(v.size)} 字符<small>${h(files(v.files))}</small></div></div>`
}
export function copyLink(r) {
  const origin=r.pair||r.proposal
  if(origin)return small('查看副本与差异','open',origin.id,'FileDiff')
  if(r.skill.id==='built-in-sample'||app.db.readOnly)return ''
  return small('维护这份技能','from-report',r.skill.id,'Copy')
}

export async function maintenanceAction(e,verb,id,display) {
  e.busy='正在核对本机副本…'
  if(verb==='connect')e.busy='正在核对 ChatGPT 登录、模型和额度…'
  if(['pair','propose'].includes(verb))e.busy='正在重读原件并核对发送材料…'
  if(verb==='confirm')e.busy='正在核对备份和磁盘文件…'
  const obj=m.obj
  const shift=['list','guide','from-report','open','create','load','pair','propose','apply','restore','confirm','remove'].includes(verb)
  if(shift || verb==='connect')display(true)
  if(dirty() && ['pair','propose','pin','apply','restore','confirm','delete'].includes(verb))
    throw Error('请先保存或放弃未保存的修改。')
  switch(verb) {
    case 'list':
      m={page:'list',rows:(await call('list')).copies}
      break
    case 'guide':
    case 'from-report': {
      const g=await call('advice',{skillId:id,origin:verb==='from-report'?e.report.id:''})
      m={page:'guide',info:g,history:!!g.origin,presets:g.presets.length?[0]:[],files:[],prompt:''}
      break
    }
    case 'toggle-source':
      m.history=!m.history
      break
    case 'create': {
      const g=m.info
      const cases=m.presets.map(i=>g.presets[i])
      if(m.prompt.trim())cases.push({name:'自定义任务',prompt:m.prompt})
      const payload={skillId:g.skill.id,hash:g.skill.hash,fingerprints:fingerprints(g,m.history?g.files:m.files),
        ...(m.history?{origin:g.origin}:{cases,files:m.files})}
      openCopy(await call('create',payload),'独立副本已保存。选择不同的材料，或编辑正文，再做同题复测。')
      break
    }
    case 'open': {
      const link=e.page==='report'?(e.report.pair||e.report.proposal):null
      const previous=m
      openCopy(await call('open',{id,revision:link?.id===id?link.revision:undefined}))
      if(e.page==='maintenance' && previous.obj?.revision===m.obj.revision){
        m.goal=previous.goal
        m.selected=previous.selected
      }
      break
    }
    case 'reset':
      edits.delete(obj.id)
      openCopy(obj)
      break
    case 'save': {
      if(!canEdit(obj)||invalidSelection())throw Error('请先核对原件并取消勾选失效附件。')
      const saved=await call('save',{...ref(obj),body:m.body,choices:m.keep,fingerprints:fingerprints(obj,m.keep.flat())})
      const keepSelected=m.selected.filter(i=>readyCase(saved,i))
      edits.delete(obj.id)
      openCopy(saved,'已保存到副本。安装文件没有变化。')
      if(keepSelected.length)m.selected=keepSelected
      break
    }
    case 'connect': {
      e.connection=null
      const con=await api('eval-connect')
      e.connection=con
      e.model=con.models.find(x=>x.name===obj.model)?.name || con.models.find(x=>x.name===e.model)?.name ||
        (con.models.find(x=>x.default)||con.models[0]).name
      break
    }
    case 'pair':
    case 'propose': {
      const data={...ref(obj),model:e.model}
      e.preview=verb==='pair'?await api('eval-pair-preview',{...data,indexes:m.selected}):
          await api('eval-proposal-preview',{...data,goal:m.goal})
      e.page='preview'
      e.busy=''
      display(true)
      return
    }
    case 'load': {
      const r=e.report
      const copy=await call('open',{id:r.proposal.id})
      if(copy.revision!==r.proposal.revision || copy.status!=='draft'||edits.has(copy.id))
        throw Error('副本已变化或有未保存的修改。请先查看副本，避免覆盖其他编辑。')
      openCopy(copy,'修订稿已载入，尚未保存。请核对全文，尤其是文件头、权限和原有引用。')
      m.body=r.cases[0].withSkill.answer.replace(/^```(?:markdown|md)?\s*\n([\s\S]*?)\n```\s*$/i,'$1')
      m.editor=true
      remember()
      break
    }
    case 'pin':
      openCopy(await call('pin',{...ref(obj),pinned:!obj.pinned,reportId:id}),obj.pinned?'已取消常用。':'已置顶到维护副本。个人 Skill 保持原样。')
      break
    case 'apply':
    case 'restore':
      m.file=await call('file-preview',{...ref(obj),operation:verb,reportId:id})
      m.page='file'
      break
    case 'cancel-file':
      await call('file-cancel',{token:m.file.token})
      m.page='copy'
      m.file=null
      break
    case 'confirm': {
      if(app.pending.size || app.projectDraft)throw Error('当前窗口还有待处理的开关或项目修改，请先保留或撤销这些修改。')
      const file=m.file
      m.page='copy'
      m.file=null
      const updated=await call('file-confirm',{token:file.token,confirm:true})
      openCopy(updated,file.operation==='restore'?'已恢复备份并核对文件内容。':'已备份并替换该入口，其他文件和开关未改动。')
      channel?.postMessage('changed')
      install(await api('library'))
      e.options=null
      break
    }
    case 'delete':
      m.remove=!m.remove
      break
    case 'remove':
      await call('remove',{...ref(obj),confirm:true})
      edits.delete(obj.id)
      m={page:'list',rows:(await call('list')).copies}
      break
    default:
      throw Error('无法识别的维护操作。')
  }
  e.page='maintenance'
  e.busy=''
  display(shift || verb==='save')
}
function updateEditor() {
  remember()
  const changed=dirty()
  $('#up-save').hidden=!changed
  $('[data-do=ev-up-save]').disabled=!canEdit(m.obj)||invalidSelection()
  const count=$('#up-count')
  if(!count)return
  count.textContent='已选 '+m.selected.length+' 道题 · '+m.selected.length*2+' 个任务'
  const connected=app.db.demo || !!$('#ev-model')
  $('[data-do=ev-up-pair]').disabled=changed || !m.selected.length || !connected
  $('[data-do=ev-up-propose]').disabled=changed || !connected
}
document.addEventListener('input',ev=>{
  const el=ev.target
  if(!el.closest('.up-page'))return
  if(el.id==='up-prompt')m.prompt=el.value
  if(el.id==='up-goal')m.goal=el.value
  if(el.id==='up-body'){
    m.body=el.value
    m.editor=true
    updateEditor()
    document.querySelectorAll('.up-case .up-size').forEach((label,i)=>label.innerHTML=caseSize(m.obj,i))
  }
})
document.addEventListener('change',ev=>{
  const el=ev.target
  if(!el.closest('.up-page'))return
  const {upIndex,upFile,upPreset,upCase,upRef}=el.dataset
  const toggle=(list,item)=>el.checked?[...list,item]:list.filter(v=>v!==item)
  if(upFile!=null){
    m.files=toggle(m.files,m.info.references[+upFile])
    document.querySelectorAll('[data-up-file]').forEach(box=>box.disabled=!box.checked && m.files.length>=5)
  }
  if(upPreset!=null)m.presets=toggle(m.presets,+upPreset)
  if(upIndex!=null){
    m.selected=toggle(m.selected,+upIndex).sort((a,b)=>a-b)
    updateEditor()
  }
  if(upCase!=null) {
    const files=sourceFiles(m.obj), i=+upCase
    const values=toggle(m.keep[i],files[+upRef])
    m.keep[i]=files.filter(f=>values.includes(f))
    const row=el.closest('.up-case')
    row.querySelector('.up-size').innerHTML=caseSize(m.obj,i)
    row.querySelector('.up-selection').innerHTML=materialAdvice(m.obj,i)
    row.querySelector('.up-files summary').textContent='副本附件 · 已选 '+values.length+' 份'
    row.querySelectorAll('[data-up-ref]').forEach(box=>{
      box.disabled=!box.checked && (values.length>=5 || m.obj.staleExtras?.includes(files[+box.dataset.upRef]))
    })
    updateEditor()
  }
})

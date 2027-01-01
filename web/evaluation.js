// Evaluation text stays in this view until the user confirms the exact preview.
import { app, allSkills, get, title, shortPath, scopes, queryMatches } from './library.js'
import { $, action, alert, badge, btn, empty, h, ib, ico, link, n, select, tile } from './ui.js'
import { api, channel } from './transport.js'
import { maintenance, maintenanceAction, pairStats, pairFiles, copyLink, fingerprints, usageOf } from './maintenance.js'

const trial='built-in-sample'
const labels={running:'进行中',stopping:'正在停止',stopped:'已停止',interrupted:'已中断',
  failed:'未完成',partial:'部分完成',completed:'已完成',queued:'等待中',skipped:'未发送',done:'已作答'}
const grades={better:'提供后更好',same:'差不多',worse:'提供后更差',invalid:'无法判断'}
const modes={attached:'直接附送',optional:'按需读取'}
const limits={
  attached:'正文和所选附件一起放在题目前。能比较材料对回答的影响，无法判断日常会话会主动读哪些文件。',
  optional:'先给模型技能名、说明和只读工具。模型调用后才返回整份所选材料，无法逐文件挑选，也不能由此推断日常触发率。'
}
const sides={baseline:'不提供技能',withSkill:'提供技能'}
const sent=x=>x.submitted===true || x.state==='done'
// Legacy skipped slots can still hold a submission, thread or partial usage.
const unsent=x=>x.state==='skipped' && Object.keys(x).length===1
const submission=x=>sent(x)?'已发送':unsent(x)?'未发送':'发送状态待核对'
const receipt=x=>usageOf(x)?.totalTokens!=null
const runsOf=r=>r.cases.flatMap(x=>[x.baseline,x.withSkill]).filter(x=>x.state!=='omitted')
const method=r=>r.pair||r.kind==='pair'?'原版 vs 副本':r.proposal||r.kind==='proposal'?'生成修订稿':modes[r.mode]
const previewBack=()=>e.preview?.resumeId?'report':e.preview?.pair||e.preview?.proposal?'maintenance':'setup'
const active=r=>r && ['running','stopping'].includes(r.state)
const stamp=s=>s?.slice(0,16).replace('T',' ') || ''
const hint=s=>`<p class="ev-hint">${h(s)}</p>`
const small=(text,doIt,id=null,icon=null)=>btn(text,icon,doIt,id,'small')
const blank=()=>({name:'',prompt:'',terms:'',rubric:''})
const e={page:'setup', id:'', options:null, connection:null, cases:[], files:[], mode:'attached',
  model:'', preview:null, report:null, last:null, history:[], error:'', busy:'', index:0, deleting:false,
  selecting:false, note:'', saved:false, canStop:false, previous:null, inputs:null, replace:null, more:false}
let timer, request=0, visit=0

function display(top=false) {
  if (app.page!=='evaluation') return
  const host=$('#evaluation')
  if(host) host.innerHTML=contents()
  if(top) window.scrollTo(0,0)
}
function notify() { channel?.postMessage('evaluation') }
function message(err) {
  e.error=err?.message || '无法读取评测状态，请重试。'
  e.busy=''
  display(true)
}
function eligible() {
  return allSkills().filter(x=>x.valid).sort((a,b)=>
    Number(b.scope==='user')-Number(a.scope==='user') || title(a).localeCompare(title(b),'zh'))
}
function defaultId() {
  return eligible().find(x=>x.scope==='user' && x.name==='product-prd')?.id ||
    (!app.db.demo?trial:eligible()[0]?.id)
}
function choiceList(filter='') {
  const q=filter.toLowerCase().trim()
  const items=eligible().filter(x=>!q || queryMatches(x,q)).slice(0,70)
  return (!app.db.demo && (!q || '内置样题 会议简报 meeting-brief'.includes(q))
    ? `<button type="button"${action('ev-select',trial)}>${ico('FlaskConical',19)}<span><b>内置样题 · 会议简报</b>
        <small>使用虚构材料，不读取个人 Skill</small></span></button>`:'')+
    (items.map(x=>`<button type="button"${action('ev-select',x.id)}>${tile(x)}<span><b>${h(title(x))}</b>
      <small>${h(scopes[x.scope]+' · '+shortPath(x.path))}</small></span></button>`).join('') ||
      (q?hint('没有匹配的技能，请尝试其他关键词。'):''))
}
function choice() {
  const obj=get(e.id), data=e.options
  if (e.selecting) return `<div class="ev-pick"><div class="ev-head">
    <input type="search" id="ev-search" aria-label="搜索技能" placeholder="搜索名称、用途或路径" autocomplete="off">
    ${ib('X','收起选择','ev-choose')}</div><div id="ev-choices">${choiceList()}</div></div>`
  if (!data) return `<div class="ev-head">${hint('从个人库、项目或内置样题中选择。')}${small('选择技能','ev-choose')}</div>`
  const skill=data.skill
  const line=obj ? shortPath(skill.path) : '使用虚构的会议记录与格式要求'
  return `<div class="ev-head ev-skill">${obj?tile(obj):ico('FlaskConical',23)}
      <div class="grow"><b>${h(obj?title(obj):'内置样题 · 会议简报')}</b><small>${h(skill.name)}${skill.version?' · v'+h(skill.version):''}</small></div>
      ${small('更换','ev-choose',null,'ChevronsUpDown')}</div>
      <div class="ev-path">${h(line)}</div>
      ${skill.siblings?hint('另有 '+skill.siblings+' 份同名副本。只取上面这份文件，隔离其他入口。'):''}
      ${skill.warnings.length?alert('体检提示 · '+skill.warnings.join('、')):''}
      ${!app.db.demo && obj?link('先用内置样题体验','ev-select',trial,'FlaskConical'):''}`
}
function materials() {
  if (!e.options) return ''
  const files=e.options.references
  if(!files.length) return hint('仅评测技能文本，不运行脚本或连接业务账号。')
  return `<details class="ev-fold"><summary>参考资料 · 已选 <span id="ev-file-count">${e.files.length}</span> 份</summary>
    ${hint('默认仅提供 SKILL.md。可补充最多 5 份必要文本，预览时核对实际内容。')}
    <div class="ev-files">${files.map((p,i)=>`<label><input type="checkbox" data-ev-file="${i}" ${e.files.includes(p)?'checked':''}>${h(p)}</label>`).join('')}</div></details>`
}
function connection() {
  if(app.db.demo) return hint('演示库仅可在本地预览。真实运行请切回本机库。')
  if(app.db.readOnly) return hint('只读模式可以浏览历史记录，不能发起新的评测。')
  if(!e.connection) return `<div class="ev-head"><b>使用本机 Codex</b></div>
    ${hint('只接受 ChatGPT 登录。检查连接会查询模型与可用额度，不会发送题目。')}`
  const c=e.connection
  const opts=Object.fromEntries(c.models.map(x=>[x.name,x.name]))
  const effort=c.models.find(x=>x.name===e.model)?.effort
  const windows=c.windows.filter(w=>w.minutes>0).map(w=>{
    const time=w.minutes%1440===0?w.minutes/1440+' 天':w.minutes%60===0?w.minutes/60+' 小时':w.minutes+' 分钟'
    return time+'额度已用 '+w.used+'%'
  })
  return `<div class="ev-head"><span class="ev-ok">${ico('CircleCheck',16)}ChatGPT 已连接</span>
      ${ib('RefreshCw','重新检查连接','ev-connect')}</div>
    ${select('ev-model','评测模型',opts,e.model)}
    ${hint('OpenAI · 两组推理强度相同'+(effort?' · '+effort:'')+'。')}
    ${hint(windows.length?windows.join('，')+'。以 Codex 实时显示为准。':'可用额度已核对。')}`
}
function question(c,i) {
  return `<section class="ev-question" data-index="${i}"><div class="ev-head">
    <label for="ev-prompt-${i}">${i+1}　${h(c.name || '自定义题目')}</label>
    ${ib('X',e.cases.length>1?'移除题目':'清空题目','ev-drop',String(i))}</div>
    <textarea id="ev-prompt-${i}" data-field="prompt" rows="3" maxlength="3000"
      placeholder="输入一条你平时会交给这个 Skill 的任务…">${h(c.prompt)}</textarea>
    <details class="ev-fold"><summary>核对标准 · 仅本机可见</summary>
      <label>人工复核时看什么<textarea data-field="rubric" rows="2" maxlength="1500" placeholder="例如，是否说清验收标准">${h(c.rubric)}</textarea></label>
      <label>可选检查词<input data-field="terms" value="${h(c.terms)}" maxlength="240" placeholder="用逗号分隔，例如，负责人，期限"></label>
      ${hint('检查词只匹配原文，不会自动给回答打分。')}</details></section>`
}
function questions() {
  const list=e.options?.presets || []
  const choices={none:'添加已有题目…'}
  list.forEach((x,i)=>{choices['p'+i]=(x.local?'随技能提供 · ':'')+x.name})
  return `<div class="ev-head"><h3>用什么任务比较</h3>${badge(e.cases.length+' / 3')}</div>
    ${list.length ? `<div class="ev-picker">${select('ev-preset','选用已有题目',choices,'none')}
        ${e.options.skill.name==='product-prd'?small('使用预设三题','ev-three'):''}</div>`:''}
    ${e.cases.map(question).join('')}
    ${e.cases.length<3?link('添加自定义题目','ev-add',null,'Plus'):''}`
}
function setup() {
  const running=active(e.last)
  const ready=e.connection || app.db.demo
  const cannot=!e.options || running || app.db.readOnly || !e.cases.length
  const step=ready?'ev-preview':'ev-connect'
  const replace=e.replace?`<div class="ev-confirm" role="alert">
    <span>这会替换已编辑的题目和核对标准。</span><div>${small('保留编辑','ev-keep')}${small('确认替换','ev-replace')}</div></div>`:''
  return `${running ? progressLink(e.last):''}${replace}
    <div class="ev-grid">
      <section class="card ev-pane"><h3>评测对象</h3>${choice()}
        <div class="ev-divider"></div><h3>怎么提供技能</h3>
        <div class="ev-modes">${Object.entries(modes).map(([id,label])=>
          `<button type="button" aria-pressed="${e.mode===id}"${action('ev-mode',id)}>
          <b>${h(label)}</b><span>${id==='attached'?'对比回答质量':'看模型会不会用'}</span></button>`).join('')}</div>
        ${hint(limits[e.mode])}${materials()}${get(e.id)&&!app.db.readOnly?link('维护这份技能','ev-up-guide',e.id,'Copy'):''}<div class="ev-divider"></div>${connection()}
      </section>
      <section class="card ev-pane">${questions()}</section>
    </div>
    <div class="card ev-footer"><div><b>${e.cases.length} 道题 · ${e.cases.length*2} 个任务</b>
        ${hint(ready?'下一步核对发送内容。确认前不会调用模型。':'连接只读取状态。选好模型后，还会显示发送预览。')}</div>
       ${btn(ready?'查看发送预览':'连接 Codex',ready?'ArrowRight':'Link2',step,null,'primary',cannot?'disabled':'')}</div>`
}
function fold(label,body) {
  return `<details class="ev-fold"><summary>${h(label)}</summary><pre>${h(body)}</pre></details>`
}
function inputCard(record,job,position) {
  const {index,side,text,tool,toolSpec,files,material}=job
  const label=record.proposal?'当前副本':record.pair?(side==='baseline'?'原版':'副本'):sides[side]
  const supply=record.pair || side==='withSkill'
  const listing=supply?['SKILL.md',...(files||[]).filter(f=>f!=='SKILL.md')].join('、'):'仅题目与共同指令'
  const c=record.cases[index]
  const advice=side==='withSkill' && position!=null && record.advice?.[index]
  const omitted=advice?.matched?advice.recommended.filter(f=>!files.includes(f)):[]
  return `<div class="ev-send"><b>${position!=null?position+1+'　':''}${h(c.name)} · ${label}</b>
    ${position!=null?`<p>${h(c.prompt)}</p>`:hint(submission(c[side])+' · '+(job.verified?'当次有输入回执':'无完整输入回执')+
      (tool?(job.loaded?' · 有工具读取记录':' · 未确认读取材料'):''))}
    ${hint((tool?'按需可读 · ':supply?'直接附送 · ':'')+listing)}
    ${omitted.length?alert('本题未带建议附件 '+omitted.join('、')+'。'+advice.reason):''}
    ${advice?.missing?.length?alert('当前缺失或不可用 '+advice.missing.join('、')):''}
    ${fold((position==null && e.inputs?.source==='reconstructed'?'按摘要复原的任务输入':'完整任务输入')+' · '+n(Array.from(text).length)+' 字符',text)}
    ${tool?fold('只读工具说明',toolSpec?JSON.stringify(toolSpec,null,2):tool)+
      fold('调用后返回的完整材料 · '+n(Array.from(material).length)+' 字符',material):''}</div>`
}
function commonInstructions(parts) {
  return parts?.length?fold('共同指令',parts.join('\n\n')):''
}
function preview() {
  const p=e.preview, resume=!!p.resumeId, copy=p.pair||p.proposal
  const heading=resume?'确认续跑范围':p.proposal?'确认改写请求':p.pair?'确认原版与副本':'确认发送内容'
  const complete=p.inputs?.length===p.tasks && p.common?.length && p.inputs.every(x=>x.text && (!x.tool||x.material))
  const supply=p.pair || p.inputs?.some(job=>job.side==='withSkill')
  return `<section class="card ev-pane ev-preview">
    <div class="ev-head"><h3>${heading}</h3>${badge(app.db.demo?'仅演示':'尚未发送','teal')}</div>
    <div class="ev-summary"><b>${h(p.skill.name)}${copy?' · 副本 v'+copy.version:''}</b>
      <span>${h(p.model)} · ${h(p.effort)} · ${supply?h(modes[p.mode]):'仅对照组'} · ${p.tasks} 个任务</span></div>
    ${resume?hint('只补发下面列出的任务。沿用原记录的题目和模型，保留之前的回答、片段和复核。'):''}
    ${p.proposal?hint('只附副本正文和改进目标。生成结果保存在报告中，不执行代码、不改文件。'):
      hint('每个任务使用独立会话，按下列顺序执行。'+(supply?limits[p.mode]:''))}
    ${complete?p.inputs.map((job,j)=>inputCard(p,job,j)).join('')+commonInstructions(p.common):
      alert('缺少完整的发送内容，已暂停确认。请返回后重新预览。')}
    ${p.masked?alert('已遮盖部分疑似敏感信息，请展开核对其余正文。'):''}
    ${app.db.demo ? alert('演示到此结束。演示库不会发起模型调用。','neutral') :
      alert('确认后将通过本机 Codex 把上述内容发送给 OpenAI，占用 ChatGPT 额度。工具读取或服务重试可能产生额外请求，请先核对隐私信息。')}
    ${hint('核对标准、检查词、备注和历史原答不发送。'+(app.db.demo?'':'首次确认的输入快照和原答保存在本机，删除报告时一并删除。'))}
    <div class="ev-end">${btn(resume?'取消并返回原报告':copy?'取消并返回副本':'取消并返回修改','ArrowLeft','ev-edit')}
    ${app.db.demo||!complete||!p.token?'':btn((resume?'确认续跑 ':'确认发送并运行 ')+p.tasks+' 个任务','Play','ev-start',null,'primary')}</div></section>`
}

function inputHistory(r) {
  const data=e.inputs
  const toggle=link(data?'收起首次输入':'核对首次输入','ev-inputs',r.id,'FileText')
  if(!data)return toggle
  const title={saved:'首次确认时的快照',reconstructed:'旧记录 · 按摘要复原',unavailable:'未找到可靠输入'}
  return `<div class="ev-inputs">${toggle}
    <h4>${h(title[data.source])}</h4>${hint(data.note)}
    ${data.source!=='unavailable'?data.inputs.filter(job=>job.index===e.index).map(job=>inputCard(r,job)).join('')+
      commonInstructions(data.common):''}</div>`
}

function progressLink(last) {
  return `<button class="ev-running card"${action('ev-report',last.id)}>${ico('CirclePlay',18)}
    <span class="grow">${h(last.skill)} 正在评测 · ${h(last.step)}</span><b>${last.done} / ${last.tasks}</b>${ico('ChevronRight')}</button>`
}
function historyPage() {
  if(!e.history.length) return empty('History','还没有评测记录','只有在本机确认运行后，才会在这里保存首次原答。',
    btn('准备评测','Plus','ev-back'))
  return `<section class="card ev-history">${e.history.map(r=>
    `<button${action('ev-report',r.id)}><div class="grow"><b>${h(r.skill)}</b><small>${h(stamp(r.started))} · ${h(r.model)} · ${h(method(r))}</small></div>
    <span>${badge(labels[r.state],r.state==='completed'?'teal':'warn')}
    <small>完成 ${r.done}/${r.tasks} 项${r.remaining?' · '+r.remaining+' 项未发送':''} · 已复核 ${r.reviewed} 题</small></span>${ico('ChevronRight')}</button>`).join('')}</section>
    ${e.more?small('加载更早的记录','ev-more'):''}
    ${hint('评测记录保存在本机 SkillShelf 目录。退出后不会自动重跑。')}`
}
function tokenDelta(r) {
  const pairs=r.cases.filter(c=>c.comparable && [c.baseline,c.withSkill].every(s=>s.state==='done' && usageOf(s)?.inputTokens!=null))
  if(!pairs.length)return ''
  const sum=k=>pairs.reduce((a,c)=>a+c[k].usage.inputTokens,0)
  const a=sum('baseline'), b=sum('withSkill')
  const delta=a===b?'两组相同':(b>a?'增加 ':'减少 ')+n(Math.abs(b-a))
  return hint(pairs.length+' 道可比题的输入 Token 合计　未提供 '+n(a)+'，提供后 '+n(b)+'，'+delta+
    '。包含缓存输入和工具往返，不能直接换算费用。')
}
function usageLine(r,runs,done) {
  const submitted=runs.filter(sent)
  const uncertain=runs.filter(x=>!sent(x) && !unsent(x) && (x.thread || !active(r)))
  const lines=[(uncertain.length?'已确认发送 ':'已发送 ')+submitted.length+' / '+r.tasks,'已完成 '+done+' / '+r.tasks+' 个任务']
  if(uncertain.length)lines.push(uncertain.length+' 项发送状态不明')
  const totals=submitted.filter(x=>x.state==='done' && receipt(x))
  const missing=submitted.length-totals.length
  if(totals.length) {
    const total=totals.reduce((sum,x)=>sum+x.usage.totalTokens,0)
    lines.push((missing || uncertain.length || done!==r.tasks?'已知小计 ':'合计 ')+n(total)+' tokens')
  }
  if(missing)lines.push(missing+(active(r)?' 项等待用量回执':' 项用量未知'))
  return lines.join(' · ')
}
function resumeAction(r,runs) {
  if(app.db.demo || app.db.readOnly || r.proposal || !['failed','interrupted','stopped'].includes(r.state))return ''
  const count=runs.filter(unsent).length
  if(!count)return ''
  return `<div class="ev-confirm ev-resume"><span>先核对连接和原材料，确认后只补发未开始的任务。</span>
    ${small('预览未发送的 '+count+' 项','ev-resume',r.id,'ArrowRight')}</div>`
}
function answer(out,supply) {
  const usage=usageOf(out)
  const label=e.report.pair?(supply?'副本':'原版'):e.report.proposal?'Codex 修订稿':supply?'提供技能':'不提供技能'
  supply=supply||!!e.report.pair
  const cost=receipt(out)?' · '+(out.state==='done'?'':'中途回执 ')+n(usage.totalTokens)+' tokens':
    sent(out) && out.state!=='running'?' · 用量未知':''
  const delivery=supply ? out.loaded ? (e.report.mode==='optional'?'已读取正文':'正文已附上') :
    out.state==='done'?'未读取':'等待确认' : out.verified?'仅题目':'对照组'
  const terms=Object.entries(out.checks||{}).map(([term,hit])=>badge((hit?'已出现 · ':'未出现 · ')+term,hit?'teal':'')).join('')
  const trace=[
    out.model?'客户端返回模型　'+out.model:'',
    out.version?'Codex CLI　'+out.version:'',
    out.isolated?'隔离会话　已确认 · 无继承指令和内置工具':'',
    out.verified?'输入回执　与预览一致':'',
    out.thread?'会话　'+out.thread:'',
    out.turn?'任务　'+out.turn:'',
    usage?[['输入',usage.inputTokens],['已缓存',usage.cachedInputTokens],['输出',usage.outputTokens]]
      .filter(([,num])=>num!=null).map(([label,num])=>label+' '+n(num)).join(' · '):''
  ].filter(Boolean)
  return `<div class="ev-answer ${supply?'supplied':''}"><div class="ev-head">
    <b>${label}</b>${badge(delivery,supply && out.loaded?'teal':'')}</div>
    <small>${h(out.state==='skipped'?submission(out):labels[out.state])}${out.elapsed!=null?' · '+h(out.elapsed)+' 秒':''}${cost}</small>
    ${out.error?hint(out.error):''}
    ${out.answer?`<pre>${h(out.answer)}</pre>`:out.partial?fold('查看未完成的片段',out.partial):''}
    ${terms?`<div class="ev-terms">${terms}</div>`:''}
    ${trace.length?fold('查看执行证据',trace.join('\n')):''}</div>`
}
function conclusion(report) {
  const counts=Object.fromEntries(Object.keys(grades).map(v=>[v,report.cases.filter(c=>c.review===v).length]))
  const eligible=report.cases.filter(c=>c.comparable)
  if(active(report))return report.step
  if(report.proposal)return report.state==='completed'?'修订稿已生成。副本和安装文件都没有变化。':'修订未完成，保留收到的内容。'
  if(!eligible.length)return '暂无可比结果。先查看读取证据和中断原因。'
  const pending=eligible.filter(c=>!c.review).length
  if(pending)return '还有 '+pending+' 道可比较的题目待你判断。'
  // A saved review is historical. Only the lifecycle view validates today's material and receipts.
  const labels=report.pair?['副本更好','原版更好']:['提供后更好','提供后更差']
  const summary='本次人工复核 · '+labels[0]+' '+counts.better+'，相近 '+counts.same+'，'+labels[1]+' '+counts.worse+
    (counts.invalid?'，无法判断 '+counts.invalid:'')
  if(report.pair)return summary+'。两侧都提供了技能，仅比较本轮方案。'
  if(report.state!=='completed'||eligible.length!==report.cases.length||counts.invalid||eligible.length<2)
    return summary+'。证据有限，暂不下结论。'
  return summary+'。仅代表本次原题和材料。'
}
// Conflicting drafts stay in this window and never become the saved verdict implicitly.
const reviewDrafts=new Map()
const reviewKey=()=>e.report.id+'/'+e.index
function selectReview(index) {
  e.index=index
  e.note=reviewDrafts.get(reviewKey())?.note ?? e.report.cases[index]?.note ?? ''
  e.saved=false
}
function review(c) {
  const names=e.report.pair?{...grades,better:'副本更好',worse:'原版更好'}:grades
  const opts=c.comparable?Object.entries(names):[['invalid',grades.invalid]]
  const draft=reviewDrafts.get(reviewKey())
  const selected=draft?.review ?? c.review
  const status=draft?.error?alert(draft.error+' 草稿已保留在当前窗口。'):
    draft?hint('当前已保存的判断为「'+(names[c.review]||'待复核')+'」，备注为「'+(c.note||'无')+'」。请核对下方草稿。'):''
  return `<section class="ev-review"><h4>${draft?'你的草稿 · 尚未保存':'你的判断'}</h4>
    ${draft?`<div role="alert">${status}</div>`:''}
    ${c.rubric ? `<p>${h(c.rubric)}</p>`:hint('判断哪份更能完成任务。回答长度和 Token 数不代表质量。')}
    <div class="ev-terms">${opts.map(([key,label])=>btn(label,null,'ev-grade',key,
      'small'+(selected===key?' chosen':''),`aria-pressed="${selected===key}"`)).join('')}</div>
    <div class="ev-head"><input type="text" id="ev-note" aria-label="复核备注" value="${h(e.note)}" maxlength="1000" placeholder="可选，记下理由或需要复测的地方">
      ${draft?.error?small('重新加载本题','ev-review-reload'):draft?
        small('保留已存结果','ev-review-discard')+small('保存我的草稿','ev-note'):
        small(e.saved?'已保存':'保存备注','ev-note')}</div></section>`
}
async function editReview(actionName,id) {
  const key=reviewKey(), draft=reviewDrafts.get(key), report=e.report, index=e.index
  const cur=report.cases[index]
  if(actionName==='ev-review-discard') {
    reviewDrafts.delete(key)
    selectReview(index)
    return
  }
  const selected=draft?.review ?? cur.review ?? ''
  const review=actionName==='ev-grade'?(id===selected?'':id):selected
  if(draft && actionName==='ev-grade') {
    draft.review=review
    return
  }
  const reload=actionName==='ev-review-reload'
  if(draft?.error && !reload)return
  const expected={review:cur.review||'',note:cur.note||''}, note=e.note
  const seq=visit
  e.busy=reload?'正在读取最新复核…':'正在保存复核…'
  $('#ev-note').disabled=true
  try {
    const result=reload?await api('eval-report',{id:report.id}):
      await api('eval-review',{id:report.id,index,review,note,expected})
    if(reload)draft.error=''
    else {
      reviewDrafts.delete(key)
      notify()
    }
    if(seq!==visit || e.report!==report)return
    e.report=result
    selectReview(index)
    e.saved=actionName==='ev-note'
  } catch(err) {
    reviewDrafts.set(key,{review,note,error:err.message})
    e.saved=false
  } finally {
    if(seq===visit)e.busy=''
  }
}
function report() {
  const r=e.report
  const c=r.cases[e.index]
  const runs=runsOf(r)
  const done=runs.filter(x=>x.state==='done').length
  const live=active(r)
  const resumed=(r.resumptions || []).map(s=>'\n'+stamp(s.started)+' 续跑 '+s.jobs.length+' 项 · 上次'+
    labels[s.state]+(s.error?'　'+s.error:'')).join('')
  const evidence='材料摘要　'+r.digest+'\n来源　'+(shortPath(r.skill.path)||'内置样题')+
    '\n文件　'+['SKILL.md',...r.files].join('、')+'\n方式　'+modes[r.mode]+'\n推理强度　'+r.effort+
    '\n时间　'+stamp(r.started)+'\n运行编号　'+r.id+resumed+
    (r.pair?'\n副本 v'+r.pair.version+'　'+r.pair.revision+r.pair.variants.map((v,i)=>'\n第 '+(i+1)+' 题副本　'+v.digest).join(''):'')
  return `<section class="card ev-pane ev-report">
    <div class="ev-head"><h3>${h(r.skill.name)}　${badge(labels[r.state],r.state==='completed'?'teal':'warn')}</h3>
      ${live?`<div class="ev-controls">${ib('RefreshCw','刷新评测进度','ev-report',r.id)}
      ${e.canStop?btn(r.state==='stopping'?'正在停止':'停止评测','CircleOff','ev-stop',r.id,'danger small',r.state==='stopping'?'disabled':''):''}</div>`:''}</div>
    <div class="ev-hint">${h(r.model)} · ${h(method(r))} · ${h(usageLine(r,runs,done))}</div>
    ${live?`<progress max="${r.tasks}" value="${done}"></progress>`:''}
    <div class="ev-conclusion" role="status"><span>${h(conclusion(r))}</span>
      ${!live && get(r.skill.id)?.kind==='skill'?link('查看当前价值建议','detail',r.skill.id,'ArrowUpRight'):''}</div>
    ${r.error?alert(r.error):''}
    ${resumeAction(r,runs)}
    ${live?'':r.pair?pairStats(r):tokenDelta(r)}
    ${!live && !r.proposal?copyLink(r):''}
    ${fold('材料与版本',evidence)}
    <div class="ev-tabs">${r.cases.map((v,i)=>btn((i+1)+'　'+v.name+(v.review?' · 已复核':''),null,'ev-index',String(i),
      'small'+(i===e.index?' chosen':''))).join('')}</div>
    <p class="ev-task">${h(c.prompt)}</p>
    ${c.reason?alert(c.reason):''}
    ${r.pair?pairFiles(r,e.index):''}
    ${!live?inputHistory(r):''}
    ${!r.proposal?hint(limits[r.mode]):''}
    ${r.proposal?answer(c.withSkill,true):`<div class="ev-grid ev-comparison">${answer(c.baseline,false)}${answer(c.withSkill,true)}</div>`}
    ${!live && !r.proposal && !app.db.readOnly?review(c):''}
    ${!live && !r.proposal && !r.pair?`<div id="ev-prior">${previous(c)}</div>`:''}
    ${e.deleting?alert('删除这份本机记录会同时删除首次输入快照、原答和复核。无法撤销。'):''}
    ${hint('原答按首次返回内容保存。Token 来自 Codex 回执，不能直接换算订阅费用。此处评测隔离环境下的文本效果，未执行配套脚本。')}
    ${live?'':`<div class="ev-end">${r.pair||r.proposal?copyLink(r):btn('沿用这组题另开评测','RotateCcw','ev-reuse')}
       ${r.proposal && r.state==='completed'&&!app.db.readOnly?btn('载入副本编辑器','Pencil','ev-up-load',null,'primary'):''}
       ${app.db.readOnly?'':e.deleting?small('取消删除','ev-delete')+btn('确认删除本机记录','Trash2','ev-remove',r.id,'danger'):
       ib('Trash2','删除这份评测记录','ev-delete')}</div>`}</section>`
}
function previous(c) {
  const prior=e.previous
  if(!prior)return hint('正在核对这道题的历史记录…')
  if(!prior.id)return hint('前 30 份记录中暂无材料、提供方式和这道原题均匹配的可比结果。')
  const old=prior.cases.find(item=>item.prompt===c.prompt && item.comparable)
  if(!old)return hint('此题暂无可比较的历史原答。')
  return `<details class="ev-fold"><summary>上次同题结果 · ${h(prior.model)} · ${h(stamp(prior.started))}</summary>
    ${hint('匹配相同的材料摘要、提供方式和原题。上次模型 '+prior.model+'，推理强度 '+prior.effort+
      '，Codex '+prior.version+'。单次差异不能证明模型退化。')}
    ${fold('上次未提供技能',old.baseline.answer)}${fold('上次提供技能',old.withSkill.answer)}
    ${link('打开上次完整记录','ev-report',prior.id,'History')}</details>`
}
function contents() {
  const copies=link('维护副本','ev-up-list',null,'Files')
  const nav=e.page==='setup'?copies+link('评测历史','ev-history',null,'History'):
    e.page==='maintenance'?copies+link('返回评测','ev-back',null,'ArrowLeft'):
    e.page==='report'?link('评测历史','ev-history',null,'History')+small('准备新评测','ev-back',null,'Plus'):
    e.page==='preview' && e.preview?.resumeId?link('返回原报告','ev-edit',null,'ArrowLeft'):
    e.page==='preview' && previewBack()==='maintenance'?link('返回副本','ev-edit',null,'ArrowLeft'):
    link('返回设置',e.page==='preview'?'ev-edit':'ev-back',null,'ArrowLeft')
  return `<div class="ev-nav"><span>${ico('GitCompareArrows',17)}${({setup:'设置任务',preview:'发送预览',history:'评测历史',report:'任务结果',maintenance:'技能维护'})[e.page]}</span>
      <div>${nav}</div></div>${e.error?alert(e.error):''}
      ${e.busy?`<div class="ev-loader card" role="status"><div class="loadline"></div>${h(e.busy)}</div>`:
      ({setup,preview,history:historyPage,report,maintenance:()=>maintenance(e)})[e.page]()}`
}
export function evaluationPage() {
  return `<div id="evaluation">${contents()}</div>`
}

async function choose(id, prior=null) {
  const seq=++request
  Object.assign(e,{id,options:null,files:[],cases:[],selecting:false,preview:null,page:'setup',error:'',deleting:false,replace:null})
  if(!id) { display();return }
  const data=await api('eval-options',{id})
  if(seq!==request)return
  e.options=data
  e.cases=[{...blank(),...data.presets[0]}]
  if(prior) {
    e.mode=prior.mode
    e.files=prior.files.filter(x=>data.references.includes(x))
    e.cases=prior.cases.map(({name,prompt,rubric,terms})=>({name,prompt,rubric,terms}))
    if(e.options.skill.hash!==prior.skill.hash||e.files.length!==prior.files.length ||
       prior.fingerprints && e.files.some(f=>prior.fingerprints[f]!==data.referenceInfo?.[f]?.digest))
      e.error='材料已有变化。仅沿用原题，附件以本次勾选为准，请在发送预览中重新确认。'
    else if(e.files.length && !prior.fingerprints)e.error='旧记录缺少逐份附件摘要，请核对本次实际附送内容。'
    if(!e.connection||e.connection.models.some(x=>x.name===prior.model))e.model=prior.model
    else e.error='原来的模型不在可选列表，请核对模型。'
  }
  display()
}
async function latest() {
  const status=await api('eval-status')
  e.last=status.latest
  e.canStop=status.canStop
}
async function historyRows(more=false) {
  const result=await api('eval-history',more?{before:e.history[e.history.length-1].id}:{})
  e.history=more?e.history.concat(result.records):result.records
  e.more=result.more
}
function watch() {
  clearTimeout(timer)
  if(app.page!=='evaluation' || !active(e.report) || e.page!=='report')return
  const id=e.report.id, seq=visit
  timer=setTimeout(async()=>{
    if(seq!==visit || app.page!=='evaluation' || e.page!=='report' || e.report?.id!==id)return
    try {
      await latest()
      if(seq!==visit || e.page!=='report' || e.report?.id!==id)return
      const runs=runsOf(e.report)
      if(!active(e.last)||e.last.id!==id||e.report.state!==e.last.state||e.report.step!==e.last.step||
          runs.filter(sent).length!==e.last.submitted||runs.filter(x=>x.state==='done').length!==e.last.done) {
        await showResult(id,false)
        if(!active(e.report))notify()
      } else watch()
    } catch(err) {message(err)}
  },1250)
}
async function findPrevious() {
  const {id,pair,proposal}=e.report, index=e.index, seq=request
  if(pair||proposal||active(e.report))return
  const prev=await api('eval-previous',{id,index})
  if(seq===request && e.page==='report' && e.report?.id===id && index===e.index) {
    e.previous=prev
    const section=$('#ev-prior')
    if(section)section.innerHTML=previous(e.report.cases[index])
  }
}
async function showResult(id, reset=true, copyIndex=-1) {
  clearTimeout(timer)
  const seq=++request
  const report=await api('eval-report',{id})
  if(seq!==request)return
  if(reset){
    e.index=Math.max(0,report.pair?.variants.findIndex(v=>v.index===copyIndex)??0)
    e.deleting=false
    e.saved=false
  }
  e.report=report
  selectReview(e.index)
  e.previous=e.inputs=null
  e.page='report'
  e.busy=''
  display(reset)
  if(active(report))watch()
  else await findPrevious()
}
export function enterEvaluation(key='', reportId='') {
  ++visit
  clearTimeout(timer)
  const seq=visit
  e.error=''
  e.busy='正在读取本机评测记录…'
  e.page='setup'
  e.preview=null
  ;(async()=>{
    await latest()
    if(visit!==seq || app.page!=='evaluation')return
    if(['maintain','copies','copy'].includes(key))
      await maintenanceAction(e,({maintain:'guide',copies:'list',copy:'open'})[key],reportId,display)
    else if(key==='report' && reportId)await showResult(reportId)
    else if(!key && active(e.last))await showResult(e.last.id)
    else if(key || !e.options)await choose(key || defaultId())
    e.busy=''
    display()
  })().catch(message)
}
function resetDraft() {
  ++visit
  ++request
  clearTimeout(timer)
  e.page='setup'
  e.preview=null
  e.deleting=false
  e.replace=null
}
function editedQuestions() {
  const presets=[blank(),...(e.options?.presets || [])]
  return e.cases.some(c=>!presets.some(p=>Object.keys(blank()).every(k=>c[k]===(p[k]||''))))
}
export async function evaluationAction(actionName,id) {
  if(e.busy)return
  e.error=''
  try {
    if(actionName==='ev-up-choose')actionName='ev-back'
    if(actionName.startsWith('ev-up-')){
      ++request
      clearTimeout(timer)
      await maintenanceAction(e,actionName.slice(6),id,display)
      return
    }
    if(['ev-select','ev-three'].includes(actionName) && editedQuestions()) {
      e.replace={actionName,id}
      display(true)
      return
    }
    if(actionName==='ev-replace' && e.replace) {
      actionName=e.replace.actionName
      id=e.replace.id
    }
    e.replace=null
    switch(actionName) {
      case 'ev-keep':
        e.selecting=false
        break
      case 'ev-choose':
        e.selecting=!e.selecting
        display()
        $('#ev-search')?.focus()
        return
      case 'ev-select':
        await choose(id)
        break
      case 'ev-mode':
        e.mode=id
        break
      case 'ev-add':
        if(e.cases.length<3)e.cases.push(blank())
        display()
        $('#ev-prompt-'+(e.cases.length-1))?.focus()
        return
      case 'ev-drop':
        if(e.cases.length>1)e.cases.splice(Number(id),1)
        else e.cases=[blank()]
        break
      case 'ev-three':
        e.cases=e.options.presets.slice(0,3).map(v=>({...blank(),...v}))
        break
      case 'ev-connect': {
        e.busy='正在核对 ChatGPT 登录、模型和额度…'
        e.connection=null
        display()
        const c=await api('eval-connect')
        e.connection=c
        if(!c.models.some(v=>v.name===e.model)) {
          if(e.model)e.error='之前的模型已不可用，请核对当前选择后再继续。'
          e.model=(c.models.find(v=>v.default)||c.models[0]).name
        }
        break
      }
      case 'ev-preview':
        e.preview=await api('eval-preview',{skillId:e.id,mode:e.mode,cases:e.cases,files:e.files,model:e.model,
          fingerprints:fingerprints(e.options,e.files)})
        e.page='preview'
        break
      case 'ev-resume': {
        const seq=++request
        e.busy='正在检查 Codex 连接和原材料，尚未发送题目…'
        e.connection=null
        display(true)
        await api('eval-connect')
        if(seq!==request || e.report?.id!==id)return
        const plan=await api('eval-resume-preview',{id})
        if(seq!==request || e.report?.id!==id)return
        e.preview=plan
        e.page='preview'
        e.deleting=false
        break
      }
      case 'ev-edit': {
        const token=e.preview?.token
        e.page=previewBack()
        e.preview=null
        if(token)await api('eval-cancel',{token})
        break
      }
      case 'ev-start': {
        if(e.page!=='preview'||app.db.demo||!e.preview?.token)throw Error('请先核对发送预览。')
        const token=e.preview.token
        e.busy='正在创建对照任务…'
        display()
        const current=await api('eval-start',{token,confirm:true})
        e.preview=null
        e.canStop=true
        e.last=current
        notify()
        await showResult(current.id)
        return
      }
      case 'ev-stop':
        e.last=await api('eval-stop',{id})
        notify()
        await showResult(id,false)
        return
      case 'ev-back':
        resetDraft()
        await latest()
        if(!e.options)await choose(defaultId())
        break
      case 'ev-history':
        clearTimeout(timer)
        ++visit
        await historyRows()
        e.page='history'
        break
      case 'ev-more':
        await historyRows(true)
        break
      case 'ev-report': {
        const [key,index]=id.split('/case/')
        await latest()
        await showResult(key,true,Number(index))
        return
      }
      case 'ev-inputs': {
        if(e.inputs){e.inputs=null;break}
        const seq=request, current=()=>seq===request && app.page==='evaluation' && e.page==='report' && e.report?.id===id
        try {
          const data=await api('eval-inputs',{id})
          if(!current())return
          e.inputs=data
        } catch(err) {
          if(current())throw err
          return
        }
        break
      }
      case 'ev-reuse': {
        const r=e.report
        resetDraft()
        await latest()
        await choose(r.skill.id,r)
        break
      }
      case 'ev-index':
        selectReview(Number(id))
        e.previous=null
        display()
        await findPrevious()
        return
      case 'ev-grade':
      case 'ev-note':
      case 'ev-review-discard':
      case 'ev-review-reload':
        await editReview(actionName,id)
        display()
        return
      case 'ev-delete':
        e.deleting=!e.deleting
        break
      case 'ev-remove':
        await api('eval-remove',{id,confirm:true})
        for(const key of reviewDrafts.keys())if(key.startsWith(id+'/'))reviewDrafts.delete(key)
        e.report=e.previous=e.inputs=e.last=null
        e.deleting=false
        e.page='history'
        await historyRows()
        notify()
        break
    }
    e.busy=''
    display(['ev-preview','ev-resume','ev-edit','ev-history','ev-back','ev-reuse'].includes(actionName))
  } catch(err) {
    if(actionName==='ev-start' && e.preview){e.page=previewBack();e.preview=null}
    if(actionName==='ev-preview' && err.message.includes('检查 Codex 连接'))e.connection=null
    message(err)
  }
}
document.addEventListener('input',event=>{
  const target=event.target
  if(!target.closest('#evaluation'))return
  if(target.id==='ev-note'){
    e.note=target.value
    e.saved=false
    const draft=reviewDrafts.get(reviewKey())
    if(draft)draft.note=e.note
    else $('[data-do=ev-note] span').textContent='保存备注'
  }
  if(target.id==='ev-search')$('#ev-choices').innerHTML=choiceList(target.value)
  const node=target.closest('.ev-question')
  if(node && target.dataset.field)e.cases[Number(node.dataset.index)][target.dataset.field]=target.value
})
document.addEventListener('change',event=>{
  const target=event.target
  if(!target.closest('#evaluation'))return
  if(target.id==='ev-model'){e.model=target.value;display()}
  if(target.id==='ev-preset' && target.value!=='none') {
    const preset=e.options.presets[Number(target.value.slice(1))]
    const existing=e.cases.findIndex(v=>v.prompt===preset.prompt)
    const free=e.cases.findIndex(v=>!v.prompt.trim())
    if(existing>=0) e.error='这道题已经在列表中。'
    else if(free<0 && e.cases.length===3)e.error='最多三题，请先移除一道。'
    else {
      e.error=''
      e.cases[free<0?e.cases.length:free]={...blank(),...preset}
    }
    display()
  }
  if(target.dataset.evFile!=null){
    const file=e.options.references[Number(target.dataset.evFile)]
    if(target.checked && e.files.length>=5){target.checked=false;message(new Error('最多添加 5 份参考资料。'));return}
    e.files=target.checked?[...e.files,file]:e.files.filter(f=>f!==file)
    $('#ev-file-count').textContent=e.files.length
  }
})

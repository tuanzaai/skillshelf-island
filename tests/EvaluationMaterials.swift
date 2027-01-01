// Run from the project root with swift tests/EvaluationMaterials.swift.
// This offscreen WebKit view talks only to the temporary, simulated evaluation host.
import AppKit
import WebKit

let host = Process()
let pipe = Pipe()
host.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
host.arguments = ["-B", "tests/evaluation_host.py"]
host.standardOutput = pipe
try host.run()

func finish(_ message: String, code: Int32) -> Never {
    if host.isRunning { host.terminate() }
    host.waitUntilExit()
    print(message)
    exit(code)
}

let line = String(decoding: pipe.fileHandleForReading.availableData, as: UTF8.self)
    .trimmingCharacters(in: .whitespacesAndNewlines)
guard let origin = URL(string: line), origin.host == "127.0.0.1", origin.path == "/" else {
    finish("Test fixture unavailable", code: 2)
}
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let page = WKWebView(frame: NSRect(x: 0, y: 0, width: 390, height: 866), configuration: config)

@MainActor func check(_ name: String, path: String = "", _ script: String) async throws {
    let base = path.isEmpty ? origin : origin.appendingPathComponent(path)
    page.load(URLRequest(url: URL(string: "#evaluation", relativeTo: base)!.absoluteURL))
    let ready = "location.pathname==='\(base.path)' && !!document.querySelector('#ev-prompt-0')"
    for _ in 0..<100 {
        if (try? await page.evaluateJavaScript(ready)) as? Bool == true { break }
        try await Task.sleep(nanoseconds: 100_000_000)
    }
    let run = """
    const get=q=>document.querySelector(q), all=q=>[...document.querySelectorAll(q)]
    const has=s=>document.body.innerText.includes(s)
    const expect=(ok,label)=>{if(!ok)throw Error(label)}
    const fit=()=>expect(innerWidth===390 && document.body.scrollWidth<=innerWidth,'mobile overflow')
    const pause=ms=>new Promise(done=>setTimeout(done,ms))
    async function until(test,label) {
      for(let i=0;i<120;i++){if(test())return;await pause(100)}
      throw Error(label)
    }
    async function press(action,id){
      const q='[data-do="'+action+'"]'+(id?'[data-id="'+id+'"]':'')
      await until(()=>get(q)&&!get(q).disabled,'missing '+q)
      get(q).click()
      await pause(100)
    }
    const box=(selector,name)=>all(selector).find(el=>el.closest('label').textContent.includes(name))
    const calls=[], original=window.fetch.bind(window)
    window.fetch=(path,...args)=>{calls.push(path.split('/').pop());return original(path,...args)}
    const count=action=>calls.filter(x=>x===action).length
    try {
      expect(\(ready),'wrong fixture')
      \(script)
      fit()
      return 'ok'
    } catch(e){ return String(e) }
    """
    let result = try await page.callAsyncJavaScript(run, arguments: [:], in: nil, contentWorld: .page) as? String
    guard result == "ok" else { finish("FAIL \(name) \(result ?? "no result")", code: 1) }
    print("PASS \(name)")
}

DispatchQueue.main.asyncAfter(deadline: .now() + 100) { finish("WebKit timeout", code: 2) }
Task { @MainActor in
    do {
        try await check("per-question materials and saved inputs", """
            document.documentElement.dataset.theme='dark'
            await press('ev-up-guide')
            await until(()=>get('[data-up-preset]'),'guide')
            get('[data-up-preset]').click()
            for(const name of ['review-no-write','skip-question','traditional-prd-only'])
              box('[data-up-preset]',name).click()
            for(const name of ['prd-template.md','self-check.md'])box('[data-up-file]',name).click()
            await press('ev-up-create')
            await until(()=>get('.up-case'),'copy')
            const product=i=>box('[data-up-case="'+i+'"]','product.md')
            expect(!product(0).checked && !get('[data-up-index]').checked,'silent selection')
            expect(has('只读评审') && has('退票梳理') && has('博客 PRD'),'calibrated labels')
            get('.up-files').open=true
            product(0).click()
            fit()
            await press('ev-up-save')
            await until(()=>has('副本 v2'),'save')
            expect(!get('.up-origin').innerText.includes('product.md'),'changed original')
            expect(product(0).checked && !product(2).checked,'per-question choice')
            await press('ev-up-connect')
            await until(()=>get('#ev-model'),'connection')
            expect(get('#ev-model').value==='fixture-only','unexpected client')
            for(const q of all('[data-up-index]'))if(!q.checked)q.click()
            await press('ev-up-pair')
            await until(()=>get('[data-do=ev-start]'),'preview')
            const rows=all('.ev-send'), input=all('.ev-send pre').map(x=>x.textContent)
            expect(rows.length===6 && input.every(x=>x.startsWith('<skill>')&&x.includes('</skill>')),'preview')
            expect(input[0].includes('复测用虚构模板')&&!input[0].includes('虚构需求与评审指南'),'original')
            expect(input[1].includes('虚构需求与评审指南')&&!input[1].includes('复测用虚构模板'),'candidate')
            expect(rows[2].innerText.includes('副本')&&rows[3].innerText.includes('原版'),'alternating order')
            expect(has('未带建议附件'),'manual override warning')
            fit()
            await press('ev-edit')
            expect(count('eval-start')===0 && count('eval-cancel')===1,'cancelled preview')
            await press('ev-up-pair')
            await press('ev-start')
            await until(()=>has('已完成 6 / 6')&&get('[data-do=ev-inputs]'),'simulated replies')
            expect(has('<em>不可执行</em>')&&!get('.ev-answer em'),'escaped answer')
            await press('ev-inputs')
            await until(()=>get('.ev-inputs'),'history')
            for(const i of [0,1,2]){
              await press('ev-index',String(i))
              const saved=all('.ev-inputs .ev-send pre')
              expect(saved.length===2&&saved.every((v,j)=>v.textContent===input[2*i+j]),'snapshot '+i)
              fit()
            }
            await press('ev-up-open')
            await until(()=>has('3 / 3 题已有对照'),'coverage')
            all('.up-case [data-do=ev-report]')[2].click()
            await until(()=>get('.ev-task')?.innerText.includes('练习二'),'wrong case linked')
            await press('ev-up-open')
            await until(()=>get('.up-case'),'reopen copy')
            product(0).click()
            await press('ev-up-save')
            await until(()=>has('副本 v3')&&has('0 / 3 题已有对照'),'stale coverage')
            await press('ev-report')
            await press('ev-up-open')
            await until(()=>has('历史版本'),'historical copy')
            expect(has('历史版本')&&get('#up-body').readOnly&&product(0).checked,'changed historical copy')
        """)

        try await check("optional materials and interrupted run", """
            await press('ev-select','built-in-sample')
            await press('ev-mode','optional')
            await press('ev-connect')
            await until(()=>get('#ev-model'),'optional connection')
            expect(get('#ev-model').value==='fixture-only','unexpected client')
            await press('ev-preview')
            await until(()=>get('[data-do=ev-start]'),'optional preview')
            const jobs=all('.ev-send')
            expect(jobs.length===2 && has('只读工具说明'),'optional preview')
            const inputs=jobs[1].querySelectorAll('pre')
            expect(inputs.length===3 && !inputs[0].textContent.includes('<skill>'),'material attached unconditionally')
            await press('ev-start')
            await until(()=>has('已发送 1 / 2'),'first turn')
            await press('ev-stop')
            await until(()=>has('已停止')&&get('[data-do=ev-resume]'),'stop')
            await press('ev-resume')
            await until(()=>get('[data-do=ev-start]'),'resume preview')
            expect(all('.ev-send').length===1 && has('只读工具说明') && !has('不提供技能'),'resume order')
            await press('ev-edit')
            expect(count('eval-cancel')===1 && count('eval-start')===1,'resume cancelled')
            await press('ev-resume')
            await press('ev-start')
            await until(()=>has('部分完成') && has('已发送 2 / 2'),'resumed')
            await press('ev-inputs')
            await until(()=>get('.ev-inputs'),'optional history')
            expect(has('查看未完成的片段') && !get('[data-do=ev-resume]') && has('有工具读取记录'),'preserve first attempt')
        """)
        try await check("demo preview", path: "demo", """
            const prompt=get('#ev-prompt-0')
            prompt.value='演示题'
            prompt.dispatchEvent(new Event('input',{bubbles:true}))
            await press('ev-preview')
            await until(()=>has('演示到此结束'),'demo preview')
            expect(all('.ev-send').length===2 && !get('[data-do=ev-start]'),'demo sending')
            await press('ev-edit')
            expect(!count('eval-connect')&&!count('eval-start')&&!count('eval-cancel'),'demo token')
        """)
        finish("PASS offscreen evaluation", code: 0)
    } catch { finish("FAIL \(error)", code: 1) }
}
app.run()

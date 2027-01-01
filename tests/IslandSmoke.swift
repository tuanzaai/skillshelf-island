import AppKit
import WebKit

// Uses the packaged sample server and the same AppKit panels as the shipping binary.
// No model turns or accessibility/screen-recording permissions are required.
@main
final class IslandSmoke: NSObject, NSApplicationDelegate {
    private let server = Process()
    private var controller: IslandController!
    private let liveCheck = CommandLine.arguments.contains("--live-readonly")
    private let evalCheck = CommandLine.arguments.contains("--eval-fixture")
    private let preflight = CommandLine.arguments.contains("--eval-preflight")
    private let screenshots = ProcessInfo.processInfo.environment["SHELF_SNAPSHOTS"]
    private var openedLibrary = false
    private var lastLibraryURL: URL?
    private var status: Int32 = 1

    static func main() {
        let app = NSApplication.shared
        let test = IslandSmoke()
        app.setActivationPolicy(.accessory)
        app.delegate = test
        app.run()
        exit(test.status)
    }
    private func finish(_ error: String?) {
        if let error { fputs("FAIL: \(error)\n", stderr) }
        else { status = 0; print("PASS: native island") }
        controller?.stop()
        if server.isRunning { server.terminate() }
        NSApp.stop(nil)
        NSApp.postEvent(NSEvent.otherEvent(with:.applicationDefined, location:.zero, modifierFlags:[],
            timestamp:0, windowNumber:0, context:nil, subtype:0, data1:0, data2:0)!, atStart:true)
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        let path = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
            .appendingPathComponent("dist/SkillShelf Island.app/Contents/Resources")
        let pipe = Pipe()
        server.executableURL = URL(fileURLWithPath:"/usr/bin/python3")
        server.currentDirectoryURL = CommandLine.arguments.contains("--source") ?
            URL(fileURLWithPath: FileManager.default.currentDirectoryPath) : path
        server.arguments = ["-B","server.py","--desktop",liveCheck ? "--read-only" : "--demo","--port","0"]
        if preflight {
            guard !liveCheck && !evalCheck else { return finish("choose one evaluation mode") }
            server.arguments=["-B","server.py","--desktop","--port","0"]
        }
        if evalCheck {
            let host=URL(fileURLWithPath:FileManager.default.currentDirectoryPath)
                .appendingPathComponent("tests/evaluation_host.py")
            server.arguments=["-B",host.path]
        }
        server.standardOutput = pipe
        do { try server.run() } catch { return finish(error.localizedDescription) }
        let line = String(decoding:pipe.fileHandleForReading.availableData,as:UTF8.self)
            .trimmingCharacters(in:.whitespacesAndNewlines)
        let sample = !liveCheck && !evalCheck && !preflight
        guard let base = URL(string:line), base.host=="127.0.0.1", base.path==(sample ? "/demo" : "/") else {
            return finish("isolated server did not start")
        }
        controller = IslandController(base:base,demoOnly:sample,testing:!liveCheck)
        controller.openLibrary = { [weak self] url in
            self?.lastLibraryURL = url
            self?.openedLibrary = url.path=="/demo"
        }
        controller.start()
        DispatchQueue.main.asyncAfter(deadline:.now()+90){ self.finish("timeout") }
        Task { @MainActor in
            do {
                if preflight { try await self.connectionPreview(base) }
                else if evalCheck { try await self.evaluationFlow() }
                else if liveCheck { try await self.checkLive() }
                else if CommandLine.arguments.contains("--evidence") {
                    try await self.waitForScope("sample")
                    try await self.checkEvidence()
                } else { try await self.run() }
                self.finish(nil)
            }
            catch { self.finish("\(error)") }
        }
    }
    private struct Failed: Error { let reason:String }
    private func require(_ flag: Bool,_ label: String) throws {
        if !flag { throw Failed(reason:label) }
    }
    @MainActor private func check(_ code: String, in view: WKWebView? = nil) async throws -> Any? {
        let method = """
        const find=q=>document.querySelector(q), key=(doIt,id)=>'[data-do="'+doIt+'"]'+(id?'[data-id="'+id+'"]':'');
        const text=()=>document.body.innerText, has=s=>text().includes(s);
        const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
        async function until(test,label) {
          const expires=Date.now()+20500;
          while (Date.now() < expires) { if (test()) return; await pause(60) }
          throw new Error(label+' '+text().slice(0,360));
        }
        async function press(a,b) {
          const q=key(a,b); await until(()=>find(q),'missing '+q);
          find(q).click(); await pause(50)
        }
        const field=v=>{const x=find('#query'); x.value=v; x.dispatchEvent(new Event('input',{bubbles:true}))};
        const assert=(ok,s)=>{if(!ok) throw new Error(s+' '+text().slice(0,400))};
        const waitHome=()=>until(()=>find('#query')&&!find('footer').hidden,'missing search');
        const report=()=>until(()=>has('客户端核对')&&!find('footer').hidden,'missing report');
        try {
        \(code)
        } catch(e) { return 'ERROR '+String(e) }
        """
        let val = try await (view ?? controller.web).callAsyncJavaScript(method, arguments:[:], in:nil, contentWorld:.page)
        if let error=val as? String,error.hasPrefix("ERROR") {
            throw Failed(reason:"panel visible=\(controller.expanded) " + (liveCheck || preflight ? String(error.prefix(55)) : error))
        }
        return val
    }
    @MainActor private func snapshot(_ label:String) async throws {
        try await Task.sleep(nanoseconds:200_000_000)
        let w=controller.web!
        let dim = try await w.evaluateJavaScript("[document.body.scrollWidth,innerWidth,document.getElementById('body').offsetHeight,innerHeight,document.getElementById('page').clientHeight]") as? [Int]
        guard let d=dim,d.count==5 else { throw Failed(reason:"no dimensions") }
        print(label,d)
        fflush(stdout)
        try require(d[0]<=d[1] && abs(d[2]-d[3])<4, "content outside window on "+label)
        try require(d[4] > (label=="home" ? 370 : 169), "panel content clipped on "+label)
        try await capture(w,label)
    }
    @MainActor private func capture(_ w: WKWebView,_ label:String) async throws {
        guard let folder=screenshots, !liveCheck && !preflight else { return }
        let config=WKSnapshotConfiguration()
        if w.frame.width>800 { config.snapshotWidth=NSNumber(value:760) }
        let snap=try await w.takeSnapshot(configuration:config)
        let bits=NSBitmapImageRep(data:snap.tiffRepresentation!)!
        try bits.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:folder).appendingPathComponent(label+".png"))
    }
    @MainActor private func waitForScope(_ name: String) async throws {
        let w=controller.web!
        for _ in 0..<160 {
            let ready = "document.documentElement.dataset.scope==='\(name)' && !!document.querySelector('#query')"
            if (try? await w.evaluateJavaScript(ready)) as? Bool == true { return }
            try await Task.sleep(nanoseconds:100_000_000)
        }
        throw Failed(reason:"load scope: "+name)
    }

    @MainActor private func checkLive() async throws {
        try await waitForScope("live")
        try require(controller.hasHotKey,"shortcut unavailable")
        _ = try await check("""
        await waitHome();
        assert(has('只读')&&!find('[role=switch]'),'must be read-only');
        assert(find('a[href="/#lifecycle"]') && find('a[href="/#usage//codex"]'),'read-only evidence links');
        await press('health'); await press('health-filter','all');
        assert(has('Skill 体检')&&has('重新体检')&&!find('[role=switch]'),'read-only health');
        await press('home');
        await press('verify'); await report();
        assert(has('相符')&&!has('未能确认'),'check live inventory');
        await press('home');
        setTimeout(()=>find('[data-do=swap]').click(),10);
        """)
        try await waitForScope("sample")
        _ = try await check("""
        await waitHome();assert(has('演示库')&&!find('[role=switch]'),'switch to read-only sample');
        setTimeout(()=>find('[data-do=swap]').click(),10);
        """)
        try await waitForScope("live")
        _ = try await check("await waitHome();assert(has('只读')&&!find('[role=switch]'),'back to live');")
        if controller.hasNotch {
            controller.changeHost()
            try require(!controller.hasNotch && !controller.expanded, "menu bar fallback")
            controller.toggle()
            try require(controller.expanded,"menu bar panel")
            controller.changeHost()
            try require(controller.hasNotch && !controller.expanded, "return to notch")
        }
        print("Read-only inventory, hotkey registration, host selection and safe data switching passed")
    }
    @MainActor private func expectView(_ view: WKWebView, _ js:String, _ label:String) async throws {
        for _ in 0..<65 {
            if (try? await view.evaluateJavaScript(js)) as? Bool == true { return }
            try await Task.sleep(nanoseconds:100_000_000)
        }
        throw Failed(reason:label)
    }
    @MainActor private func expectFullLibrary(_ view: WKWebView, count:Int) async throws {
        try await expectView(view,"document.querySelector('.agent-card.codex strong')?.textContent === '\(count)'",
            "Full library did not update count to \(count)")
    }
    @MainActor private func run() async throws {
        let w=controller.web!
        try await waitForScope("sample")
        let conf=WKWebViewConfiguration()
        conf.websiteDataStore=w.configuration.websiteDataStore
        let library=WKWebView(frame:NSRect(x:0,y:0,width:1120,height:810),configuration:conf)
        library.load(URLRequest(url:URL(string:"/demo",relativeTo:w.url)!.absoluteURL))
        _ = try await check("""
        await waitHome();
        assert(document.documentElement.dataset.scope==='sample' && !find('[data-do=swap]'),'must be isolated');
        assert(has('产品 PRD')&&has('个人已启用'),'missing demo entries');
        """)
        try await snapshot("home")
        try await expectFullLibrary(library,count:9)
        try await checkEvidence()
        _ = try await check("""
        await press('health');
        assert(has('引用路径已失效')&&has('访谈整理')&&!has('资料归档'),'active health scope');
        """)
        try await snapshot("health")
        _ = try await check("""
        await press('diagnosis');
        assert(has('SKILL.md 第')&&has('~/.codex/skills/review-notes/scripts/outline.py'),'missing path evidence');
        await press('recheck');await until(()=>has('引用路径已失效')&&!find('footer').hidden,'failed recheck');
        """)
        try await snapshot("evidence")
        _ = try await check("""
        assert(has('刚刚重新体检'),'missing refresh feedback');
        find('a[href*="#health/"]').click();await pause(150);
        """)
        guard let detailURL=lastLibraryURL, detailURL.path=="/demo",
            detailURL.fragment?.hasSuffix("/codex")==true else { throw Failed(reason:"health deep link") }
        openedLibrary=false
        let linked=WKWebView(frame:NSRect(x:0,y:0,width:390,height:800),configuration:conf)
        linked.load(URLRequest(url:detailURL))
        try await expectView(linked, "!!document.querySelector('#panel[open] .finding')", "load health from island")
        _ = try await check("""
        assert(find('#panel').innerText.includes('outline.py')&&find('#agentFilter').value==='codex','scope deep link');
        await press('close-panel');
        assert(location.hash==='#health'&&!find('#panel[open]'),'close linked report');
        """,in:linked)
        _ = try await check("""
        await press('health-return');await press('health-filter','all');
        assert(has('资料归档')&&has('找不到引用的脚本'),'show disabled health');
        await press('home');await waitHome()
        """)
        try await testReport(library,narrow:linked)
        try await expectFullLibrary(library,count:9)
        let sheet=w.window!
        try require(sheet.isVisible,"sheet hidden")
        if let camera=NSScreen.screens.compactMap({IslandGeometry.camera(on:$0)}).first {
            guard let cap=NSApp.windows.first(where:{$0.title=="SkillShelf 刘海"}) else { throw Failed(reason:"missing wings") }
            print("notch",cap.frame,"sheet",sheet.frame)
            try require(cap.isVisible && cap.frame.equalTo(camera.strip),"not aligned")
            try require(abs(sheet.frame.maxY-camera.strip.minY)<=1,"panel disconnected")
            try require(abs(sheet.frame.midX-camera.strip.midX)<=1,"panel not centered")
            let button=cap.contentView as! NSButton
            button.performClick(nil)
            try require(!controller.expanded && cap.isVisible,"did not collapse")
            button.performClick(nil)
            try require(controller.expanded,"did not reopen")
            if let event = NSEvent.keyEvent(with:.keyDown, location:.zero, modifierFlags:[],
                 timestamp:0, windowNumber:sheet.windowNumber, context:nil, characters:"\u{1b}",
                 charactersIgnoringModifiers:"\u{1b}", isARepeat:false, keyCode:53) {
                sheet.sendEvent(event)
                try require(!controller.expanded,"Escape did not collapse the sheet")
                button.performClick(nil)
            }
            if let out=screenshots {
                let view=cap.contentView!
                if let rep=view.bitmapImageRepForCachingDisplay(in:view.bounds) {
                    view.cacheDisplay(in:view.bounds,to:rep)
                    try rep.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:out).appendingPathComponent("cap.png"))
                }
            }
        }
        controller.collapse()
        controller.expand(search:true)
        _ = try await check("""
        await waitHome();await until(()=>document.activeElement===find('#query'),'keyboard focus');
        field('标');assert(has('标题助手'),'search by name'); field('');
        field('资料归档');await press('toggle');
        await until(()=>find('[data-do=apply]') && has('找不到引用的脚本'),'warn before enabling');
        await press('home');await waitHome();assert(has('个人已启用 9 /'),'warning preview changed count');
        await press('toggle');await until(()=>find('[data-do=apply]'),'no preview');
        assert(has('同名项目'),'no project warning');
        """)
        try await snapshot("preview")
        _ = try await check("""
        await press('apply'); await report();
        assert(has('项目版仍启用')&&has('已关闭'),'duplicate was hidden');
        """)
        try await snapshot("duplicate")
        try await expectFullLibrary(library,count:8)
        _ = try await check("""
        await press('home');await press('history');await press('undo');await press('apply');await report();
        await press('home');await waitHome();
        for (let i=0;i<3;i++) {
          await press('scenes');await press('scene','starter0');
          await until(()=>find('[data-do=apply]')&&!find('footer').hidden,'scene not ready');
          assert(has('应用后保留 2 项')&&has('产品 PRD')&&has('模型评测'),'preview targets');
          if(i<2) { await press('home');await waitHome();assert(has('个人已启用 9 /'),'cancel wrote config') }
        }
        """)
        // Dispatch a click in a different local window. Do not inject system events.
        let other=NSWindow(contentRect:NSRect(x:0,y:0,width:20,height:20),styleMask:.borderless,backing:.buffered,defer:false)
        let outside=NSEvent.mouseEvent(with:.leftMouseDown, location:.zero, modifierFlags:[],
            timestamp:0, windowNumber:other.windowNumber, context:nil, eventNumber:1, clickCount:1, pressure:1)!
        NSApp.sendEvent(outside)
        try require(!controller.expanded,"outside click did not collapse panel")
        controller.expand()
        _ = try await check("""
        await waitHome();assert(has('个人已启用 9 /')&&!find('[data-do=apply]'),'stale draft after reopen');
        await press('scenes');await press('scene','starter0');
        await until(()=>find('[data-do=apply]'),'missing scene preview');
        """)
        try await snapshot("scene")
        _ = try await check("""
        assert(has('应用后保留 2 项')&&has('产品 PRD')&&has('模型评测'),'missing scene targets');
        await press('apply');await report();
        await press('home');await waitHome();assert(has('个人已启用 2 /'),'scene mismatch');
        await press('start');await until(()=>find('[data-do=apply]'),'no temp preview');
        assert(has('飞书文档')&&has('飞书共享规则'),'missing dependency');
        """)
        try await snapshot("temporary")
        _ = try await check("""
        await press('apply');await report();await press('home');await waitHome();
        assert(has('个人已启用 4 /'),'temporary count');
        field('标题助手');await press('toggle');await press('apply');await report();await press('home');
        await press('end');await press('finish');await press('apply');await report();await press('home');
        assert(has('个人已启用 3 /') && has('标题助手'),'unrelated change lost');
        """)
        try await snapshot("restored")
        try await expectFullLibrary(library,count:3)
        _ = try await check("""
        await press('health');
        assert(has('本地检查未见异常')&&!has('访谈整理'),'stale health after scene');
        await press('health-filter','all');
        const doc=[...document.querySelectorAll('[data-do=diagnosis]')].find(r=>r.innerText.includes('飞书文档'));
        assert(doc,'missing doc');doc.click();await pause(60);
        assert(has('依赖技能已关闭')&&has('预览启用依赖'),'dependency detail');
        await press('toggle');await until(()=>has('飞书共享规则')&&find('[data-do=apply]'),'dependency preview');
        await press('home');await waitHome();assert(has('个人已启用 3 /'),'preview wrote configuration');
        """)
        _ = try await check("""
        for(const agent of ['claude','gemini']){
          await press('context');await press('agent',agent);await press('verify');await report();
          assert(has('相符')&&!has('未能确认'),'failed client '+agent);
          await press('home');
        }
        await press('context');await press('agent','codex');
        const anchor=document.querySelector('footer a[href="/demo"]');
        assert(anchor,'no library link');anchor.click();await pause(250);
        """)
        try require(openedLibrary,"link to full library")
    }
    // Follow real panel links in the temporary sample only. Marking a skill must
    // not change its agent switch, and all marks in this flow are reversible.
    @MainActor private func checkEvidence() async throws {
        try require(!liveCheck && !evalCheck && !preflight, "sample required")
        let config=WKWebViewConfiguration()
        config.websiteDataStore=controller.web.configuration.websiteDataStore
        _ = try await check("""
        await waitHome();assert(document.documentElement.dataset.scope==='sample','scope');
        const usage=find('a[href="/demo#usage//codex"]'), list=find('a[href="/demo#lifecycle"]');
        assert(usage && list && find('a[href="/demo#evaluation"]'),'missing evidence links');
        assert(document.body.scrollWidth<=innerWidth,'quick actions overflow');
        usage.click();await pause(200)
        """)
        guard let dashboard=lastLibraryURL, dashboard.path=="/demo", dashboard.fragment=="usage//codex" else {
            throw Failed(reason:"usage navigation")
        }
        let view=WKWebView(frame:NSRect(x:0,y:0,width:1210,height:905),configuration:config)
        view.load(URLRequest(url:dashboard))
        try await expectView(view,"!!document.querySelector('.usage-row:not(.data-head)')", "usage dashboard")
        _ = try await check("""
        await until(()=>find('.life-tokens'),'usage receipts');
        if(document.documentElement.dataset.theme!=='light') await press('theme')
        assert(find('[data-do=analytics][data-id=codex][aria-pressed=true]'),'analytics platform');
        assert(has('正文')&&has('资料')&&has('同轮')&&has('评测用量'),'separate evidence');
        assert(!find('[data-do=life-report]') && document.body.scrollWidth<=innerWidth,'sample isolation');
        """,in:view)
        try await capture(view,"usage-dashboard")
        _ = try await check("""
        const row=[...document.querySelectorAll('.usage-row')].find(x=>x.textContent.includes('product-prd'));
        assert(row && row.textContent.includes('正文 2 · 资料 2 · 同轮 1'),'reading totals');
        row.querySelector('[data-do=life-references]').click();
        await until(()=>find('#panel[open] details.life-references[open] .life-reference'),'reference links');
        const files=[...document.querySelectorAll('#panel .life-reference')];
        assert(files.length===2 && files.some(x=>x.textContent.includes('references/brief.md')) &&
               files.some(x=>x.textContent.includes('references/product.md')) &&
               files.every(x=>x.textContent.includes('轮 · 最近')),'reference details');
        await press('close-panel');assert(!find('#panel[open]'),'reference detail still open');
        await press('analytics','claude');
        assert(has('按名称调用')&&!find('#main').innerText.includes('同轮'),'Claude attribution');
        await press('analytics','gemini');assert(has('暂无')||has('未知'),'missing source');
        await press('analytics','codex');await press('page','lifecycle');
        await until(()=>find('.life-row'),'maintenance queue');
        assert(!find('[data-do=life-report]')&&document.body.scrollWidth<=innerWidth,'sample queue');
        """,in:view)
        try await capture(view,"maintenance-queue")
        _ = try await check("""
        field('product-prd');await until(()=>find('.life-row'),'search');
        const item=[...document.querySelectorAll('.life-row')].find(x=>x.textContent.includes('.agents/skills/product-prd'));
        assert(item,'personal entry');const id=item.dataset.id;
        const row=()=>[...document.querySelectorAll('.life-row')].find(x=>x.dataset.id===id);
        const mark=key=>row().querySelector('[data-intent="'+key+'"]');
        const more=row().querySelector('details');more.open=true;
        mark('reserve').click();await until(()=>mark('undo') && mark('reserve').disabled,'mark reserve');
        mark('undo').click();await until(()=>!mark('undo')&&!mark('reserve').disabled,'undo mark');
        await press('life-later',id);await until(()=>row().textContent.includes('恢复查看'),'defer');
        await press('life-filter','later');assert(row()&&document.querySelectorAll('.life-row').length===1,'later filter');
        await press('life-later',id);await until(()=>!row(),'restore deferred');
        await press('life-filter','all');await until(()=>row(),'reopen queue');
        row().querySelector('[data-do=detail]').click();
        await until(()=>find('#panel[open] .life-value'),'value evidence');
        assert(!find('[data-do=life-report]')&&!find('[data-do=ev-start]'),'sample receipt isolation');
        """,in:view)
        try await capture(view,"maintenance-detail")
        _ = try await check("""
        await waitHome();assert(has('个人已启用 9 /'),'annotation changed switches');
        find('a[href="/demo#lifecycle"]').click();await pause(200);
        """)
        guard let queue=lastLibraryURL, queue.path=="/demo", queue.fragment=="lifecycle" else {
            throw Failed(reason:"queue navigation")
        }
        let phone=WKWebView(frame:NSRect(x:0,y:0,width:390,height:844),configuration:config)
        phone.load(URLRequest(url:queue))
        try await expectView(phone,"!!document.querySelector('.life-row')","mobile queue")
        _ = try await check("""
        if(document.documentElement.dataset.theme!=='dark')await press('theme')
        assert(document.body.scrollWidth<=innerWidth && document.querySelectorAll('.life-row').length,'narrow queue overflow');
        """,in:phone)
        try await capture(phone,"maintenance-narrow")
        _ = try await check("""
        await press('item');await until(()=>find('.usage-link'),'usage from skill');
        assert(has('正文 2 轮')&&has('资料 2 轮'),'distinct turns');
        find('.usage-link').click();await pause(220);
        """)
        guard let detail=lastLibraryURL,detail.path=="/demo", detail.fragment?.hasPrefix("usage/")==true,
              detail.fragment?.hasSuffix("/codex")==true else {throw Failed(reason:"usage detail navigation")}
        phone.load(URLRequest(url:detail))
        try await expectView(phone,"!!document.querySelector('#panel[open] .life-value')","usage detail")
        _ = try await check("""
        assert(has('同轮')&&has('产品 PRD')&&has('价值建议'),'detail context');
        assert(document.body.scrollWidth<=innerWidth && find('#panel').scrollWidth<=innerWidth,'detail overflow');
        await press('close-panel');await until(()=>find('.life-tokens'),'mobile dashboard');
        assert(document.body.scrollWidth<=innerWidth,'mobile dashboard overflow');
        """,in:phone)
        try await capture(phone,"usage-narrow")
        openedLibrary=false
        lastLibraryURL=nil
        controller.expand()
        _ = try await check("await waitHome()")
        print("Usage evidence, lifecycle links, reversible marks, sample isolation and narrow layouts passed")
    }
    @MainActor private func testReport(_ view: WKWebView,narrow: WKWebView) async throws {
        _ = try await check("""
        await press('page','settings'); await press('theme','light');
        await press('page','health');
        assert(has('Skill 体检') && has('引用路径已失效') && has('该平台缺少个人依赖入口'),'report');
        await press('health-filter','problem');
        assert(!find('#main').innerText.includes('该平台缺少个人依赖入口'),'problem filter');
        await press('health-filter','all');
        """,in:view)
        try await capture(view,"full-report")
        _ = try await check("""
        field('outline.py'); await pause(50);
        assert(document.querySelectorAll('.report-row').length===1,'search evidence');
        await press('health-detail');
        assert(has('在当前技能目录找到'),'missing resource evidence');
        // Offscreen WebKit pauses its animation timeline. Capture the finished drawer.
        find('#panel').getAnimations().forEach(a=>a.finish());
        """,in:view)
        try await capture(view,"full-detail")
        _ = try await check("""
        await press('source-line');await until(()=>find('#source-hit'),'jump to original');
        assert(find('#source-hit').textContent.includes('outline.py'),'wrong line');
        await press('panel-tab','health');await press('recheck',find('#panel [data-do=recheck]').dataset.id);
        await until(()=>find('#panel[open] .finding')&&!find('#working:not([hidden])'),'recall detail');
        await press('close-panel'); field(''); await pause(60);
        const choose=(id,value)=>{const el=find('#'+id);el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}))};
        choose('agentFilter','codex');
        assert(!find('#main').innerText.includes('该平台缺少个人依赖入口'),'cross-client');
        choose('healthCategory','resource');
        assert(document.querySelectorAll('.report-row').length===2,'resource filter');
        choose('healthCategory','');choose('agentFilter','');
        """,in:view)
        _ = try await check("""
        const picker=find('#agentFilter');picker.value='';picker.dispatchEvent(new Event('change',{bubbles:true}));
        if(document.documentElement.dataset.theme!=='dark') await press('theme');
        await until(()=>getComputedStyle(find('#sidebar')).visibility==='hidden','mobile sidebar');
        assert(document.documentElement.dataset.theme==='dark','dark report');
        assert(document.body.scrollWidth<=innerWidth && find('.report-row'),'narrow layout');
        """,in:narrow)
        try await capture(narrow,"narrow-report")
        _ = try await check("""
        await press('health-detail');await press('evaluate');
        await until(()=>find('#ev-prompt-0'),'health to evaluation');
        assert(!find('[data-do=ev-connect]'),'sample should not connect');
        const prompt=find('#ev-prompt-0');prompt.value='仅用于测试';prompt.dispatchEvent(new Event('input',{bubbles:true}));
        await press('ev-preview');await until(()=>has('演示到此结束'),'demo preview');
        assert(!find('[data-do=ev-start]'),'sample tried a real evaluation');
        """,in:narrow)
        _ = try await check("await press('page','settings');await press('theme','system');await press('page','library');",in:view)
    }
}

extension IslandSmoke {
    // Explicitly opt-in to a real account/model availability check. Never accepts the preview.
    @MainActor private func connectionPreview(_ base:URL) async throws {
        try await waitForScope("live")
        let url=URL(string:"#evaluation/built-in-sample",relativeTo:base)!.absoluteURL
        let library=WKWebView(frame:NSRect(x:0,y:0,width:1080,height:780))
        library.load(URLRequest(url:url))
        try await expectView(library,"!!document.querySelector('#ev-prompt-0')","sample did not initialize")
        let result=try await check("""
        assert(has('内置样题 · 会议简报') && !find('[data-do=ev-start]'),'wrong source');
        await press('ev-connect'); await until(()=>find('#ev-model'),'login unavailable');
        const model=find('#ev-model').value, count=find('#ev-model').options.length;
        assert(model && model!=='fixture-only' && has('ChatGPT 已连接'),'provider mismatch');
        await press('ev-preview');await until(()=>has('确认发送并运行 2 个任务'),'no confirmation');
        assert(has('尚未发送') && has(model) && has('meeting-brief') && !has('工作台样本'),'wrong preview');
        await press('ev-edit'); assert(!find('[data-do=ev-start]'),'edit did not discard preview');
        return 'Connected. Models: '+count+'; selection: '+model+'; preview cancelled before start.'
        """,in:library)
        print(result as? String ?? "Preview cancelled")
    }
    @MainActor private func evaluationFlow() async throws {
        try await waitForScope("live")
        _ = try await check("""
        await waitHome(); await press('item');
        const a=find('a[href*="#evaluation/"]');assert(a,'no evaluation entry');a.click();await pause(200);
        """)
        guard let url=lastLibraryURL, url.fragment?.hasPrefix("evaluation/")==true else {
            throw Failed(reason:"missing evaluation link")
        }
        let conf=WKWebViewConfiguration()
        conf.websiteDataStore=controller.web.configuration.websiteDataStore
        let library=WKWebView(frame:NSRect(x:0,y:0,width:1200,height:920),configuration:conf)
        library.load(URLRequest(url:url))
        try await expectView(library,"!!document.querySelector('#ev-prompt-0')","evaluation did not initialize")
        _ = try await check("""
        assert(has('product-prd') && has('只聊想法') && has('2 个任务'),'setup');
        if(document.documentElement.dataset.theme!=='light')await press('theme');
        assert(!find('[data-do=ev-start]'),'confirmation too early');
        """,in:library)
        try await capture(library,"evaluation-setup")
        _ = try await check("""
        assert(find('[data-do=ev-drop]').title==='清空题目','no visible reset');
        await press('ev-drop');assert(find('#ev-prompt-0').value==='','clear preset');
        const prompt=find('#ev-prompt-0');
        prompt.value='保存我编辑的内容';prompt.dispatchEvent(new Event('input',{bubbles:true}));
        await press('ev-three');await press('ev-keep');assert(find('#ev-prompt-0').value==='保存我编辑的内容','lost edits');
        await press('ev-three');await press('ev-replace');
        await press('ev-three');assert(has('6 个任务') && find('#ev-prompt-2'),'three cases');
        await press('ev-connect'); await until(()=>find('#ev-model'),'connect');
        assert(find('#ev-model').value==='fixture-only','test provider not isolated');
        await press('ev-preview');await until(()=>has('确认发送并运行 6 个任务'),'preview');
        assert(!has('界面测试样本'),'premature execution');
        """,in:library)
        try await capture(library,"evaluation-preview")
        _ = try await check("""
        await press('ev-edit');await press('ev-select','built-in-sample');
        await until(()=>has('内置样题 · 会议简报'),'choose sample');
        await press('ev-preview');await press('ev-start');
        await until(()=>has('已完成 2 / 2') && has('界面测试样本'),'receive original answers');
        assert(!find('.ev-answer em')&&has('<em>不可执行</em>'),'escaped output');
        await press('ev-grade','better');await until(()=>has('人工复核'),'vote');
        const note=find('#ev-note');note.value='保留原答';note.dispatchEvent(new Event('input',{bubbles:true}));
        await press('ev-note');await until(()=>has('已保存'),'missing saved feedback');
        """,in:library)
        try await capture(library,"evaluation-comparison-fixture")
        _ = try await check("""
        await press('ev-history');await until(()=>has('已复核 1 题'),'history');
        await press('ev-report');assert(find('#ev-note').value==='保留原答','review note');
        await press('ev-reuse');await press('ev-mode','optional');
        await press('ev-preview');await press('ev-start');
        await until(()=>find('[data-do=ev-stop]')&&has('已发送 1 / 2'),'no cancel button or live receipt');
        """,in:library)
        _ = try await check("await press('return');await waitHome();await until(()=>find('[data-do=stop-eval]'),'island progress');")
        try await snapshot("evaluation-progress-fixture")
        _ = try await check("""
        await press('stop-eval');await until(()=>has('查看未完成的任务')&&has('1 项未发送'),'stop from panel');
        await press('hide-eval');assert(!find('.ev-task'),'hide completed result');
        """)
        _ = try await check("""
        await until(()=>has('已停止')&&!find('[data-do=ev-stop]'),'stop sync');
        assert(has('1 项用量未知')&&has('预览未发送的 1 项'),'missing usage was treated as zero');
        await press('ev-resume');await until(()=>has('确认续跑 1 个任务'),'no resume confirmation');
        assert(document.querySelectorAll('.ev-send').length===1 && find('.ev-send').innerText.includes('提供技能')
            && !has('不提供技能') && has('只读工具说明'),'resume repeated the baseline');
        await press('ev-edit');assert(has('已停止') && find('[data-do=ev-resume]'),'cancel resume');
        await press('ev-resume');await until(()=>has('确认续跑 1 个任务'),'second preview failed');
        """,in:library)
        try await capture(library,"evaluation-resume-preview")
        _ = try await check("""
        await press('ev-start');await until(()=>has('部分完成')&&has('已发送 2 / 2'),'resume incomplete');
        assert(has('已完成 1 / 2') && has('已知小计 12 tokens') && has('1 项用量未知'),'usage total');
        assert(!find('[data-do=ev-resume]') && has('查看未完成的片段') && has('界面测试样本'),'unexpected replay');
        """,in:library)
        try await capture(library,"evaluation-resumed")
        _ = try await check("""
        await press('ev-delete');await press('ev-remove');await until(()=>find('.ev-history'),'remove');
        assert(document.querySelectorAll('.ev-history button').length===1,'unexpected record count');
        """,in:library)
        let narrow=WKWebView(frame:NSRect(x:0,y:0,width:390,height:860),configuration:conf)
        narrow.load(URLRequest(url:url))
        try await expectView(narrow,"!!document.querySelector('#ev-prompt-0')","narrow evaluation")
        _ = try await check("""
        if(document.documentElement.dataset.theme!=='dark')await press('theme');
        assert(document.body.scrollWidth<=innerWidth,'narrow evaluation overflow');
        """,in:narrow)
        try await capture(narrow,"evaluation-narrow")
        try await maintenanceFlow(conf)
    }

    // The host for this test is the temporary fixture. All writes below stay inside that fake home.
    @MainActor private func maintenanceFlow(_ conf:WKWebViewConfiguration) async throws {
        guard evalCheck else { throw Failed(reason:"fixture required") }
        _ = try await check("""
        await waitHome();await press('item');
        const target=find('a[href*="#evaluation/maintain/"]');assert(target,'missing maintenance link');
        target.click();await pause(160);
        """)
        guard let target=lastLibraryURL,target.fragment?.hasPrefix("evaluation/maintain/")==true else {
            throw Failed(reason:"island maintenance target")
        }
        let view=WKWebView(frame:NSRect(x:0,y:0,width:1180,height:980),configuration:conf)
        view.load(URLRequest(url:target))
        try await expectView(view,"!!document.querySelector('[data-do=ev-up-create]')","maintenance guide")
        _ = try await check("""
        if(document.documentElement.dataset.theme!=='light')await press('theme');
        assert(has('维护建议')&&has('产品 PRD')&&!find('[data-do=ev-start]'),'source guide');
        for(const box of document.querySelectorAll('[data-up-file]')) box.click();
        await press('ev-up-create');await until(()=>find('[data-do=ev-up-connect]'),'create copy');
        assert(has('正文与原版相同') && has('已选 1 道题'),'copy policy');
        await press('ev-up-connect');await until(()=>find('#ev-model'),'fixture connection');
        assert(find('#ev-model').value==='fixture-only','model isolation');
        """,in:view)
        try await capture(view,"upgrade-copy")
        _ = try await check("""
        await press('ev-up-pair');await until(()=>has('确认原版与副本'),'preview');
        const payload=document.querySelectorAll('.ev-send');
        assert(payload.length===2&&payload[0].textContent.includes('复测用虚构模板')
            &&!payload[1].textContent.includes('复测用虚构模板'),'incorrect attachments');
        await press('ev-edit');assert(has('副本 v1') && !find('[data-do=ev-start]'),'preview cancel');
        await press('ev-up-pair');await press('ev-start');
        await until(()=>has('已完成 2 / 2') && has('副本更好'),'pair report');
        assert(has('原版 vs 副本')&&has('减少 10')&&has('50.0%'),'token delta');
        assert(!has('不提供技能'),'missing version labels');
        await press('ev-grade','same');await until(()=>has('人工复核'),'pair review');
        """,in:view)
        try await capture(view,"upgrade-report")
        _ = try await check("""
        await press('ev-up-open');await until(()=>find('[data-do=ev-up-pin]'),'copy result');
        assert(has('1 / 1 题已有对照') && has('22 → 12 tokens'),'case evidence');
        assert(!find('[data-do=ev-up-apply]'),'file replacement offered for material only');
        await press('ev-up-pin');await until(()=>has('取消常用'),'pin');
        await press('ev-up-list');await until(()=>find('.up-list button'),'list');
        assert(has('常用'),'pin lost');
        await press('ev-up-open');await until(()=>find('#up-goal'),'open copy');
        const goal=find('#up-goal');goal.closest('details').open=true;
        goal.value='补充一条核对说明';goal.dispatchEvent(new Event('input',{bubbles:true}));
        await press('ev-up-propose');await until(()=>has('确认改写请求'),'rewrite preview');
        assert(document.querySelectorAll('.ev-send').length===1&&!text().includes('复测用虚构模板'),'rewrite scope');
        await press('ev-start');await until(()=>find('[data-do=ev-up-load]'),'single draft generated');
        assert(has('已完成 1 / 1'),'proposal count');
        await press('ev-up-load');await until(()=>find('#up-body'),'load revision');
        assert(find('#up-body').value.includes('临时库核对') && !find('#up-save').hidden,'draft review');
        assert(find('[data-do=ev-up-pair]').disabled,'stale revision submitted');
        await press('ev-up-save');await until(()=>has('副本 v2') && has('已保存的正文差异'),'save edited copy');
        assert(!find('[data-do=ev-up-apply]') && has('0 / 1 题已有对照'),'old evidence accepted');
        const oldResult=[...document.querySelectorAll('.up-list button')].find(el=>el.innerText.includes('版本对照 · v1'));
        oldResult.click();await until(()=>find('.up-stats'),'previous test');
        await press('ev-up-open');await until(()=>has('这是报告对应的历史副本'),'archived copy unavailable');
        assert(find('#up-body').readOnly&&!find('#up-body').value.includes('临时库核对'),'old version overwritten');
        await press('ev-up-open');await until(()=>has('副本 v2') && find('[data-do=ev-up-pair]'),'return to current version');
        await press('ev-up-pair');await press('ev-start');
        await until(()=>has('副本更好'),'test edited pair');await press('ev-up-open');
        await until(()=>find('[data-do=ev-up-apply]'),'offer verified replacement');
        await press('ev-up-apply');await until(()=>has('确认备份并替换'),'replacement preview');
        assert(has('备份位置') && has('+已在临时库核对修订内容'),'verified one-file diff');
        """,in:view)
        try await capture(view,"upgrade-confirm")
        _ = try await check("""
        await press('ev-up-cancel-file');assert(!has('已替换个人入口'),'cancel failed');
        await press('ev-up-apply');await press('ev-up-confirm');await until(()=>has('已替换个人入口'),'install');
        assert(!find('[data-do=ev-up-delete]'),'cannot discard backup');
        await press('ev-up-restore');await until(()=>has('确认恢复原件'),'restore preview');
        assert(has('-已在临时库核对修订内容'),'wrong restoration');
        await press('ev-up-confirm');await until(()=>has('已恢复备份'),'verify original restored');
        await press('ev-up-list');await until(()=>find('.up-list button'),'after restore');
        assert(has('已恢复'),'restoration persistence');
        """,in:view)
        let phone=WKWebView(frame:NSRect(x:0,y:0,width:390,height:860),configuration:conf)
        phone.load(URLRequest(url:target))
        try await expectView(phone,"!!document.querySelector('[data-do=ev-up-create]')","maintenance narrow")
        _ = try await check("""
        if(document.documentElement.dataset.theme!=='dark')await press('theme');
        await press('ev-up-open');await until(()=>find('#up-body'),'mobile editor');
        assert(document.body.scrollWidth<=innerWidth && has('已恢复'),'mobile editor overflow');
        """,in:phone)
        try await capture(phone,"upgrade-narrow")
        _ = try await check("""
        await press('ev-report');await until(()=>find('.up-stats'),'reopen pair on mobile');
        assert(document.body.scrollWidth<=innerWidth,'mobile result overflow');
        """,in:phone)
        try await capture(phone,"upgrade-result-narrow")
        try await checkCalibratedCopy(conf, target)
    }

    // This runs only against tests/evaluation_host.py. The real user's old
    // choices must never be silently replaced when a recommendation changes.
    @MainActor private func checkCalibratedCopy(_ config: WKWebViewConfiguration, _ target: URL) async throws {
        try require(evalCheck && !liveCheck && !preflight, "fixture required")
        let view=WKWebView(frame:NSRect(x:0,y:0,width:1180,height:955),configuration:config)
        view.load(URLRequest(url:target))
        try await expectView(view,"!!document.querySelector('[data-do=ev-up-create]')","fixture guide")
        _ = try await check("""
        if(document.documentElement.dataset.theme!=='light')await press('theme');
        if(!find('[data-up-preset]'))await press('ev-up-toggle-source');
        const choose=(q,keep)=>document.querySelectorAll(q).forEach(box=>{
          if(box.checked!==keep(box.closest('label').textContent)) box.click()
        });
        choose('[data-up-preset]',s=>s.includes('review-no-write'));
        choose('[data-up-file]',s=>s.includes('prd-template.md')||s.includes('self-check.md'));
        assert(document.querySelectorAll('[data-up-file]:checked').length===2,'reference baseline');
        await press('ev-up-create');await until(()=>find('.up-origin'),'baseline not saved');
        assert(find('.up-origin').textContent.includes('self-check.md') && !find('.up-origin').textContent.includes('/product.md'),'baseline changed');
        assert(find('.up-selection').textContent.includes('references/product.md'),'review guidance');
        const box=[...document.querySelectorAll('[data-up-ref]')].find(x=>x.closest('label').textContent.includes('/product.md'));
        assert(box&&!box.checked,'unapproved addition');
        find('.up-files').open=true;box.click();
        assert(!find('#up-save').hidden&&find('[data-do=ev-up-pair]').disabled,'draft sent before save');
        await press('ev-up-save');await until(()=>has('副本 v2'),'new version');
        assert(document.querySelectorAll('[data-up-ref]:checked').length===1,'reference set');
        await press('ev-up-connect');await until(()=>find('#ev-model'),'offline model');
        assert(find('#ev-model').value==='fixture-only','real connection forbidden');
        """,in:view)
        try await capture(view,"calibration-copy")
        _ = try await check("""
        await press('ev-up-pair');await until(()=>find('.ev-send'),'pair inputs');
        const cards=[...document.querySelectorAll('.ev-send')].map(el=>el.querySelector('pre').textContent);
        assert(cards.length===2&&cards[0].includes('复测用虚构模板')&&cards[0].includes('复测用虚构检查表')
            &&!cards[0].includes('虚构需求与评审指南')&&cards[1].includes('虚构需求与评审指南')
            &&!cards[1].includes('复测用虚构检查表')&&!cards[1].includes('复测用虚构模板'),'wrong review inputs');
        window.previewed=cards;
        """,in:view)
        try await capture(view,"calibration-preview")
        _ = try await check("""
        await press('ev-start');await until(()=>find('.up-stats'),'pair receipts');
        await press('ev-inputs');await until(()=>find('.ev-inputs .ev-send'),'saved first inputs');
        const compare=()=>[...document.querySelectorAll('.ev-inputs .ev-send pre')].map(el=>el.textContent);
        assert(JSON.stringify(window.previewed)===JSON.stringify(compare()),'original preview not preserved');
        const id=find('[data-do=ev-inputs]').dataset.id
        await press('ev-history');await until(()=>find('.ev-history'),'history');
        await press('ev-report',id);await until(()=>find('.up-stats'),'reopen comparison');
        await press('ev-inputs');await until(()=>find('.ev-inputs .ev-send'),'reopen first inputs');
        assert(JSON.stringify(window.previewed)===JSON.stringify(compare()),'saved inputs differ after reopening');
        assert(!find('[data-do=ev-start]'),'read triggered another request');
        """,in:view)
        print("Calibrated review attachments and exact first inputs survived history round-trip")
    }
}

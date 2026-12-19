// Offline acceptance against either a source checkout or WARPBEAM_CLI.
const {chromium}=require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const fs=require("node:fs"), path=require("node:path"), os=require("node:os");
const assert=require("node:assert/strict");
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM,headless:true});
 const temp=fs.mkdtempSync(path.join(os.tmpdir(),"warpbeam-library-"));
 let child;
 const page=await browser.newPage({viewport:{width:1200,height:900}});
 const errors=[];
 let stateCalls=0;
 page.on("request",r=>{
   if(r.url().endsWith("/library")&&r.postDataJSON()?.action==="state")stateCalls++;
 });
 page.setDefaultTimeout(4500);
 page.on("pageerror",e=>errors.push(e.message));
 page.on("request",r=>{if(!r.url().startsWith("http://127.0.0.1:"))errors.push("external request")});
 const button=name=>page.getByRole("button",{name,exact:true}).first();
 const click=name=>button(name).click();
 const see=text=>page.getByText(text,{exact:false}).first().waitFor();
 async function start(...args){
   const env={...process.env};
   const exe=env.WARPBEAM_CLI;
   if(exe)delete env.PYTHONPATH;else env.PYTHONPATH=path.resolve("src");
   child=spawn(exe||"python3",[...(exe?[]:["-B","-m","warpbeam.cli"]),...args],{cwd:temp,env,stdio:["ignore","pipe","inherit"]});
   const url=await new Promise((res,rej)=>{
     child.stdout.once("data",b=>res(b.toString().trim()));child.once("error",rej);
     child.once("exit",()=>rej(Error("stopped")));
   });
   await page.goto(url);await see("份资料");
   assert.equal(new URL(page.url()).hash,"");
 }
 async function stop(){
   if(child&&child.exitCode===null&&!child.signalCode){const done=once(child,"exit");child.kill();await done}
 }
 try{
   await start("library","--demo");
   await see("系统自动发现的待核线索");
   assert.equal(stateCalls,1);
   // Verify Compact Mode default genuinely hides .full-only clutter (KPI row, prefill, footer)
   assert.equal(await page.evaluate(()=>document.body.classList.contains("compact")),true);
   assert.equal(await page.locator(".kpi-row").isVisible(),false);
   await click("精简模式");
   assert.equal(await page.evaluate(()=>document.body.classList.contains("compact")),false);
   await see("2 条已审路径");
   await see("WarpBeam 0.2.0rc1+s2");
   await page.keyboard.press("m");
   assert.equal(await page.evaluate(()=>document.body.classList.contains("compact")),true);
   // Switch to Full Mode for power-user actions (prefill, multi-select compare, chunks, manual relation)
   await page.keyboard.press("m");
   assert.equal(await page.evaluate(()=>document.body.classList.contains("compact")),false);
   for(const width of [1200,768,375]){
     await page.setViewportSize({width,height:900});
     assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
     if(process.argv.includes("--capture")&&width===1200)
       await page.screenshot({path:"docs/assets/library-zh.png",fullPage:true});
   }
   await page.setViewportSize({width:1200,height:900});
   // Verify P0 focus return after closing dialog via Esc
   const viewBtn=button("查看原文");
   await viewBtn.focus();await viewBtn.click();await page.locator("dialog blockquote").waitFor();
   await page.keyboard.press("Escape");
   assert.equal(await page.evaluate(()=>document.activeElement?.textContent),"查看原文");
   await click("预填到待核关系");await page.locator("dialog input").first().waitFor();await click("关闭");
   await click("保存路径笔记");await see("依据有效");
   await click("发现");await page.getByRole("button",{name:"保存路径笔记"}).nth(1).click();
   await see("依据有效");await click("发现");await click("模拟 RFC 6750 更新");await page.locator("dialog input[type=checkbox]").check();
   await click("确认导入");await see("已导入 1 份");await click("发现");await see("1 条已审路径");
   await click("原文高亮 ↗");await see("已为你定位到目标证据");
   await page.locator("#review").click();await see("需要复核");await see("依据有效");
   await stop();
   const args=["--home",path.join(temp,"home"),"library"];
   await start(...args);
   assert.equal((await page.locator("#tools").innerText()).includes("null"),false);
   await click("试读公开示例");await see("示例联读");
   assert.equal(await page.locator("dialog blockquote").count(),2);
   assert.equal(await page.locator("dialog").getByText("RFC9110-http-token.txt").count(),0);
   await click("返回");await see("0 份资料");await click("导入资料");
   const file=s=>({name:"sample.txt",mimeType:"text/plain",buffer:Buffer.from(s)});
   await page.locator("input[type=file]").setInputFiles([file("Model estimates K. K means delay."),
     {name:"other.txt",mimeType:"text/plain",buffer:Buffer.from("Independent control.")}]);
   await click("选中新增项");await click("确认导入");await see("已导入 2 份");
   await page.getByRole("button",{name:/sample.txt · v1/}).click();
   // Compact Mode hides power-user controls (compare checkbox, chunks tab, extra actions)
   assert.equal(await page.locator(".pick input[type=checkbox]").first().isVisible(),false);
   await page.locator(".reader-para").first().hover();
   await click("联读");await see("跨文档联读");await see("未找到其他文档");await click("关闭");
   await page.getByLabel("搜索资料").fill("What kind of delay does this model estimate?");
   await click("按问题找证据");await see("问题对应的原段");await see("关键词检索 · 1 份资料");
   assert.equal(await page.locator("dialog blockquote").innerText(),"Model estimates K. K means delay.");
   await click("关闭");
   // Switch to Full Mode for power-user annotation, pinning, multi-doc compare & chunks
   await page.keyboard.press("m");
   assert.equal(await page.evaluate(()=>document.body.classList.contains("compact")),false);
   await click("添加关系");await page.getByLabel("起点概念").fill("Model");
   await page.getByLabel("终点概念").fill("K");await click("提交待核");
   await click("核对关系");await click("确认标注");await see("已审");
   await click("资料库");await click("跟踪结论");
   await page.getByLabel("我的结论").fill("Model assumption");await click("保存依赖");
   await see("Model assumption");await stop();await start(...args);
   await page.keyboard.press("m");
   await see("2 份资料");await page.getByRole("checkbox").first().check();
   await page.getByRole("checkbox").last().check();await click("对照已选 (2)");await see("原文对照");
   await click("返回资料库");await click("导入资料");
   await page.locator("input[type=file]").setInputFiles(file("Model estimates L. L means delay."));
   await page.locator("dialog input[type=checkbox]").check();await click("确认导入");
   await see("已导入 1 份");await page.locator("#review").click();await click("选版与复核");
   await click("确认采用此版");await see("优先复核");await click("暂缓");await see("已记录决定");
   await click("资料库");await click("导入资料");
   await page.locator("input[type=file]").setInputFiles([
     {name:"rfc4271.txt",mimeType:"text/plain",buffer:Buffer.from("RFC 4271 defines BGP-4 routing tables.")},
     {name:"rfc6480.txt",mimeType:"text/plain",buffer:Buffer.from("RFC 6480 defines RPKI origin validation extending RFC 4271.")},
     {name:"rfc8205.txt",mimeType:"text/plain",buffer:Buffer.from("RFC 8205 defines BGPsec path validation built on RFC 6480.")},
   ]);
   await click("选中新增项");await click("确认导入");await see("已导入 3 份");
   await page.getByRole("button",{name:/rfc4271.txt · v1/}).click();
   await click("联读");await see("2 跳出处");await click("查看桥接原文");await see("桥接原段");await click("关闭");
   await click("导入资料");
   const mdText="# Mortar Model\n\nTable 1: Mix.\n\n| ID | Ratio |\n| --- | --- |\n| A1 | 0.42 |\n\n$$\\phi = V_s / V_t$$\n\nFig. 1: Sand grain packing.";
   await page.locator("input[type=file]").setInputFiles([
     {name:"notes.md",mimeType:"text/markdown",buffer:Buffer.from(mdText)},
     {name:"broken.pdf",mimeType:"application/pdf",buffer:Buffer.from("not-a-real-pdf")},
   ]);
   await see("无法导入");await see("文件扩展名与实际内容不符");
   await click("确认导入");await see("已导入 1 份");
   await page.getByRole("button",{name:/notes.md · v1/}).click();
   await click("图表与公式 (3)");await see("表头资产字段");await see("在原文中定位 ↗");
   await click("在原文中定位 ↗");await see("已为你定位到目标证据");
   // Verify switching to Chunks and clicking jump-to-passage scrolls back into full-document reader
   await click("证据切片 (4)");await click("跳转到全文此段 ↗");await see("已为你定位到目标证据");
   // Verify dedicated Settings / Service Plugins modal (MCP 1-click setup / dsh Providers / Bindings / Parser / Caps)
   await click("⚙ 服务配置");await see("MCP Agent 接入");await click("生成 MCP 接入配置");await see("已签发只读 + 提案授权");
   await click("模型提供商");await click("+ 添加模型提供商");await see("获取可用模型");
   assert.equal(await page.locator('dialog input[placeholder*="gemini-4-hydrogen"]').count(),1);
   await click("任务模型分配");await see("跨文档发现与提案生成");
   await click("文档提取服务");await see("文档提取引擎");await page.getByLabel("文档提取引擎").selectOption("mineru");await see("MinerU API 密钥");
   await page.getByLabel("MinerU API 密钥").fill("synthetic-only");
   await page.getByLabel("文档提取引擎").selectOption("mistral_ocr");
   assert.equal(await page.getByLabel("Mistral API 密钥").inputValue(),"");
   await page.getByLabel("Mistral API 密钥").fill("synthetic-only");
   await page.getByLabel("Mistral OCR 接口地址").fill("https://example.invalid");
   assert.equal(await page.getByLabel("Mistral API 密钥").inputValue(),"");
   await click("本机引擎状态");await see("PDF 基础提取");await click("关闭");
   await click("发现");await click("一键采纳 ✓");await see("已采纳并锚定到已审知识图");
   // Verify document deletion requires confirmation modal and removes doc cleanly
   await click("资料库");await page.getByRole("button",{name:/other.txt · v1/}).click();
   const popup=page.context().waitForEvent("page",{timeout:5000});
   await click("原件新窗打开 ↗");
   const raw=await popup;
   await raw.waitForURL(/^blob:/);
   assert.equal(await page.getByText(/浏览器拦截了新窗口/).count(),0);
   await raw.close();
   await click("删除资料");await see("确认删除资料");await click("确认删除");await see("已删除资料");
   if(process.env.WARPBEAM_SCAN_FIXTURE){
     page.setDefaultTimeout(15000);
     await click("导入资料");
     await page.locator("dialog input[type=file]").setInputFiles({
       name:"scan.pdf",mimeType:"application/pdf",buffer:fs.readFileSync(process.env.WARPBEAM_SCAN_FIXTURE)});
     await see("文字覆盖 0 / 1 页");await click("确认导入");await see("已导入 1 份");
     await page.getByRole("button",{name:/scan.pdf · v1/}).click();await see("暂无检索证据");
     await click("解析与复核");await page.getByLabel("识别语言").selectOption("eng");
     await click("离线识别并预览");await see("Stress 12 MPa");await click("保留当前结果");
     await see("暂无检索证据");
     await click("解析与复核");await page.getByLabel("识别语言").selectOption("eng");
     await click("离线识别并预览");await see("Stress 12 MPa");await click("应用解析");
     await see("已由 ocr");await see("Stress 12 MPa");await click("解析与复核");
     await click("回退上一版");await click("确认回退");await see("暂无检索证据");
     await click("解析与复核");await click("配置解析服务");
     await page.getByLabel("文档提取引擎").selectOption("mineru");
     await see("申请 Token");await click("保存并验证样例");await see("仅发送内置单页样例");
     await click("取消");await see("暂无检索证据");
     console.log("OK: local OCR preview, cancel, apply, rollback, MinerU sample cancellation");
   }
   assert.deepEqual(errors,[]);console.log("OK: library, reader, markdown assets, 3-bucket import, 1-click inbox, focus return, 2-hop investigate, review and edition");
 }catch(e){console.log(errors,await page.locator("body").innerText().then(s=>s.slice(-700)));throw e}
 finally{await stop();await browser.close();fs.rmSync(temp,{recursive:true,force:true})}
})().catch(e=>{console.error(e.message);process.exitCode=1});

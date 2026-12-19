// Optional owner workflow check. Use WARPBEAM_CLI to exercise an installed wheel.
const {chromium} = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const assert = require("node:assert/strict");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");

async function verify(){
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(),"wb-project-"));
  const project = path.join(tmp,"study");
  let child, browser;
  async function start(page){
    const exe = process.env.WARPBEAM_CLI, env = {...process.env};
    if(exe) delete env.PYTHONPATH;
    else env.PYTHONPATH = path.resolve("src");
    const args = exe ? [] : ["-B","-m","warpbeam.cli"];
    child = spawn(exe || process.env.PYTHON || "python3",[...args,"lab","--project",project],
                  {cwd:tmp,env,stdio:["ignore","pipe","inherit"]});
    const url = await new Promise((resolve,reject)=>{
      child.stdout.once("data",b=>resolve(b.toString().trim()));
      child.once("error",reject);
      child.once("exit",()=>reject(Error("project stopped")));
    });
    await page.goto(url);
    await page.waitForSelector("#online.live");
    assert.equal(new URL(page.url()).hash,"");
  }
  async function stop(){
    if(child && child.exitCode===null && !child.signalCode){
      const exit=once(child,"exit");
      child.kill();
      await exit;
    }
  }
  try{
    browser=await chromium.launch({executablePath:process.env.CHROMIUM,headless:true});
    const p=await browser.newPage({viewport:{width:1280,height:900}});
    p.setDefaultTimeout(6000);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    const click=id=>p.click("#"+id);
    const fill=(name,value)=>p.fill('[name="'+name+'"]',value);
    const shows=(id,t)=>p.locator("#"+id).filter({hasText:t}).waitFor();
    const preview=async n=>{
      await click("preview");
      await p.waitForSelector("#approval");
      assert.equal(await p.locator("#matches article").count(),n);
      assert.ok(await p.isDisabled("#confirm"));
    };
    const save=async()=>{
      await p.check("#agree");
      await click("confirm");
      await p.waitForSelector("#checks");
    };
    await start(p);
    await click("example");
    const mapped=!!process.env.WB_PAPERS;
    if(mapped){
      await p.check("#different");
      const def="S1 增益按输出除以输入计算，单位 V/V";
      await fill("other_definition",def);
      await fill("other_operation","输出除以输入");
      await fill("reason","计算方向与单位一致");
      const column=p.locator("#notes>div").nth(1);
      p.once("dialog",d=>d.accept());
      await column.locator("select").selectOption("paper");
      const raw="Readings\n10.1234/obs\n\n"+def+"。\n\n标定报告显示 S1 增益在 20–40 °C 从 1.00 升至 1.05 V/V。";
      await column.locator("input[type=file]").setInputFiles({name:"report.txt",mimeType:"text/plain",buffer:Buffer.from(raw)});
      await shows("notes","SHA-256");
    }
    await fill("reviewer","reader-1");
    await preview(2);
    assert.ok(!fs.existsSync(project));
    await fill("reviewer","reader-a");
    assert.ok(await p.isHidden("#approval"));
    await preview(2);
    await p.setViewportSize({width:390,height:844});
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.setViewportSize({width:1280,height:900});
    await save();
    for(const n of [1,0]){
      await p.getByRole("button",{name:"核对概念"}).first().click();
      await p.selectOption('[name="decision"]',"accepted");
      await fill("reviewer","reader-2");
      await fill("note","已核对定义、量纲和温度条件。");
      await click("submit");
      await shows("checks",n+" 待审");
    }
    if(mapped){
      assert.ok(await p.isDisabled("#register"));
      await shows("cards","Readings");
      await p.getByRole("button",{name:"核对定义映射"}).click();
      await shows("fields","输出除以输入");
      await p.selectOption('[name="decision"]',"accepted");
      await fill("reviewer","reader-2");
      await fill("note","计算方向、观测范围与单位一致。");
      await click("submit");
      await shows("checks","定义映射 · 已通过");
    }
    await click("register");
    const draft={question:"温度影响增益吗？",prediction:"增益超过 1.03",falsifier:"增益低于 1.01",
                 alternative:"仪表漂移",protocol:"重复测量，并校准仪表。",author:"analyst"};
    for(const [k,v] of Object.entries(draft))await fill(k,v);
    await click("submit");
    await shows("rStatus","待审阅");
    await click("upload");
    await fill("study","third");
    await fill("reviewer","reader-1");
    const data="S1 增益为输出与输入之比，单位 V/V。\n\n实验在 20–40 °C 测得 S1 增益为 1.04 V/V。";
    await p.setInputFiles('input[type="file"]',{name:"reading.txt",mimeType:"text/plain",buffer:Buffer.from(data)});
    await p.waitForFunction(()=>document.querySelector("textarea").value.includes("1.04"));
    await preview(1);
    await save();
    await shows("hint","1 份");
    await click("test");
    await p.selectOption('[name="result"]',"support");
    await fill("reviewer","reader-3");
    await fill("note","增益为 1.04，超过预测阈值。");
    await click("submit");
    await shows("tStatus","支持");
    await stop();
    await start(p);
    await shows("book","study");
    await shows("question",draft.question);
    await shows("tStatus","支持");
    await click("t");
    await shows("detail","1.04");
    if(mapped){
      await click("checks");
      await shows("cards","计算方向、观测范围与单位一致。");
      if(process.env.PROJECT_CAPTURE)await p.screenshot({path:process.env.PROJECT_CAPTURE,fullPage:true});
    }
    assert.deepEqual(errors,[]);
    console.log("OK: project preview, mobile, semantic review, registration, file import, test and restart");
  }finally{
    if(browser)await browser.close();
    await stop();
    fs.rmSync(tmp,{recursive:true,force:true});
  }
}
verify().catch(e=>{console.error(e);process.exitCode=1});

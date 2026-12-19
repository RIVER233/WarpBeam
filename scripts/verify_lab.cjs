// Optional development check. Run at the source root with Playwright and Chromium.
const {chromium} = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const {spawn} = require("node:child_process");
const assert = require("node:assert/strict");

async function verify() {
  const child = spawn(process.env.PYTHON || "python3", ["-B", "-m", "warpbeam.cli", "lab", "--demo"],
                      {env: {...process.env, PYTHONPATH:"src"}});
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      child.stdout.once("data", b => resolve(b.toString().trim()));
      child.once("error", reject);
      child.once("exit", () => reject(Error("demo stopped")));
    });
    browser = await chromium.launch({executablePath:process.env.CHROMIUM, headless:true});
    const p = await browser.newPage({viewport:{width:1350,height:920}});
    const q = await browser.newPage();
    for (const tab of [p,q]) {
      tab.setDefaultTimeout(6000);
      await tab.goto(url);
      await tab.locator("#online.live").waitFor();
    }
    const click = key => p.locator("#"+key).click();
    const shows = (sel,value,tab=p) => tab.locator("#"+sel).filter({hasText:value}).waitFor();
    assert.equal(await p.locator("#register").isDisabled(),true);
    for (const n of [1,0]){
      await p.getByRole("button",{name:"核对概念"}).first().click();
      assert.equal(await p.locator("#fields mark").count(),n===1?6:9);
      if(n===0){
        assert.equal(await p.locator("#fields code").count(),2);
        await shows("fields","定义原文");
      }
      await p.selectOption('[name="decision"]','accepted');
      await p.fill('[name="note"]','已核对增益方向、型号、条件及单位。');
      await click("submit");
      await shows("checks",n+" 待审",q);
      await shows("checks",n+" 待审");
    }
    await click("checks");
    await click("register");
    await click("submit");
    await shows("rStatus","待审阅",q);
    await shows("rStatus","待审阅");
    await click("review");
    await p.selectOption('[name="decision"]','accepted');
    await p.fill('[name="note"]','已核对原文和检验计划。');
    await click("submit");
    await shows("rStatus","已通过");
    for (const [verdict,name,note] of [
      ["support","支持","读数比落在预测范围内。"],
      ["refute","反驳","读数比低于预定区间，需复核补偿条件。"],
      ["inconclusive","未决","接近下限，需要核对测量精度。"]
    ]) {
      await click("sample");
      await shows("hint","1 份");
      await click("test");
      await p.selectOption('[name="result"]',verdict);
      await p.fill('[name="note"]',note);
      await click("submit");
      await shows("tStatus",name,q);
      await shows("tStatus",name);
    }
    await shows("tensions","检验出现分歧",q);
    await p.locator("#marks .refute").click();
    await shows("detail","1.003");
    await shows("detail","定义原文");
    if (process.env.LAB_CAPTURE) {
      await p.evaluate(()=>scrollTo(0,0));
      await p.screenshot({path:process.env.LAB_CAPTURE,fullPage:true});
    }
    await click("register");
    await p.fill('[name="prediction"]',"修订预测");
    await click("submit");
    await shows("p","修订预测");
    await p.selectOption("#versions","1");
    await shows("tStatus","未决");
    assert.equal(await p.locator("#register").isDisabled(),true);
    await click("t");
    await shows("detail","1.051");
    // Client B must see the version created by A before editing it.
    await q.waitForFunction(()=>document.querySelector("#versions").value==="2");
    for(let version=3;version<=10;version++){
      await q.locator("#register").click();
      await q.locator("#submit").click();
      await q.waitForFunction(n=>document.querySelector("#versions").value===String(n),version);
    }
    await p.waitForFunction(()=>document.querySelector("#versions option[value=jump]"));
    await shows("tStatus","未决");
    await click("follow");
    await p.waitForFunction(()=>document.querySelector("#versions").value==="10");
    p.once("dialog",d=>d.accept("1"));
    await p.selectOption("#versions","jump");
    await shows("tStatus","未决");
    await q.locator("#follow").click();
    await q.waitForFunction(()=>document.querySelector("#versions").value==="10");
    if(!(await q.locator("#meaning").evaluate(el=>el.open))) await q.locator("#checks").click();
    for(const [title,choice] of [["质疑原文","open"],["复核疑点","cleared"]]){
      await q.getByRole("button",{name:title}).first().click();
      await q.selectOption('[name="decision"]',choice);
      await q.fill('[name="note"]',"核对标定记录与原始测量。");
      await q.locator("#submit").click();
      if(choice==="open"){
        await shows("tensions","暂停使用");
        await shows("dStatus","需复核",q);
        assert.equal(await q.locator("#register").isDisabled(),true);
      }else{
        await shows("cards","疑点已复核",q);
        await shows("dStatus","需复核",q);
        assert.equal(await q.locator("#register").isEnabled(),true);
      }
    }
    await p.setViewportSize({width:385,height:840});
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    console.log("PASS: two live clients, semantic checks, source hold and clearance, mixed outcomes, review, ETL, three outcomes, v2, v1 replay, 10-version paging, mobile");
  } finally {
    child.kill("SIGINT");
    if (browser) await browser.close();
  }
}

verify().catch(e => {
  console.error(e.message.replace(/#[A-Za-z0-9_-]{40,}/g,"#private"));
  process.exitCode=1;
});

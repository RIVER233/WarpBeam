// Optional UI test. Run at checkout root with Playwright and Chromium.
const {chromium} = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const assert = require("node:assert/strict");
const {pathToFileURL} = require("node:url");

async function verify() {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM,headless:true});
  try {
    const page = await browser.newPage({offline:true,viewport:{width:1200,height:820}});
    const errors = [];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if(!r.url().startsWith("file:")) errors.push("network");});
    page.setDefaultTimeout(4000);
    await page.goto(pathToFileURL("docs/playground.html").href);
    const buttons = page.locator("#sources button");
    const check = async n=>assert.equal(await page.locator("#claims .bad").count(),n);
    await check(0);
    for(const width of [1200,768,375]){
      await page.setViewportSize({width,height:820});
      for(const lang of ["en","zh"]){
        await buttons.nth(1).click();
        await check(2);
        if(width===1200 && process.argv.includes("--capture")){
          await page.locator("main").screenshot({path:"docs/assets/replay-"+lang+".png"});
        }
        await buttons.nth(1).click();
        await check(2);
        await buttons.first().click();
        await check(3);
        await buttons.last().click();
        await check(4);
        assert.equal(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(".row")]
          .some(el=>el.scrollWidth>el.clientWidth)),false);
        await page.click("#reset");
        await check(0);
        await page.click("#lang");
      }
    }
    assert.deepEqual(errors,[]);
    console.log("Playground passed in two languages at 1200, 768 and 375 px");
  } finally { await browser.close(); }
}
verify().catch(e=>{console.error(e);process.exitCode=1;});

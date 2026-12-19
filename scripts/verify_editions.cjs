const {chromium}=require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const {pathToFileURL}=require("node:url");
const assert=require("node:assert/strict");
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM,headless:true});
  try {
    const page=await browser.newPage({offline:true});
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if(!r.url().startsWith("file:")) errors.push("network");});
    page.setDefaultTimeout(3500);
    for(const width of [1200,768,375]){
      await page.setViewportSize({width,height:900});
      for(const lang of ["en","zh"]){
        await page.goto(pathToFileURL("docs/editions.html").href+"#"+lang);
        await page.reload();
        assert.equal(await page.locator("#claims button").count(),9);
        assert.equal(await page.locator("#claims .first").count(),5);
        assert.equal(await page.locator("#claims .verify").count(),3);
        assert.deepEqual(await page.locator("mark").allTextContents(),["quarterly","monthly"]);
        if(width===1200 && process.argv.includes("--capture"))
          await page.locator("main").screenshot({path:"docs/assets/editions-"+lang+".png"});
        for(let i=0;i<9;i++){
          await page.locator("#claims button").nth(i).click();
          assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
          if(i===4)assert.match(await page.locator("#quotes").innerText(),/Coastal branches/);
        }
        for(const i of [1,2]){
          await page.locator("#tabs button").nth(i).click();
          assert.equal(await page.locator("#claims .ok").count(),9);
        }
        await page.click("#lang");
        assert.equal(await page.locator("#claims .ok").count(),9);
      }
    }
    assert.deepEqual(errors,[]);
    console.log("Verified bilingual edition replay at 1200, 768 and 375 px");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});

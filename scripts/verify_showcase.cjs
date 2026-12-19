const {chromium}=require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const {pathToFileURL}=require("node:url");
const assert=require("node:assert/strict");
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM,headless:true});
  try {
    const page=await browser.newPage({offline:true});
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if(!r.url().startsWith("file:")) errors.push("network:"+r.url());});
    page.setDefaultTimeout(3500);
    for(const width of [1200,768,375]){
      await page.setViewportSize({width,height:900});
      for(const lang of ["en","zh"]){
        await page.goto(pathToFileURL("docs/showcase.html").href+"#"+lang);
        await page.reload();
        assert.equal(await page.locator("#claims button").count(),8);
        assert.equal(await page.locator("#claims .first").count(),6);
        assert.equal(await page.locator("#claims .verify").count(),1);
        assert.equal(await page.locator("#claims .ok").count(),1);
        if(width===1200 && process.argv.includes("--capture"))
          await page.locator("main").screenshot({path:"docs/assets/showcase-"+lang+".png"});
        for(let i=0;i<8;i++){
          await page.locator("#claims button").nth(i).click();
          assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
        }
        await page.locator("#tabs button").nth(1).click();
        assert.equal(await page.locator("#claims button").count(),5);
        assert.equal(await page.locator("#claims .first").count(),3);
        assert.equal(await page.locator("#claims .verify").count(),2);
        await page.locator("#claims button").nth(4).click();
        assert.equal(await page.locator("#badge .num").count(),1);
        assert.deepEqual(await page.locator("mark").allTextContents(),["80.4%","80.5%"]);
      }
    }
    assert.deepEqual(errors,[]);
    console.log("Verified real-corpus bilingual showcase (RFC 9110 + BERT) at 1200, 768 and 375 px");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});

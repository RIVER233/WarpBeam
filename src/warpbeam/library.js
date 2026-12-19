"use strict";
const $=id=>document.getElementById(id);
const secret=location.hash.slice(1);
history.replaceState(null,"",location.pathname);
let db,tab="library",doc,offset=0,query="",focusEdge,author="owner",busy=false,lastTrigger=null,toastTimer=null,kbdIdx=-1;
let compact=localStorage.getItem("wb_mode")!=="full";
let viewMode="reader",pdfPage=1,pdfShowOriginal=false,assetFilter="all",readerFocus=null,aiCards=[],aiModelUsed="",settingsTab="mcp";
let activeBlobUrls=[];
const selected=new Set();

const words={
  accepted:"已审",pending:"待核",rejected:"已驳回",stale:"版本失效",unresolved:"原段落已无法定位，解析内容可能已变化，请复核原件",
  neutral:"中性",association:"关联",estimates:"估计",mentions:"提及",cites:"引用",observed:"观察到",not_observed:"未观察到",
  update:"改版",create:"新增",restore:"恢复",duplicate:"已在库中",first:"优先复核",verify:"核对位置",
  context:"上级范围发生变化",identical:"正文相同",changed:"正文有变化",moved:"位置改变",ambiguous:"多处匹配",
  unmatched:"无唯一对应",renumbered:"条款重编号",revise:"修改",retain:"保留",defer:"暂缓",current:"仍可定位",
  citation:"显式引用",definition:"定义对齐",identifier:"稀缺术语",
  table:"表格",figure:"图表",formula:"公式",text:"正文",
  invalid_event:"请使用字母、数字或短横线填写署名。",conflict:"资料或审核已更新，请重新查看。",
  unmanaged_domain:"此域已有非受管资料，请先备份并通过 CLI 确认纳入导入管理。",
  expired_preview:"预览已过期，请重新选择文件。",attachment_changed:"预览后文件已被修改，请重新预览。",
  ambiguous_quote:"引文或定义不唯一，请补充上下文。",missing_quote:"引文、定义和条件必须能在同一段中逐字定位。",
  invalid_arguments:"请检查输入参数（资料、模型接口地址、API Key 与模型名）。",stance_conflict:"原文含否定措辞，请重新核对观察方向。",
  missing_folder:"请在终端指定 --folder。",no_links:"先从原文添加一条关系。",denied:"范围受限。",
  // Import & parser human-readable Chinese messages
  unconfirmed_pdf_title:"PDF 元数据标题与首页正文不一致，已按文件名作为本地资料处理。",
  missing_first_page:"首页缺少可用文字，可能是封面或扫描件。",
  no_searchable_text:"未提取到可检索文字（可能是纯扫描图片 PDF）→ 建议先做 OCR 识别文字层后再导入。",
  invalid_pdf:"无法读取 PDF 结构，请检查是否损坏并重新导出。",
  invalid_glyph:"文档包含损坏字形或空字节（NUL/乱码）→ 建议先转存为 UTF-8 纯文本或 Markdown。",
  pdf_unavailable:"当前 Python 环境未安装 PDF 解析组件（pypdf）→ 请安装 pypdf 后重试。",
  invalid_utf8:"文本编码不是 UTF-8 → 请用记事本或编辑器另存为 UTF-8 后重试。",
  unsupported_media:"暂不支持此文件类型 → 请导入 .pdf、.md 或 .txt 文件。",
  format_mismatch:"文件扩展名与实际内容不符（例如非 PDF 内容改名为 .pdf）。",
  object_too_large:"文件超过 32 MiB 单文件上限 → 请拆分后导入。",
  text_too_large:"提取后的纯文本超过 400 万字符上限 → 请按章节拆分文档。",
  too_many_chunks:"切分段落超过 10,000 段上限 → 请拆分为多份文档。",
  unreadable_file:"无法读取本地文件，请检查文件权限或是否被其他程序占用。",
  kind_changed:"同名资料已按不同类型登记，无法覆盖。",
  ai_request_failed:"模型接口请求失败，请检查网络、Base URL、API Key 与模型名称。",
  ai_invalid_response:"模型返回内容不是有效 JSON，请更换支持结构化输出的模型重试。",
  llm_not_configured:"尚未绑定提案模型，请先在「⚙ 服务配置 → 模型提供商 / 任务分配」添加提供商并选择模型。",
  ingest_llm_disabled:"概念抽取模型尚未开启，请在「⚙ 服务配置 → 任务模型分配」中启用。",
  parser_not_configured:"当前使用的是内置解析引擎，请先在「⚙ 服务配置 → 文档提取服务」选择 MinerU / Mistral OCR / Docling。",
  parser_key_required:"请先填写该文档提取服务的 API 密钥。",
  api_key_required:"请填写该提供商的 API 密钥，或在系统中配置对应的环境变量。",
  invalid_provider_id:"Provider ID 须以小写字母开头，仅含小写字母、数字、短横线或下划线。",
  invalid_base_url:"请填写以 http:// 或 https:// 开头的有效 API 地址。",
  missing_provider:"所选模型提供商不存在，请刷新后重新选择。",
  parser_empty_output:"外部文档解析服务返回为空，请检查原文件或切换模型版本。",
  parser_upload_init_failed:"MinerU 上传初始化失败，请检查 API Key 权限或网络。",
  parser_upload_failed:"向云端解析服务上传 PDF 失败，请检查网络连接。",
  parser_task_failed:"云端文档解析任务执行失败，请稍后重试。",
  parser_timeout:"服务超时，当前索引未改变。请先检查原任务状态。",
  parser_budget_exceeded:"已达到本库的解析预算，未提交新任务。",
  parser_upload_rejected:"签名上传被拒绝。请核查服务设置，文件未进入解析。",
  parse_in_progress_or_uncertain:"已有未决记录。请检查原任务，避免重复提交。",
  no_resumable_job:"没有可恢复的批次，未重新提交。",
  cache_corrupt:"缓存校验失败，已停止读取，未上传原件。",
  parser_auth:"认证失败，请核对令牌、权限和服务地址。",parser_quota:"服务限额或余额不足，请检查配额后重试。",
  sample_mismatch:"样例未返回预期数字，请检查 OCR 或解析模式。",confirmation_required:"请重新验证样例，再确认本次文件与地址。",
  invalid_parser_url:"请使用 HTTPS 地址。本机回环服务可用 HTTP。",
  encrypted_pdf:"PDF 已加密，请提供已解密副本。",no_text:"无文字层或空白",garbled:"乱码",
  low_confidence:"OCR 置信度较低，请核对原页",missing_header:"疑似缺表头",broken_formula:"公式可能断裂",unbound_caption:"图注未配对",
  invalid_page:"结果页码超出原件范围。",invalid_bbox:"定位坐标无效，请核对解析结果。",invalid_asset:"仅支持 PNG、JPEG 和 WebP 图片。",
  invalid_asset_path:"资产路径不安全或重复。",invalid_result:"无法读取解析结果。",missing_asset:"缺少图像文件。",
  unsupported_schema:"格式或版本不支持，请选择 Paper Schema v1 或包含 content_list 的 MinerU ZIP。",
  source_mismatch:"原件哈希不匹配或缺少原件标识，请确认与当前 PDF 对应。",
  result_too_large:"结果超出限制，文件最多 12 MiB，解压后最多 48 MiB。",
  missing_page_markers:"多页结果缺少页码标记，无法建立可靠引用。请导入带页码的结果。",
  ocr_unavailable:"未找到 pdftoppm 或 tesseract，请安装并加入启动 WarpBeam 的 PATH。",
  ocr_language_missing:"请安装所选 Tesseract 语言包，或改用已安装的语言。",
  ocr_timeout:"本地 OCR 单页超时，请拆分后重试。",ocr_failed:"本地 OCR 失败，请检查原件及语言包。",
  ocr_empty:"没有识别出新文字，已保留当前版本。可换语言、导入已有结果或配置解析服务。",
  parser_zip_failed:"下载或解包解析结果 ZIP 失败。",
  service_request_failed:"服务连接失败，请检查 Base URL、网络代理或本机服务是否已启动。",
};
const t=s=>Object.hasOwn(words,s)?words[s]:s;
function el(tag,cls="",...children){
  const x=document.createElement(tag);if(cls)x.className=cls;
  for(const c of children)if(c!=null&&c!==false)x.append(c);return x;
}
const row=(...c)=>el("div","row",...c),box=(...c)=>el("div","box",...c);
const stack=(...c)=>el("div","stack",...c),grid=(...c)=>el("div","grid",...c);
const hint=s=>el("small","",s),title=s=>el("h2","",s),quote=s=>el("blockquote","",s);
const badge=(s,cls="")=>el("span","badge"+(cls?" "+cls:""),s);
const mediaBadge=m=>m==="application/pdf"?badge("PDF","pdf"):m==="text/markdown"?badge("MD","md"):badge("TXT","txt");
const candKey=c=>[c.signal,c.bridge,c.source_ref,c.target_ref].join("|");

function clearBlobUrls(){
  for(const u of activeBlobUrls){try{URL.revokeObjectURL(u)}catch{}}
  activeBlobUrls=[];
}
function b64ToBlobUrl(b64,mime){
  const bin=atob(b64),len=bin.length,arr=new Uint8Array(len);
  for(let i=0;i<len;i++)arr[i]=bin.charCodeAt(i);
  const url=URL.createObjectURL(new Blob([arr],{type:mime}));
  activeBlobUrls.push(url);
  return url;
}
function applyMode(notify=false){
  document.body.classList.toggle("compact",compact);
  const m=$("mode");
  if(m){m.textContent=compact?"精简模式":"完整模式";m.setAttribute("aria-pressed",compact?"true":"false")}
  try{localStorage.setItem("wb_mode",compact?"compact":"full")}catch{}
  if(notify)toast(compact?"已切换至精简模式（聚焦阅读与核心动作）":"已切换至完整模式");
}
function toast(msg){
  const elToast=$("toast");if(!elToast||!msg)return;
  elToast.textContent=msg;elToast.classList.add("show");
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>elToast.classList.remove("show"),2600);
}
function inform(text=""){$($("sheet").open?"warning":"banner").textContent=text}
function btn(s,fn,cls=""){
  const b=el("button",cls,s);b.type="button";b.onclick=()=>run(fn);return b;
}
async function run(fn){
  if(busy)return;
  busy=true;$("workspace").setAttribute("aria-busy","true");inform();
  try{await fn()}catch(e){inform(t(e.message))}finally{busy=false;$("workspace").setAttribute("aria-busy","false")}
}
async function api(action,args={}){
  const r=await fetch("/library",{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+secret},
    body:JSON.stringify({action,...args})});
  if(r.status===403)throw Error("请重新打开终端中的完整地址。");
  if(r.status===413)throw Error("单个文件超过上传限制。");
  const value=await r.json();if(!r.ok)throw Error(value.error==="vectors_incomplete"?"请先点击资料库的「更新语义索引」。":value.error);return value;
}
function sheet(label,...content){
  $("sheet").classList.remove("wide-dialog");
  if(!$("sheet").open)lastTrigger=document.activeElement;
  $("subject").textContent=label;$("warning").textContent="";$("detail").replaceChildren(...content.filter(Boolean));
  if(!$("sheet").open)$("sheet").showModal();$("sheet").scrollTop=0;
}
function close(){$("sheet").close()}
$("close").onclick=close;
$("sheet").addEventListener("close",()=>{
  if(lastTrigger&&lastTrigger.isConnected&&typeof lastTrigger.focus==="function"){
    try{lastTrigger.focus()}catch{}
  }
  lastTrigger=null;
});
$("mode").onclick=()=>{compact=!compact;applyMode(true)};
if($("settings"))$("settings").onclick=()=>run(()=>openSettings(settingsTab));
function field(label,value="",type="text",placeholder=""){
  const input=el(type==="area"?"textarea":"input");if(type!=="area")input.type=type;
  input.value=value;if(placeholder)input.placeholder=placeholder;return {input,ui:el("label","",label,input)};
}
function select(label,options){
  const input=el("select");for(const [key,name] of options)input.add(new Option(name,key));
  return {input,ui:el("label","",label,input)};
}
const docInfo=id=>db.docs.find(d=>d.id===id);
const docName=id=>docInfo(id)?.title||id;
const file=ref=>docName(ref.split(":")[2]);
const refDocId=ref=>ref.split(":")[2];
const concept=id=>Object.hasOwn(db.labels,id)?db.labels[id]:id;
const today=()=>new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,10);
function setHeading(text,...tools){$("title").textContent=text;$("tools").replaceChildren(...tools.filter(Boolean))}
const render=(...nodes)=>{kbdIdx=-1;$("body").replaceChildren(stack(...nodes))};

/* Safe DOM text highlighter (zero innerHTML) */
function renderHighlightedText(container,text,needle){
  if(!needle||needle.length<3){container.append(text);return}
  const lower=text.toLowerCase(),q=needle.trim().toLowerCase();
  let idx=lower.indexOf(q);
  let len=needle.trim().length;
  if(idx<0&&q.length>40){
    const sub=q.slice(0,40);idx=lower.indexOf(sub);len=sub.length;
  }
  if(idx<0){container.append(text);return}
  if(idx>0)container.append(text.slice(0,idx));
  container.append(el("mark","hl",text.slice(idx,idx+len)));
  if(idx+len<text.length)container.append(text.slice(idx+len));
}

/* Safe DOM inline Markdown renderer (bold, inline code, highlight) */
function appendInline(parent,text,needle=""){
  const parts=text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  for(const part of parts){
    if(!part)continue;
    if(part.startsWith("`")&&part.endsWith("`")&&part.length>2){
      parent.append(el("code","",part.slice(1,-1)));
    }else if(part.startsWith("**")&&part.endsWith("**")&&part.length>4){
      const strong=el("strong","");renderHighlightedText(strong,part.slice(2,-2),needle);parent.append(strong);
    }else{
      renderHighlightedText(parent,part,needle);
    }
  }
}

/* Safe DOM-whitelisted HTML table renderer (e.g. MinerU table_body, zero XSS) */
function renderSafeHtmlTable(html,needle=""){
  const docHtml=new DOMParser().parseFromString(html,"text/html");
  const srcTable=docHtml.querySelector("table");
  if(!srcTable)return null;
  const tbl=el("table","wb-table");
  for(const rowEl of srcTable.querySelectorAll("tr")){
    const tr=el("tr","");
    for(const cell of rowEl.children){
      const tag=cell.tagName.toLowerCase();
      if(tag!=="th"&&tag!=="td")continue;
      const outCell=el(tag,"");
      const rs=cell.getAttribute("rowspan"),cs=cell.getAttribute("colspan");
      if(rs&&/^\d+$/.test(rs))outCell.setAttribute("rowspan",rs);
      if(cs&&/^\d+$/.test(cs))outCell.setAttribute("colspan",cs);
      renderHighlightedText(outCell,(cell.textContent||"").trim(),needle);
      tr.append(outCell);
    }
    if(tr.children.length)tbl.append(tr);
  }
  return tbl.children.length?el("div","md-table-wrap",tbl):null;
}

function zoomFigure(url,caption){
  const img=Object.assign(el("img",""),{src:url,alt:caption||"图表原图"});
  img.style.maxWidth="100%";img.style.height="auto";img.style.borderRadius="8px";
  sheet("图表原图",img,caption?hint(caption):null);
  $("sheet").classList.add("wide-dialog");
}

function renderFigureGallery(urls,label,caption){
  const list=(urls||[]).filter(Boolean);
  if(!list.length)return null;
  return el("div","inline-fig-grid",...list.map((u,idx)=>{
    const im=Object.assign(el("img","inline-figure"),{src:u,alt:(label||"图表")+(list.length>1?" ("+(idx+1)+")":"")});
    im.onclick=()=>zoomFigure(u,caption);
    return im;
  }));
}

async function confirmDeleteDoc(docId){
  const info=await api("delete_impact",{doc:docId});
  const impactParts=[];
  if(info.links)impactParts.push(info.links+" 条已审关系");
  if(info.notes)impactParts.push(info.notes+" 条路径笔记");
  if(info.pins)impactParts.push(info.pins+" 条跟踪结论");
  sheet("确认删除资料",
    box(
      row(badge("即将删除","danger"),el("strong","",info.title),badge("v"+info.rev,"muted")),
      hint("删除后将把该资料从当前资料库中移除并清理其全文与图表索引（原电脑文件夹中的本地原文件不会被删除）。"),
      impactParts.length
        ?el("div","risk-note","影响提醒：该资料关联了 "+impactParts.join("、")+"。删除后相关依赖将自动标记为「需要复核」。")
        :hint("当前没有已审关系或结论依赖此资料，可安全删除。")),
    row(
      btn("取消",close),
      btn("确认删除",async()=>{
        await api("delete_doc",{doc:docId});
        selected.delete(docId);
        if(readerFocus?.doc===docId)readerFocus=null;
        if(doc===docId)doc=null;
        close();
        await refresh("library");
        toast("已删除资料「"+info.title+"」");
      },"danger-solid")));
}

/* Safe DOM Markdown / HTML-table / Formula block renderer */
function renderRichBlock(text,isMarkdown,needle=""){
  const wrap=el("div","reader-para-body"+(isMarkdown?" md-rich":""));
  const trimmed=text.trim();
  // Display formula block
  if(/^\$\$[\s\S]*\$\$$/.test(trimmed)||/^\\\[[\s\S]*\\\]$/.test(trimmed)){
    const clean=trimmed.replace(/^\$\$|\$\$$/g,"").replace(/^\\\[|\\\]$/g,"").trim();
    wrap.append(el("div","formula-block",clean));
    return wrap;
  }
  // HTML table block (MinerU table_body + optional caption/footnote)
  const tblIdx=trimmed.toLowerCase().indexOf("<table");
  const tblEnd=trimmed.toLowerCase().lastIndexOf("</table>");
  if(tblIdx>=0&&tblEnd>tblIdx){
    const before=trimmed.slice(0,tblIdx).trim();
    const after=trimmed.slice(tblEnd+8).trim();
    if(before){const p=el("p","hint");renderHighlightedText(p,before,needle);wrap.append(p)}
    const safeTbl=renderSafeHtmlTable(trimmed.slice(tblIdx,tblEnd+8),needle);
    if(safeTbl)wrap.append(safeTbl);
    if(after){const p=el("p","hint");renderHighlightedText(p,after,needle);wrap.append(p)}
    return wrap;
  }
  if(!isMarkdown){
    renderHighlightedText(wrap,text,needle);
    return wrap;
  }
  // Code fence
  if(trimmed.startsWith("```")){
    const lines=trimmed.split("\n");
    const codeText=lines.slice(1,lines[lines.length-1].trim()==="```"?-1:undefined).join("\n");
    wrap.append(el("pre","",el("code","",codeText)));
    return wrap;
  }
  // Markdown pipe table (with optional leading caption line)
  const lines=trimmed.split("\n");
  const sepIdx=lines.findIndex((ln,i)=>i>0&&lines[i-1].includes("|")&&/^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$/.test(ln));
  if(sepIdx>=1){
    if(sepIdx>1){
      const cap=el("p","hint");appendInline(cap,lines.slice(0,sepIdx-1).join(" "),needle);wrap.append(cap);
    }
    const parseRow=ln=>ln.trim().replace(/^\|/,"").replace(/\|$/,"").split("|").map(s=>s.trim());
    const thead=el("thead","",el("tr","",...parseRow(lines[sepIdx-1]).map(h=>el("th","",h))));
    const tbody=el("tbody","",...lines.slice(sepIdx+1).filter(l=>l.includes("|")).map(ln=>
      el("tr","",...parseRow(ln).map(c=>{const td=el("td","");appendInline(td,c,needle);return td}))));
    wrap.append(el("div","md-table-wrap",el("table","wb-table",thead,tbody)));
    return wrap;
  }
  // Headings
  const hm=trimmed.match(/^(#{1,4})\s+(.+?)\s*#*$/);
  if(hm&&lines.length===1){
    const hTag="h"+Math.min(4,hm[1].length);
    const h=el(hTag,"");appendInline(h,hm[2],needle);wrap.append(h);return wrap;
  }
  // Bullet list
  if(lines.every(l=>/^\s*[-*+]\s+/.test(l))){
    const ul=el("ul","");
    for(const l of lines){const li=el("li","");appendInline(li,l.replace(/^\s*[-*+]\s+/,""),needle);ul.append(li)}
    wrap.append(ul);return wrap;
  }
  // Regular Markdown paragraph
  const p=el("p","");appendInline(p,trimmed,needle);wrap.append(p);
  return wrap;
}

async function openInReader({docId,ref=null,page=null,quoteText="",bbox=null}){
  if(!docId&&ref)docId=refDocId(ref);
  if(!docId)return;
  if($("sheet").open)close();
  doc=docId;query="";viewMode="reader";
  readerFocus={doc:docId,ref,page,quote:quoteText||"",bbox};
  if(page)pdfPage=page;
  else if(ref){
    try{
      const r=await api("resolve",{ref});
      if(r.page_start)pdfPage=r.page_start;
      if(!readerFocus.quote&&r.text)readerFocus.quote=r.text;
    }catch{}
  }
  await show("library");
}

async function openRawDoc(docId,page=null){
  inform("正在打开原件…");
  const raw=await api("raw_doc",{doc:docId});
  inform();
  const url=b64ToBlobUrl(raw.data_b64,raw.media_type)+(page&&raw.media_type==="application/pdf"?"#page="+page:"");
  // noopener may return null even when the new tab opened successfully.
  window.open(url,"_blank","noopener");
  const link=el("a","","若未自动打开，请点此查看原件 ↗");
  link.href=url;link.target="_blank";link.rel="noopener";
  $("banner").replaceChildren(link);
}

async function refresh(target=tab){
  db=await api("state");
  if(target===null)target=db.demo?"graph":"library";
  db.docs.sort((a,b)=>a.title.localeCompare(b.title));
  if(!db.docs.some(d=>d.id===doc))doc=db.docs[0]?.id;
  if(db.version)$("ver").textContent="WarpBeam "+db.version;
  $("identity").textContent=(db.demo?"临时示例":"本机 · "+db.domain)+"　"+db.docs.length+" 份资料";
  const propCount=(db.proposals||[]).length;
  $("graph").textContent="发现"+(propCount?" · "+propCount:"");
  const count=db.pins.filter(p=>p.stale).length+db.links.filter(x=>x.status!=="anchored"||x.decision==="pending").length+db.notes.filter(x=>!x.current).length;
  $("review").textContent="复核"+(count?" · "+count:"");
  await show(target);
}
async function show(target){
  tab=target;for(const id of ["library","graph","review"])$(id).setAttribute("aria-current",id===tab?"page":"false");
  if(tab==="library")await library();
  if(tab==="graph")await discover();
  if(tab==="review")reviews();
}
for(const id of ["library","graph","review"])$(id).onclick=()=>run(()=>refresh(id));

document.addEventListener("keydown",e=>{
  if($("sheet").open||e.metaKey||e.ctrlKey||e.altKey)return;
  const tag=document.activeElement?.tagName;
  if(tag==="INPUT"||tag==="TEXTAREA"||tag==="SELECT")return;
  if(e.key==="/"){
    const s=document.querySelector('input[type="search"]');
    if(s){e.preventDefault();s.focus()}
  }else if(e.key==="m"||e.key==="M"){
    e.preventDefault();compact=!compact;applyMode(true);
  }else if(e.key==="j"||e.key==="k"){
    const cards=[...document.querySelectorAll("#body article, #body .review-card, #body .inbox-card, #body .reader-para")];
    if(!cards.length)return;
    e.preventDefault();
    cards.forEach(c=>c.classList.remove("kbd-focus"));
    kbdIdx=e.key==="j"?Math.min(cards.length-1,kbdIdx+1):Math.max(0,kbdIdx-1);
    const cur=cards[kbdIdx];cur.classList.add("kbd-focus");
    cur.scrollIntoView({block:"nearest"});
    cur.querySelector("button.primary, button")?.focus();
  }
});

async function upload(files){
  const items=[];
  for(const f of files){
    inform("正在预检 "+f.name);
    if(f.size>32*1024*1024){items.push({name:f.name,status:"blocked",reasons:["object_too_large"]});continue}
    const bytes=new Uint8Array(await f.arrayBuffer());let raw="";
    for(let i=0;i<bytes.length;i+=32768)raw+=String.fromCharCode(...bytes.subarray(i,i+32768));
    try{items.push(...await api("upload",{name:f.name,content:btoa(raw)}))}
    catch(e){items.push({name:f.name,status:"blocked",reasons:[e.message]})}
  }
  inform();preview(items);
}
function imports(){
  const picker=el("input");picker.type="file";picker.accept=".txt,.md,.markdown,.pdf";picker.multiple=true;
  picker.onchange=()=>run(()=>upload([...picker.files]));
  const area=box(title("选择或拖入文件"),
    hint("支持 PDF（扫描件可先保留原件）、Markdown (.md) 与纯文本 (.txt)，每份至多 32 MiB。不可导入的文件会自动隔离并给出原因，不影响其余文件入库。"),
    picker);
  area.classList.add("drop");area.ondragover=e=>e.preventDefault();
  area.ondrop=e=>{e.preventDefault();run(()=>upload([...e.dataTransfer.files]))};
  sheet("导入资料",area,hint("本地资料按文件名识别版本，同名修改视为改版并追踪受影响的结论。"));
}

/* 3-Bucket Import Preview: Importable / Duplicates / Blocked (with Chinese reasons) */
function preview(items){
  const controls=[],count=hint("");
  const importable=items.filter(it=>it.status==="ready"&&it.operation!=="duplicate");
  const duplicates=items.filter(it=>it.operation==="duplicate");
  const blocked=items.filter(it=>it.status!=="ready");

  const update=()=>count.textContent="已选 "+controls.filter(c=>c.check.checked).length+" / "+importable.length+" 份可导入";
  const readyList=stack();
  for(const it of importable){
    const check=el("input");check.type="checkbox";check.onchange=update;
    const safe=it.operation==="create"&&!it.similar?.length;
    check.checked=safe;
    controls.push({check,it,safe});
    const label=el("label","check",check,mediaBadge(it.media_type),el("strong","",it.name));
    const notes=[];
    if(it.passages)notes.push(it.passages+" 段");
    if(it.base)notes.push("更新原版本 v"+it.base);
    if(it.similar?.length)notes.push("内容与已有资料相同，可能是重命名，请核对");
    if(it.impact?.links||it.impact?.notes)notes.push("改版将触发复核：关联 "+it.impact.links+" 条 · 笔记 "+it.impact.notes+" 条");
    const warns=(it.warnings||[]).filter(w=>w!=="publication_inactive"&&w!=="same_bytes").map(t);
    readyList.append(box(
      row(label,badge(t(it.operation),safe?"":"attention")),
      notes.length?hint(notes.join(" · ")):null,
      warns.length?hint("提示："+warns.join("；")):null,
      it.quality?qualitySummary(it.quality):null,
      it.quality?hint(it.quality.ocr.length||it.quality.pages.some(p=>p.flags.length)
        ?"导入仅保存本地结果。打开资料可运行离线 OCR、配置 Docling 或 MinerU，也可导入已有解析。"
        :"默认使用本地文字层。复杂表格和公式可在阅读器中复核。"):null,
      it.sample?quote(it.sample):null));
  }

  const sections=[];
  if(importable.length){
    sections.push(
      el("div","bucket-title",el("span","","可导入资料（"+importable.length+" 份）"),count),
      row(
        btn("选中新增项",()=>{for(const c of controls)c.check.checked=c.safe;update()}),
        btn("全选可导入",()=>{for(const c of controls)c.check.checked=true;update()}),
        btn("确认导入",async()=>{
          const chosen=controls.filter(c=>c.check.checked);if(!chosen.length)throw Error("请勾选要导入的资料。");
          const failed=[],warnings=[];
          for(let i=0;i<chosen.length;i+=100){
            const group=chosen.slice(i,i+100),results=await api("publish",{tickets:group.map(c=>c.it.ticket)});
            results.forEach((r,n)=>{
              if(r.error)failed.push(group[n].it.name+" · "+t(r.error));
              if(r.reparse_warning)warnings.push(group[n].it.name+" · "+t(r.reparse_warning));
            });
          }
          close();query="";offset=0;viewMode="reader";readerFocus=null;
          await refresh("library");
          const okCount=chosen.length-failed.length;
          const msg="已导入 "+okCount+" 份。"+(failed.length?"失败："+failed.join(" / "):"")+
            (warnings.length?" 增强解析未完成，保留当前索引。可在阅读器重试。"+warnings.join(" / "):"");
          inform(msg);toast(msg);
        },"primary")),
      readyList);
  }else{
    sections.push(box(title("本次没有可新增或更新的资料"),hint("请查看下方的「已在库中」或「无法导入」详情。")));
  }

  if(blocked.length){
    const bList=el("div","blocked-panel",
      row(badge("无法导入 · "+blocked.length+" 份","danger"),hint("以下文件未通过文字层预检，已被安全隔离，不会影响其他文件导入：")),
      ...blocked.map(it=>el("div","blocked-item",
        row(el("strong","",it.name),badge("已拦截","danger")),
        hint((it.reasons||["unreadable_file"]).map(t).join("；")))));
    sections.push(bList);
  }

  if(duplicates.length){
    const dupFold=el("details","fold",
      el("summary","",el("span","","已在库中且内容未变化（自动跳过）"),badge(duplicates.length+" 份","muted")),
      el("div","fold-body",...duplicates.map(it=>row(mediaBadge(it.media_type),el("span","",it.name),hint("当前版本 v"+it.base)))));
    sections.push(dupFold);
  }

  update();
  sheet("预览导入",hint("已自动区分可导入、无变化与无法导入文件。新增项已默认勾选，改版文件需手动确认。"),...sections);
}

async function source(ref){
  const item=await api("resolve",{ref});
  sheet(file(ref)+" · v"+ref.split(":")[3],
    item.status==="ok"?quote(item.text):badge(t(item.status),"attention"),
    hint(item.page_start?"第 "+item.page_start+" 页":"原文段落"),
    item.status==="ok"?row(btn("在阅读器中打开高亮 ↗",()=>openInReader({
      docId:refDocId(ref),ref,page:item.page_start||1,quoteText:item.text
    }),"primary")):null);
}

function card(hit){
  const jump=()=>openInReader({docId:hit.doc_id||refDocId(hit.ref),ref:hit.ref,page:hit.page_start||1,quoteText:hit.snippet});
  const head=el("div","row card-head",
    row(badge(file(hit.ref)),hint("v"+hit.revision+(hit.page_start?" · p."+hit.page_start:""))),
    row(btn("跳转到全文此段 ↗",jump),btn("联读",()=>investigate(hit),"primary")));
  const q=quote(hit.snippet);
  q.style.cursor="pointer";q.title="点击直接跳转到全文对应文段并高亮";
  q.onclick=()=>run(jump);
  const figImg=renderFigureGallery(hit.image_urls||(hit.image_url?[hit.image_url]:[]),hit.asset_label,hit.snippet);
  const sub=el("div","row actions-sub",
    btn("找联系",async()=>{
      const edge=db.links.find(l=>l.source===hit.ref&&l.status==="anchored"&&l.decision!=="rejected");
      if(edge){focusEdge=edge.id;await show("graph")}else await related(hit);
    }),
    btn("添加关系",()=>annotate(hit)),
    btn("跟踪结论",()=>pin(hit)));
  return el("article","",head,figImg,q,sub);
}

async function investigate(hit){
  const pair=await api("investigate",{ref:hit.ref,hops:2,limit:5});
  const rows=pair.results.map(h=>{
    const hopLabel=h.hops===2?"2 跳出处 · "+h.bridge:h.hops===1?"1 跳出处 · "+h.bridge:(h.bridge?"待核 · "+h.bridge:"证据不足");
    const slots=h.path?.length?el("div","slots",
      el("span","slot",file(h.path[0].from_ref)),
      ...h.path.flatMap((s,idx)=>[
        el("span","slot-arrow","→"),
        el("span","slot "+(idx===h.path.length-1?"target-slot":"bridge-slot"),
          file(s.to_ref)+" · "+s.bridge)
      ])
    ):null;
    const previewBox=el("div","");
    const bridgeBtn=h.path?.length===2?btn("查看桥接原文",async()=>{
      if(previewBox.firstChild){previewBox.replaceChildren();return}
      const bItem=await api("resolve",{ref:h.path[0].to_ref});
      previewBox.replaceChildren(el("div","bridge-preview",
        hint("桥接原段 · "+file(h.path[0].to_ref)+"（"+h.path[0].bridge+"）"),
        quote(bItem.status==="ok"?bItem.text:t(bItem.status))));
    }):null;
    return box(
      row(badge(file(h.ref)),badge(hopLabel,"attention")),
      slots,
      hint(h.path?.length?t(h.signal)+(h.hops===2?" · 经桥接文档两跳核验":" · 直接出处核验"):h.signal==="linear"?"关键词与语义融合召回":"关键词检索命中"),
      quote(h.text),
      previewBox,
      row(
        btn("在阅读器高亮 ↗",()=>openInReader({docId:h.doc_id||refDocId(h.ref),ref:h.ref,quoteText:h.text}),"primary"),
        btn("查看原文",()=>source(h.ref)),
        bridgeBtn,
        btn("标注此段",()=>annotate({ref:h.ref,snippet:h.text}))));
  });
  sheet("跨文档联读",
    hint(rows.length?(pair.status==="needs_review"?"支持最多 2 跳有出处跨文档联读。点击「在阅读器高亮」可直接跳转原文页面并框出出处。":"仅找到关键词/语义线索（当前无直接出处），请核对上下文。"):
      "未找到其他文档的匹配段落。"),
    box(hint("起点原段 · "+file(hit.ref)),quote(pair.text)),
    ...rows,
    btn("换词补检",()=>related(hit)));
}

async function related(hit){
  const key=field("连接词或原文短语",hit.snippet.match(/([A-Za-z0-9]+)\s*(?:指|means)/i)?.[1]||"");
  const list=stack();
  async function find(){
    const rows=(await api("search",{query:key.input.value})).filter(h=>h.doc_id!==hit.doc_id);
    list.replaceChildren(hint(rows.length?"仅匹配关键词。请比对定义与单位。":"前 50 项中没有其他文档，请换一个词。"),
      ...rows.map(h=>box(hint(file(h.ref)),quote(h.snippet),
        row(btn("在阅读器高亮 ↗",()=>openInReader({docId:h.doc_id,ref:h.ref,page:h.page_start||1,quoteText:h.snippet})),
            btn("标注此段",()=>annotate(h))))));
  }
  sheet("从原文找线索",quote(hit.snippet),key.ui,row(btn("补充检索",find,"primary"),btn("标注起点",()=>annotate(hit))),list);
  if(key.input.value)await find();
}

/* Full-Document Reader + PDF Visual BBox Stage + Asset Gallery */
let parserProbe=null;
function mineruLink(){
  const link=el("a","","前往 MinerU API 管理页申请 Token ↗");
  link.href="https://mineru.net/apiManage/docs";link.target="_blank";link.rel="noopener noreferrer";
  return link;
}
function qualitySummary(q){
  const missing=q.ocr.length?" · 待 OCR 或空白 "+q.ocr.length+" 页":"";
  const risks=q.pages.filter(p=>p.flags.length);
  return stack(row(badge("文字覆盖 "+q.covered+" / "+q.count+" 页"+missing,risks.length?"attention":"")),
    risks.length?hint(risks.slice(0,4).map(r=>"第 "+r.page+" 页 "+r.flags.map(t).join("、")).join(" · ")+(risks.length>4?" …":"")):null);
}
async function parserQuota(provider){
  const s=await api("parser_quota",{provider});
  const jobs=field("累计任务上限",s.job_limit??"","number"), pages=field("累计页数上限",s.page_limit??"","number");
  for(const item of [jobs,pages]){item.input.min=0;item.input.max=1000000000;item.input.required=true}
  sheet("解析预算 · "+provider,
    title(s.reserved_jobs+" 个任务 · "+s.reserved_pages+" 页已计入预算"),
    hint("已完成 "+s.completed+" · 未决 "+s.unresolved+" · 样例 "+s.probes+" · 拒绝上传 "+s.rejected),
    hint("命中缓存 "+s.cache_hits+" 次，共复用 "+s.reused_pages+" 页"),
    hint("全库 "+s.documents+" 份文档 · "+s.unique_files+" 种文件内容 · "+s.cache_entries+" 份缓存，"+Math.ceil(s.cache_bytes/1024)+" KB"),
    hint("仅统计本库启用记账后的请求。样例计入预算，未决任务保留额度。服务商余额请在服务商处核对。"),
    hint(s.jobs_left==null?"尚未设置上限。":"剩余 "+s.jobs_left+" 个任务 · "+s.pages_left+" 页"),
    row(jobs.ui,pages.ui),hint("填 0 暂停新任务。仍可读取缓存和恢复已提交的任务。"),
    row(btn("返回设置",()=>openSettings("parser")),btn("保存预算",async()=>{
      if(!jobs.input.reportValidity()||!pages.input.reportValidity())return;
      await api("set_parser_quota",{provider,jobs:jobs.input.valueAsNumber,pages:pages.input.valueAsNumber});
      await parserQuota(provider);
    },"primary")));
}
function verifySample(cfg,full){
  const destination=(cfg.base_url||({mineru:"https://mineru.net",docling:"http://127.0.0.1:5001",mistral_ocr:"https://api.mistral.ai/v1/ocr"})[cfg.provider]).replace(/\/+$/,"");
  sheet("验证认证与解析",title(cfg.provider+" · "+destination),
    hint("仅发送内置单页样例 WarpBeam 7319，不读取资料库。可能产生费用，金额未知。MinerU 会使用服务返回的签名存储地址。"),
    row(btn("取消",close),btn("仅发送样例",async()=>{
      inform("正在验证服务…");
      parserProbe=await api("probe_parser",{confirm_sample:true,destination});
      sheet("样例验证通过",quote("已收到样例数字 7319。发送原件前仍需逐份确认。"),
        btn(full?"返回解析与复核":"完成",()=>full?reviewPDF(full):close(),"primary"));
    },"primary")));
}
function reviewPDF(full){
  const args={doc:full.id,rev:full.rev,sha256:full.sha256};
  const cfg=db.services.parser, q=full.quality;
  const lang=select("识别语言",[["chi_sim+eng","简体中文 + 英文"],["eng","英文"],["chi_sim","简体中文"]]);
  const file=el("input");file.type="file";file.accept=".zip,.json";file.setAttribute("aria-label","已有解析文件");
  const done=async(action,opts)=>{
    await api(action,{...args,...opts});close();readerFocus=null;offset=0;await refresh("library");
    toast(action==="rollback_parse"?"已恢复上一版解析":"已应用解析，请复核引用");
  };
  async function previewResult(opts,action="preview_parse"){
    inform("正在处理，请保留此窗口…");
    const r=await api(action,{...args,...opts});
    const ticket=r.ticket;
    const changes=stack();
    if(r.changes.length){
      const pg=select("差异页",r.changes.map((x,i)=>[String(i),"第 "+x.page+" 页"]));
      const detail=stack();
      pg.input.onchange=()=>{
        const x=r.changes[Number(pg.input.value)];
        detail.replaceChildren(hint("当前"),quote(x.before||"无文字"),hint("待应用"),quote(x.after||"无文字"),
          btn("打开对应原页",()=>openRawDoc(full.id,x.page)));
      };
      pg.input.value="0";pg.input.onchange();changes.append(pg.ui,detail);
    }
    sheet("预览解析差异",title(full.title),hint(r.version+" · "+r.before+" → "+r.after+" 段 · "+r.changes.length+" 页文字变化"),
      qualitySummary(r.quality),hint("将整份替换当前索引，仅保留上一版可回退。变化的引文需复核。"),changes,
      row(btn("保留当前结果",async()=>{await api("cancel_parse",{...args,ticket});close()}),
        btn("应用解析",()=>done("apply_parse",{ticket}),"primary")));
  }
  const actions=row(btn("配置解析服务",()=>openSettings("parser")));
  if(cfg.provider!=="builtin"){
    actions.append(btn("解析预算",()=>parserQuota(cfg.provider)));
    api("parse_cache_status",args).then(s=>{
      if(s.state==="ready")actions.prepend(btn("复用本地解析",()=>previewResult({mode:"cached"}),"primary"));
      else if(s.state==="unresolved"&&cfg.provider==="mineru")
        actions.prepend(btn("恢复原任务",()=>previewResult({mode:"external",confirm_file:true,
          max_pages:full.page_count,destination:"https://mineru.net"},"resume_parser")));
      else actions.append(btn("验证样例",()=>verifySample(cfg,full)));
    }).catch(()=>actions.append(hint("暂时无法读取缓存状态")));
    if(parserProbe?.provider===cfg.provider)actions.append(btn("使用 "+cfg.provider,()=>{
      const confirmed=parserProbe;
      sheet("确认发送原件",title(full.title+" · v"+full.rev),
        quote(confirmed.destination),hint("只发送这一份完整 PDF。可能产生费用，金额未知。MinerU 还会使用服务返回的签名存储地址。"),
        row(btn("取消",close),btn("发送这份 PDF",()=>previewResult({mode:"external",...confirmed,confirm_file:true}),"primary")));
    }));
  }
  const original=el("details","",el("summary","","按页查看风险和清洗前文字"));
  const pg=select("核对页",Array.from({length:full.page_count},(_,i)=>{
    const r=q?.pages[i];
    return [String(i+1),"第 "+(i+1)+" 页"+(r?" · "+r.chars+" 字 · "+(r.flags.map(t).join("、")||"未发现异常"):"")];
  }));
  const raw=el("pre","");
  original.append(pg.ui,btn("读取清洗前文字",async()=>{
    raw.textContent=(await api("original_page",{...args,page:Number(pg.input.value)})).text||"无文字层";
  }),raw);
  sheet("解析与复核",title(full.title),q?qualitySummary(q):null,original,
    full.parse_meta?.id?row(hint(full.parse_meta.version+" · 配置 "+full.parse_meta.config_sha256.slice(0,12)),
      btn("回退上一版",()=>sheet("确认回退",hint("恢复上一版解析、附件和索引。"),row(btn("取消",close),
        btn("确认回退",()=>done("rollback_parse",{id:full.parse_meta.id})))))):null,
    box(title("本机 OCR"),hint("仅识别原件中无文字或乱码的页，保留可读文字层。需 pdftoppm、Tesseract 和语言包。结果将基于原件重新生成。"),
      lang.ui,btn("离线识别并预览",()=>previewResult({mode:"ocr",language:lang.input.value}),"primary")),
    box(title("已有解析结果"),hint("Paper Schema JSON 或 MinerU ZIP，最多 12 MiB。原件 SHA-256"),quote(full.sha256),file,
      btn("预览文件",async()=>{
        const f=file.files[0];if(!f)throw Error("请先选择已有解析文件");
        if(f.size>12*1024*1024)throw Error("result_too_large");
        const bytes=new Uint8Array(await f.arrayBuffer());let raw="";
        for(let i=0;i<bytes.length;i+=32768)raw+=String.fromCharCode(...bytes.subarray(i,i+32768));
        await previewResult({mode:"import",content:btoa(raw)});
      })),
    box(title("复杂版面、表格与公式"),hint("可使用本机 Docling 或配置 MinerU。先验证内置样例，再单独确认原件。"),actions));
}

async function renderDocumentPanel(docId){
  clearBlobUrls();
  const full=await api("document",{doc:docId});
  const isPdf=full.media_type==="application/pdf";
  const isMd=full.media_type==="text/markdown";
  const focusHere=readerFocus&&readerFocus.doc===docId?readerFocus:null;

  // Header & View Switcher (Chunks tab is full-only in Compact Mode)
  const seg=el("div","seg",
    (() => {const b=btn("原文阅读",()=>{viewMode="reader";return library()},"seg-btn");b.setAttribute("aria-pressed",viewMode==="reader"?"true":"false");return b})(),
    (() => {const b=btn("图表与公式 ("+full.assets.length+")",()=>{viewMode="assets";return library()},"seg-btn");b.setAttribute("aria-pressed",viewMode==="assets"?"true":"false");return b})(),
    (() => {const b=btn("证据切片 ("+full.passages.length+")",()=>{viewMode="chunks";return library()},"seg-btn full-only");b.setAttribute("aria-pressed",viewMode==="chunks"?"true":"false");return b})()
  );

  const metaBits=[mediaBadge(full.media_type),badge("v"+full.rev,"muted")];
  if(isPdf&&full.page_count)metaBits.push(hint("共 "+full.page_count+" 页"));
  const countHint=hint(full.passages.length+" 个定位段");countHint.classList.add("full-only");metaBits.push(countHint);
  if(full.parsed_provider)metaBits.push(badge("已由 "+full.parsed_provider+" 精提取"));
  if(full.assets.length){const ab=badge(full.assets.length+" 项图表/公式资产");ab.classList.add("full-only");metaBits.push(ab)}

  const reparseBtn=isPdf?btn("解析与复核",()=>reviewPDF(full)):null;
  const header=el("div","reader-head",
    stack(el("h2","",full.title),row(...metaBits)),
    row(seg,reparseBtn,btn("原件新窗打开 ↗",()=>openRawDoc(docId)),btn("删除资料",()=>confirmDeleteDoc(docId),"danger-btn")));

  const content=stack(header);
  if(isPdf&&full.quality)content.append(qualitySummary(full.quality));
  if(isPdf&&!full.passages.length){
    content.append(box(title("待 OCR · 暂无检索证据"),hint("原件已保留。点击「解析与复核」选择文字识别方式。")));
    return box(content);
  }

  // Active highlight jump banner
  if(focusHere&&(focusHere.quote||focusHere.ref)){
    content.append(el("div","hl-banner",
      el("span","","已为你定位到目标证据"+(focusHere.page?"（第 "+focusHere.page+" 页）":"")+"并高亮标出。"),
      btn("清除高亮",()=>{readerFocus=null;return library()},"ghost")));
  }

  // Tab 2: Phase 2 Structured Assets Gallery (Tables / Figures / Formulas)
  if(viewMode==="assets"){
    const tabs=row(...[["all","全部 ("+full.assets.length+")"],["table","表格"],["figure","图表"],["formula","公式"]].map(([k,lbl])=>{
      const b=btn(lbl,()=>{assetFilter=k;return library()},assetFilter===k?"primary":"");return b;
    }));
    const list=full.assets.filter(a=>assetFilter==="all"||a.asset_type===assetFilter);
    if(!list.length){
      content.append(tabs,box(title("当前文档未检测到对应资产"),
        hint(isPdf?"支持自动识别 Table / 表、Fig. / 图、以及 LaTeX/数学公式。安装可选 Apache-2.0 引擎 pypdfium2 + Pillow 可开启 PDF 逐页画框高亮。":"在 Markdown 中使用表格（| col |）、公式块（$$...$$）或图注（Fig. 1 / Table 1）即可自动归档。")));
      return box(content);
    }
    const cards=list.map(a=>{
      const imgHost=el("div","");
      const loadImgBtn=a.has_image?btn("按需加载原图",async()=>{
        if(imgHost.firstChild){imgHost.replaceChildren();return}
        const res=await api("get_resource",{ref:a.ref,include_image:true});
        const gal=renderFigureGallery(res.image_urls||[],a.asset_label,a.text);
        imgHost.replaceChildren(gal||hint("当前页面未检测到可提取的位图（可能为矢量图，请点击「原件新窗打开」查看）。"));
        if(res.image_match==="candidate")imgHost.prepend(hint("同页候选图片，未确认与图注对应"));
      }):null;
      return el("div","asset-card",
        row(badge(t(a.asset_type),a.asset_type==="table"?"":"attention"),
          a.asset_label?el("strong","",a.asset_label):null,
          a.page?hint("第 "+a.page+" 页"):null,
          a.section?hint("章节："+a.section):null),
        a.headers?.length?stack(hint("表头资产字段："),el("div","header-chips",...a.headers.map(h=>el("span","header-chip",h)))):null,
        imgHost,
        renderRichBlock(a.text,isMd||Boolean(full.parsed_provider)||a.asset_type==="table",""),
        row(
          btn("在原文中定位 ↗",()=>openInReader({docId,ref:a.ref,page:a.page||1,quoteText:a.text,bbox:a.bbox}),"primary"),
          loadImgBtn,
          isPdf&&a.page?btn("新窗看第 "+a.page+" 页 PDF ↗",()=>openRawDoc(docId,a.page)):null,
          btn("跨文档联读",()=>investigate({ref:a.ref,snippet:a.text,doc_id:docId})),
          btn("跟踪此资产",()=>pin({ref:a.ref,snippet:a.text,doc_id:docId}))));
    });
    content.append(tabs,...cards);
    return box(content);
  }

  // Tab 3: Chunks view (secondary power-user mode)
  if(viewMode==="chunks"){
    const slice=full.passages.slice(offset,offset+20);
    const cards=slice.map(p=>card({ref:p.ref,doc_id:docId,revision:full.rev,page_start:p.page,snippet:p.text,asset_label:p.asset_label}));
    content.append(...cards,row(
      offset?btn("上一页",()=>{offset=Math.max(0,offset-20);return library()}):null,
      offset+20<full.passages.length?btn("下一页",()=>{offset+=20;return library()}):null));
    return box(content);
  }

  // Tab 1 (DEFAULT): Route A Sub-20ms Snappy Document View + Sticky Scroll Index (native PDF handoff)
  const richFormat=isMd||Boolean(full.parsed_provider);
  if(full.outline?.length){
    const bar=el("div","outline-bar",...full.outline.slice(0,18).map(o=>
      btn(o.section+(o.page?" · p."+o.page:""),()=>{
        readerFocus={doc:docId,ref:o.ref,page:o.page||1,quote:""};
        const nodeEl=document.querySelector('[data-ref="'+CSS.escape(o.ref)+'"]');
        if(nodeEl){
          document.querySelectorAll(".reader-para.reader-focus").forEach(x=>x.classList.remove("reader-focus"));
          nodeEl.classList.add("reader-focus");
          nodeEl.scrollIntoView({behavior:"smooth",block:"center"});
        }
      },"outline-pill")));
    content.append(bar);
  }

  if(isPdf){
    const readerNodes=[];
    const pageAnchors=[];
    let lastPage=null;
    for(const p of full.passages){
      if(p.page&&p.page!==lastPage){
        lastPage=p.page;
        const pg=p.page;
        const divEl=el("div","page-divider",
          el("span","","第 "+pg+" 页"+(p.section?" · "+p.section.slice(0,28):"")),
          row(btn("新窗看第 "+pg+" 页 PDF ↗",()=>openRawDoc(docId,pg),"ghost")));
        divEl.dataset.pageAnchor=String(pg);
        readerNodes.push(divEl);
        pageAnchors.push({pg,el:divEl,section:p.section||""});
      }
      readerNodes.push(buildReaderParagraph(p,docId,full.rev,richFormat,focusHere));
    }

    const scrollPane=el("div","reader-scroll",el("div","reader-doc",...readerNodes));
    const idxPills=new Map();
    const scrollIndex=el("nav","scroll-index",
      el("div","scroll-index-title","页码"),
      ...pageAnchors.map(({pg,el:anchorEl,section})=>{
        const pill=el("button","idx-pill"+(pg===pdfPage?" active":""),"p."+pg);
        pill.type="button";
        pill.title="第 "+pg+" 页"+(section?" · "+section:"");
        pill.onclick=()=>{
          anchorEl.scrollIntoView({behavior:"smooth",block:"start"});
          idxPills.forEach((b,k)=>b.classList.toggle("active",k===pg));
        };
        idxPills.set(pg,pill);
        return pill;
      }));
    scrollIndex.setAttribute("aria-label","原文页码滚动索引");

    if(typeof IntersectionObserver!=="undefined"&&pageAnchors.length>1){
      const obs=new IntersectionObserver(entries=>{
        const visible=entries.filter(e=>e.isIntersecting).sort((a,b)=>a.boundingClientRect.top-b.boundingClientRect.top);
        if(visible.length){
          const curPg=parseInt(visible[0].target.dataset.pageAnchor,10);
          idxPills.forEach((b,k)=>b.classList.toggle("active",k===curPg));
        }
      },{root:scrollPane,rootMargin:"-8% 0px -75% 0px",threshold:0});
      pageAnchors.forEach(a=>obs.observe(a.el));
    }

    content.append(el("div","reader-workspace",scrollPane,pageAnchors.length>1?scrollIndex:null));
    return box(content);
  }

  // Continuous Full-Document Reader for Markdown & Plain Text (+ section Scroll Index when >= 3 sections)
  const readerDoc=el("div","reader-doc",...full.passages.map(p=>buildReaderParagraph(p,docId,full.rev,richFormat,focusHere)));
  if(full.outline?.length>=3){
    const scrollPane=el("div","reader-scroll",readerDoc);
    const scrollIndex=el("nav","scroll-index",
      el("div","scroll-index-title","目录"),
      ...full.outline.slice(0,24).map((o,i)=>{
        const pill=el("button","idx-pill",String(i+1));
        pill.type="button";pill.title=o.section;
        pill.onclick=()=>{
          const nodeEl=scrollPane.querySelector('[data-ref="'+CSS.escape(o.ref)+'"]');
          if(nodeEl)nodeEl.scrollIntoView({behavior:"smooth",block:"center"});
        };
        return pill;
      }));
    content.append(el("div","reader-workspace",scrollPane,scrollIndex));
  }else{
    content.append(readerDoc);
  }
  return box(content);
}

function buildReaderParagraph(p,docId,rev,isMd,focusHere,onSelect=null){
  const isTarget=Boolean(focusHere&&(focusHere.ref===p.ref||(focusHere.quote&&p.text.includes(focusHere.quote.slice(0,48)))));
  const para=el("div","reader-para"+(isTarget?" reader-focus":""));
  para.dataset.ref=p.ref;
  if(onSelect){
    para.onclick=e=>{
      if(e.target.closest("button,a,img"))return;
      document.querySelectorAll(".reader-para.reader-focus").forEach(x=>x.classList.remove("reader-focus"));
      para.classList.add("reader-focus");
      onSelect(p.page,p.text,p.bbox);
    };
  }
  if(p.asset_type&&p.asset_type!=="text"){
    para.append(row(badge(t(p.asset_type),p.asset_type==="table"?"":"attention"),p.asset_label?hint(p.asset_label):null));
  }
  const figEl=renderFigureGallery(p.image_urls||(p.image_url?[p.image_url]:[]),p.asset_label,p.text);
  if(figEl)para.append(figEl);
  para.append(renderRichBlock(p.text,isMd,isTarget?(focusHere.quote||""):""));
  const hit={ref:p.ref,doc_id:docId,revision:rev,page_start:p.page,snippet:p.text};
  para.append(el("div","reader-para-actions",
    btn("联读",()=>investigate(hit),"primary"),
    btn("找联系",async()=>{
      const edge=db.links.find(l=>l.source===p.ref&&l.status==="anchored"&&l.decision!=="rejected");
      if(edge){focusEdge=edge.id;await show("graph")}else await related(hit);
    },"ghost full-only"),
    btn("添加关系",()=>annotate(hit),"ghost full-only"),
    btn("跟踪结论",()=>pin(hit),"ghost full-only")));
  return para;
}

async function library(){
  const compare=btn("对照已选 ("+selected.size+")",async()=>{
    if(selected.size<2)throw Error("请勾选至少两份资料。");
    const cols=[];
    for(const id of selected){
      let index=0;const content=stack();
      async function page(){
        const hits=await api("passages",{doc:id,offset:index});
        content.replaceChildren(...hits.slice(0,20).map(h=>quote(h.snippet)),row(
          index?btn("上一页",()=>{index-=20;return page()}):null,
          hits.length>20?btn("下一页",()=>{index+=20;return page()}):null));
      }
      await page();cols.push(box(title(docName(id)),content));
    }
    setHeading("原文对照",btn("返回资料库",library));render(grid(...cols));
  });
  compare.classList.add("full-only");
  const rescanBtn=db.folder?btn("重新扫描",async()=>preview(await api("scan")),"full-only"):null;
  setHeading("资料库",
    rescanBtn,
    db.semantic?btn("更新语义索引",async()=>{
      inform("正在本机编码，请稍候…");
      const s=await api("sync_passages");
      const msg="语义索引已更新 · 新编码 "+s.indexed+" 段，复用 "+s.reused+" 段";
      inform(msg);toast(msg);
    },"full-only"):null,
    compare,
    btn("导入资料",imports,"primary"));

  const search=field("搜索",query,"search").input;
  search.setAttribute("aria-label","搜索资料");search.placeholder="输入问题找证据，或按 Enter 搜索原文（快捷键 /）";
  async function locate(){
    const question=search.value.trim();
    if(!question)throw Error("请先输入想查证的问题。");
    inform("正在库内筛选原段…");
    const hits=await api("locate",{query:question});
    inform();
    const rows=hits.map(h=>box(
      row(badge(file(h.ref)),hint("v"+h.ref.split(":")[3])),
      quote(h.text),hint(h.matched_terms.length?"命中词 · "+h.matched_terms.join(" / "):"未匹配关键词，请核对上下文。"),
      h.shared_names?.length?hint("共同名称 · "+h.shared_names.join(" / ")+"。请核对是否同义。"):null,
      ...h.reviewed_links.map(edge=>row(badge("已审关系"),hint(concept(edge.left)+" → "+concept(edge.right)),
        btn("查看关系图",async()=>{focusEdge=edge.id;close();await show("graph")}))),
      row(
        btn("在阅读器高亮 ↗",()=>openInReader({docId:h.doc_id,ref:h.ref,quoteText:h.text}),"primary"),
        btn("联读此段",()=>investigate({ref:h.ref,snippet:h.text,doc_id:h.doc_id})),
        btn("跟踪此段",()=>pin({ref:h.ref,snippet:h.text,doc_id:h.doc_id})))));
    sheet("问题对应的原段",title(question),
      hint(hits.length?(db.semantic?"混合检索（无重排弹性选段）":"关键词检索")+" · "+new Set(hits.map(h=>h.doc_id)).size+" 份资料（"+hits.length+" 段原段）。点击「在阅读器高亮」直达原文。":"没有匹配的原段，请缩短问题或换用原文术语。"),
      ...rows);
  }
  const find=()=>{query=search.value.trim();offset=0;return library()};
  search.onkeydown=e=>{if(e.key==="Enter")run(find)};

  if(!db.docs.length){
    const tour=async()=>{
      const samples=await api("example");
      sheet("示例联读",title("访问令牌何时需要持有证明？"),
        hint("示例摘自公开 IETF 规范。注意两份资料适用的条件。关闭后示例不会留在你的资料库。"),
        grid(...samples.map(s=>box(badge(s.title),quote(s.text),
          hint(s.stance==="observed"?"DPoP 使用密钥对证明持有。":"Bearer 令牌本身不要求持有证明。")))),
        row(btn("导入我的资料",imports,"primary"),btn("返回",close)));
    };
    render(box(title("从一份资料开始"),hint("资料保存在本机，支持 PDF / Markdown / TXT。先试读公开规范，或直接导入自己的资料夹。"),
      row(btn("选择资料",imports,"primary"),btn("试读公开示例",tour))),
      grid(box(title("01　整篇阅读"),hint("导入后直接看完整原文与图表资产，无需在碎块堆里翻找。")),
           box(title("02　主动发现"),hint("系统与可选 AI 自动推跨文档线索，你只需一键看原文高亮并点采纳。")),
           box(title("03　版本追踪"),hint("记录结论依赖的原段。规范/论文改版后，进度轨精准标出需复核项。"))));return;
  }

  const list=stack();list.classList.add("documents");
  for(const d of db.docs){
    const check=el("input");check.type="checkbox";check.checked=selected.has(d.id);
    check.setAttribute("aria-label","选择 "+d.title);
    check.onchange=()=>{if(check.checked)selected.add(d.id);else selected.delete(d.id);
      compare.textContent="对照已选 ("+selected.size+")"};
    const ac=d.asset_counts||{};
    const assetSummary=[ac.table?ac.table+"表":"",ac.figure?ac.figure+"图":"",ac.formula?ac.formula+"式":""].filter(Boolean).join(" · ");
    const b=btn("",()=>{query="";doc=d.id;offset=0;pdfPage=1;readerFocus=null;return library()});
    b.replaceChildren(
      el("span","",d.title+" · v"+d.rev+(d.pending_ocr?" · 待 OCR":"")),
      el("div","pick-meta",mediaBadge(d.media_type),assetSummary?el("span","",assetSummary):null));
    b.setAttribute("aria-pressed",doc===d.id&&!query?"true":"false");
    list.append(el("div","pick",check,b));
  }

  let rightPanel;
  if(query){
    const hits=await api("search",{query});
    const cards=stack(...hits.slice(0,50).map(card));
    if(!hits.length)cards.append(box(title("没有匹配段落"),hint("请尝试更短的关键词，或点击「按问题找证据」。")));
    rightPanel=cards;
  }else{
    rightPanel=await renderDocumentPanel(doc);
  }

  render(row(search,btn("按问题找证据",locate,"primary"),btn("搜索",find),query?btn("清除",()=>{query="";return library()}):null),
    el("div","split",list,rightPanel));

  // Auto-scroll highlighted paragraph into view reliably after layout
  if(!query&&readerFocus&&readerFocus.doc===doc){
    requestAnimationFrame(()=>{
      const focused=document.querySelector(".reader-para.reader-focus")
        ||(readerFocus.ref&&document.querySelector('[data-ref="'+CSS.escape(readerFocus.ref)+'"]'));
      if(focused)focused.scrollIntoView({behavior:"smooth",block:"center"});
    });
  }
}

function annotate(hit,prefill=null){
  const parts=hit.snippet.split(/(?<=[。！？])|(?<=\.)\s/).filter(Boolean);
  const lhs=field("起点概念",prefill?.left||""),rhs=field("终点概念",prefill?.right||"");
  const kind=select("关系",[["mentions","提及"],["cites","引用"],["estimates","估计"],["observed","观察到关联"],["not_observed","未观察到关联"]]);
  if(prefill?.kind&&["mentions","cites","estimates"].includes(prefill.kind))kind.input.value=prefill.kind;
  const side=select("定义对应",[["right","终点"],["left","起点"]]);
  const key=field("连接概念的完整定义与单位（原文）",prefill?.definition||parts.find(s=>/指|means|defined as/i.test(s))||"","area");
  const match=!prefill&&key.input.value.match(/^([a-z0-9_-]+)\s*(?:指|means|defined as)/i);
  if(match){
    const term=match[1],i=parts[0].indexOf(term);
    if(i>=0&&i<5){lhs.input.value=term;side.input.value="left"}
    else rhs.input.value=term;
  }
  const citation=field("逐字证据",prefill?.quote||parts[0]||hit.snippet,"area"),condition=field("条件（可选，原文）"),sign=field("提案署名",author);
  kind.input.onchange=()=>side.input.value=kind.input.value.includes("observed")?"left":"right";
  sheet("添加待核关系",quote(hit.snippet),grid(lhs.ui,rhs.ui),grid(kind.ui,side.ui),key.ui,citation.ui,condition.ui,sign.ui,
    hint("同一连接概念应使用相同名称。定义留空会保留为线索。"),
    btn("提交待核",async()=>{
      const rel=kind.input.value,obs=rel.includes("observed");author=sign.input.value;
      await api("propose",{ref:hit.ref,left:lhs.input.value,right:rhs.input.value,
        quote:citation.input.value.trim(),definition:key.input.value.trim(),condition:condition.input.value.trim(),
        side:side.input.value,kind:obs?"association":rel,stance:obs?rel:"neutral",author});
      close();await refresh("review");toast("已提交待核关系");
    },"primary"));
}
function pin(hit){
  const name=field("我的结论","","area"),day=field("原版发布日期",today(),"date"),who=field("署名",author);
  sheet("跟踪这条结论",quote(hit.snippet),name.ui,day.ui,who.ui,btn("保存依赖",async()=>{
    author=who.input.value;await api("pin",{title:name.input.value,date:day.input.value,author,ref:hit.ref});
    close();await refresh("review");toast("已登记结论依赖");
  },"primary"));
}
async function edition(pin){
  const day=field("核验日期",today(),"date"),who=field("复核署名",author),view=stack();
  const docSelect=select("新版资料",db.docs.map(d=>[d.id,d.title+" · v"+d.rev]));
  docSelect.input.value=pin.doc;
  const relation=select("版次关系",[["revision","同文档修订"],["supersedes","替代"],["updates","补充更新"],["partial","部分替代"]]);
  const pub=field("新版发布日期",today(),"date"),effective=field("适用起日",today(),"date");
  async function inspect(){
    const date=day.input.value,diff=await api("compare",{project:pin.project,date});
    const item=diff.items[0],priority=diff.review[0]?.priority;
    const action=async decision=>{
      await api("decide",{project:pin.project,date,ticket:diff.ticket,author:who.input.value,decision});
      close();await refresh("review");const msg="已记录决定。原引文不会自动换绑。";inform(msg);toast(msg);
    };
    view.replaceChildren(row(badge(t(priority||"current"),priority?"attention":""),
      hint("引用 "+item.citation+" · "+diff.applicability+" · "+t(item.change))),
      hint("复核历史　"+(pin.reviews.map(t).join(" → ")||"尚无记录")));
    if(item.source)view.append(btn("原引文",()=>source(item.source)));
    if(item.candidate)view.append(quote((await api("resolve",{ref:item.candidate})).text||"资料已更新，请重新核验"));
    if(item.context_unknown)view.append(hint("未检测到上级标题，请人工核对适用范围与跨节定义。"));
    else if(item.change==="identical"||item.change==="moved")view.append(hint("仅比对正文与可识别的标题。请另核对适用范围和跨节定义。"));
    if(priority)view.append(row(...["revise","retain","defer"].map(d=>btn(t(d),()=>action(d)))));
  }
  const apply=async()=>{
    const hit=(await api("passages",{doc:docSelect.input.value}))[0];
    if(!hit)throw Error("没有可选段落");
    await api("select",{project:pin.project,seq:pin.seq,ref:hit.ref,author:who.input.value,
      relation:relation.input.value,published:pub.input.value,effective:effective.input.value});
    close();await refresh("review");await edition(db.pins.find(x=>x.project===pin.project));
  };
  sheet("版次与审核",title(pin.title),grid(day.ui,who.ui),view,
    box(title("为这条结论选版"),docSelect.ui,relation.ui,grid(pub.ui,effective.ui),btn("确认采用此版",apply)));
  day.input.onchange=()=>run(inspect);await inspect();
}

function step(edge){
  return box(row(badge(file(edge.source)),hint(t(edge.relation||edge.kind)+" · "+t(edge.decision))),
    quote(edge.evidence[0].text),
    edge.target_evidence?box(row(badge(file(edge.target)),btn("查看另一端原文",()=>source(edge.target))),
      quote(edge.target_evidence.text)):null,
    hint([edge.condition,edge.stance==="neutral"?"":t(edge.stance)].filter(Boolean).join(" · ")),
    row(
      btn("在阅读器高亮 ↗",()=>openInReader({docId:refDocId(edge.source),ref:edge.source,quoteText:edge.evidence[0].text}),"primary"),
      btn("查看原文",()=>source(edge.source))));
}

function describeCandidate(c){
  const a=docName(c.source_doc),b=docName(c.target_doc);
  if(c.signal==="citation")return {
    headline:"「"+a+"」直接引用了「"+b+"」（"+c.bridge+"）",
    why:"两份资料存在显式规范/文献引用链，建议对照核验前置条件与版本变化。"
  };
  if(c.signal==="definition")return {
    headline:"两份资料对核心概念「"+c.bridge+"」有跨文档定义对齐",
    why:"「"+a+"」与「"+b+"」均界定了同一术语，适合确认定义口径与单位是否一致。"
  };
  return {
    headline:"发现跨文档共享稀缺术语「"+c.bridge+"」",
    why:"「"+a+"」与「"+b+"」在非泛化术语上精准重合，已自动排除同名异义干扰。"
  };
}

const PROTOCOL_LABELS={
  "openai-completions":"OpenAI Chat Completions",
  "google-generative-ai":"Gemini API",
  "anthropic-messages":"Anthropic Messages",
};

function renderSettingsShell(activeTab,paneNodes){
  const navItems=[
    ["mcp","MCP 接入"],
    ["models","模型提供商"],
    ["bindings","任务模型分配"],
    ["parser","文档提取服务"],
    ["caps","本机引擎状态"],
  ];
  const nav=el("div","settings-nav",...navItems.map(([k,lbl])=>{
    const b=btn(lbl,()=>openSettings(k));
    b.setAttribute("aria-current",activeTab===k?"true":"false");
    return b;
  }));
  sheet("⚙ 设置与插件服务",el("div","settings-shell",nav,el("div","settings-pane",...paneNodes.filter(Boolean))));
  $("sheet").classList.add("wide-dialog");
}

function openProviderEditor(cfg,existing=null,mode=null){
  const catalog=cfg.catalog||[];
  let editorMode=mode||(existing?"custom":"builtin");
  let draftModels=existing?[...(existing.models||[])]:[];
  let probedModels=[];
  let probeFilter="";
  let clearKey=false;
  let replaceKey=!existing?.has_api_key;
  let draftApiKey="";

  const firstCat=catalog[0]||{id:"google",name:"Google Gemini",protocol:"google-generative-ai",base_url:"https://generativelanguage.googleapis.com/v1beta",env_var:"GEMINI_API_KEY",model_placeholder:"gemini-4-hydrogen"};
  let cur={
    id:existing?.id||firstCat.id,
    name:existing?.name||firstCat.name,
    protocol:existing?.protocol||firstCat.protocol,
    base_url:existing?.base_url||firstCat.base_url,
    env_var:existing?existing.env_var:(firstCat.env_var||""),
    placeholder:catalog.find(c=>c.id===(existing?.id||firstCat.id))?.model_placeholder||"gemini-4-hydrogen",
  };

  function resetKey(){
    draftApiKey="";replaceKey=true;clearKey=false;probedModels=[];cur.env_var="";
  }
  function draw(){
    const seg=existing?null:el("div","seg",
      (() => {const b=btn("第三方模型提供商",()=>{resetKey();editorMode="builtin";const c=catalog.find(x=>x.id===cur.id)||firstCat;cur={id:c.id,name:c.name,protocol:c.protocol,base_url:c.base_url,env_var:c.env_var,placeholder:c.model_placeholder};draw()},"seg-btn");b.setAttribute("aria-pressed",editorMode==="builtin"?"true":"false");return b})(),
      (() => {const b=btn("自定义模型 API",()=>{resetKey();editorMode="custom";if(catalog.some(x=>x.id===cur.id)){cur={id:"",name:"",protocol:"openai-completions",base_url:"",env_var:"",placeholder:"gemini-4-hydrogen"}}draw()},"seg-btn");b.setAttribute("aria-pressed",editorMode==="custom"?"true":"false");return b})()
    );

    const formParts=[];
    let idInput,nameInput,protoSelect,urlInput,envInput;
    if(editorMode==="builtin"&&!existing){
      const pick=select("选择提供商",catalog.map(c=>[c.id,c.name+"（"+c.id+"）"]));
      pick.input.value=catalog.some(c=>c.id===cur.id)?cur.id:firstCat.id;
      pick.input.onchange=()=>{
        resetKey();
        const c=catalog.find(x=>x.id===pick.input.value)||firstCat;
        cur={id:c.id,name:c.name,protocol:c.protocol,base_url:c.base_url,env_var:c.env_var,placeholder:c.model_placeholder};
        probedModels=[];draw();
      };
      const baseF=field("API 地址",cur.base_url,"text","https://api.example.com/v1");
      baseF.input.oninput=()=>{cur.base_url=baseF.input.value};
      urlInput=baseF.input;
      formParts.push(
        hint("选取常见提供商自动填入官方协议与地址，模型列表完全由你动态探测或手动添加。"),
        pick.ui,
        grid(el("label","","API 协议",el("div","key-box",el("span","",PROTOCOL_LABELS[cur.protocol]||cur.protocol))),baseF.ui));
    }else{
      const idF=field("Provider ID",cur.id,"text","acme-gateway");
      if(existing)idF.input.disabled=true;
      idF.input.oninput=()=>{cur.id=idF.input.value};
      const nameF=field("显示名称",cur.name,"text","我的网关");
      nameF.input.oninput=()=>{cur.name=nameF.input.value};
      const protoF=select("API 协议",Object.entries(PROTOCOL_LABELS));
      protoF.input.value=cur.protocol;
      protoF.input.onchange=()=>{resetKey();cur.protocol=protoF.input.value;draw()};
      const baseF=field("API 地址",cur.base_url,"text","https://gateway.example/v1");
      baseF.input.oninput=()=>{cur.base_url=baseF.input.value};
      const envF=field("环境变量后备（可选）",cur.env_var,"text","GEMINI_API_KEY");
      envF.input.oninput=()=>{cur.env_var=envF.input.value};
      idInput=idF.input;nameInput=nameF.input;protoSelect=protoF.input;urlInput=baseF.input;envInput=envF.input;
      formParts.push(
        hint("连接中转站、自部署网关或兼容 OpenAI / Gemini / Anthropic 协议的任意接口。"),
        grid(idF.ui,nameF.ui),
        grid(protoF.ui,baseF.ui),
        envF.ui);
    }

    // Write-only API Key block (dsh style)
    let keyBlock;
    if(existing?.has_api_key&&!replaceKey&&!clearKey){
      keyBlock=stack(
        el("label","","API 密钥"),
        el("div","key-box",
          el("code","",existing.api_key_masked),
          row(btn("更换密钥",()=>{replaceKey=true;draw()},"ghost"),
              btn("清除密钥",()=>{clearKey=true;replaceKey=true;draw()},"ghost"))));
    }else{
      const ph=cur.env_var?"留空使用环境变量（"+cur.env_var+"）":"输入 API 密钥";
      const kf=field("API 密钥",draftApiKey,"password",ph);
      kf.input.oninput=()=>{draftApiKey=kf.input.value};
      keyBlock=stack(kf.ui,
        existing?.env_var?(existing.env_detected?el("span","env-ok","✓ 已检测到环境变量 "+existing.env_var):el("span","env-warn","未检测到环境变量 "+existing.env_var+"，请填写 API 密钥")):null);
    }
    urlInput.addEventListener("input",()=>{
      resetKey();
      if(envInput)envInput.value="";
      const input=keyBlock.querySelector("input");
      if(input){input.value="";input.placeholder="请为新地址输入密钥"}
      else{
        const fresh=field("新地址的 API 密钥","","password","请输入新密钥");
        fresh.input.oninput=()=>{draftApiKey=fresh.input.value};
        keyBlock.replaceChildren(fresh.ui);
      }
    });
    formParts.push(keyBlock);

    // Models list + Live Probe ("获取可用模型") + Manual Add with grey placeholder ("gemini-4-hydrogen")
    const modelInput=field("手动添加模型 ID","","text","如 "+cur.placeholder);
    const addModel=()=>{
      const v=modelInput.input.value.trim();
      if(!v)return;
      if(!draftModels.includes(v))draftModels.push(v);
      modelInput.input.value="";draw();
    };
    modelInput.input.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();addModel()}};

    const probeSection=[];
    if(probedModels.length){
      const filterIn=field("筛选探测到的模型（"+probedModels.length+" 个）",probeFilter,"search","输入关键词过滤…");
      filterIn.input.oninput=()=>{probeFilter=filterIn.input.value;draw()};
      const q=probeFilter.trim().toLowerCase();
      const shown=probedModels.filter(m=>!q||m.toLowerCase().includes(q)).slice(0,80);
      const listEl=el("div","probe-list",...shown.map(m=>{
        const cb=el("input");cb.type="checkbox";cb.checked=draftModels.includes(m);
        cb.onchange=()=>{if(cb.checked){if(!draftModels.includes(m))draftModels.push(m)}else{draftModels=draftModels.filter(x=>x!==m)}};
        return el("label","check",cb,el("code","",m));
      }));
      probeSection.push(box(filterIn.ui,listEl,row(btn("应用已选模型",()=>{probedModels=[];draw()},"primary"),btn("收起列表",()=>{probedModels=[];draw()}))));
    }

    const modelRows=draftModels.length
      ?draftModels.map(m=>el("div","model-row",el("code","",m),btn("移除",()=>{draftModels=draftModels.filter(x=>x!==m);draw()},"ghost")))
      :[hint("尚未添加模型。可点击「获取可用模型」从端点实时探测，或在下方输入任意模型 ID（如 "+cur.placeholder+"）。")];

    const modelsBox=box(
      el("div","row between",
        el("strong","","模型列表（"+draftModels.length+"）"),
        btn("获取可用模型",async()=>{
          inform("正在向端点探测可用模型…");
          const res=await api("fetch_models",{probe:{
            id:cur.id,protocol:cur.protocol,base_url:cur.base_url,api_key:draftApiKey,env_var:cur.env_var,
          }});
          inform();
          probedModels=res.models||[];
          if(!probedModels.length)toast("端点未返回模型列表，请直接手动添加模型 ID。");
          else toast("已探测到 "+probedModels.length+" 个可用模型，请勾选添加。");
          draw();
        })),
      ...probeSection,
      ...modelRows,
      row(modelInput.ui,btn("+ 添加模型",addModel)));

    const saveBtn=btn(existing?"保存提供商":"创建提供商",async()=>{
      const pid=(cur.id||"").trim().toLowerCase();
      if(!pid)throw Error("invalid_provider_id");
      const updated=await api("upsert_provider",{provider:{
        id:pid,name:(cur.name||pid).trim(),protocol:cur.protocol,base_url:(cur.base_url||"").trim(),
        env_var:(cur.env_var||"").trim(),api_key:draftApiKey.trim(),clear_api_key:clearKey,models:draftModels,
      }});
      db.services=updated;
      toast("已保存提供商："+(cur.name||pid));
      await openSettings("models");
    },"primary");

    renderSettingsShell("models",[
      row(btn("← 返回提供商列表",()=>openSettings("models"),"ghost"),title(existing?"编辑提供商 · "+existing.name:"添加模型提供商")),
      seg,
      box(...formParts),
      modelsBox,
      row(saveBtn,btn("取消",()=>openSettings("models"))),
    ]);
  }
  draw();
}

async function openSettings(active="mcp"){
  settingsTab=active;
  const cfg=await api("get_config");
  db.services=cfg;

  // Section 0: MCP Agent Integration (Route A primary workflow!)
  if(settingsTab==="mcp"){
    const agentF=field("Agent 标识名称","dsh-agent","text","如 dsh-agent / claude-code / antigravity");
    const ttlSel=select("令牌有效期",[["3600","1 小时"],["28800","8 小时"],["86400","24 小时（推荐）"]]);
    ttlSel.input.value="86400";
    const outBox=stack();
    const generate=async()=>{
      const res=await api("issue_mcp_setup",{agent:agentF.input.value.trim()||"mcp-agent",ttl:parseInt(ttlSel.input.value,10)});
      const pre=el("pre","",el("code","",res.mcp_json));
      outBox.replaceChildren(box(
        row(badge("已签发只读 + 提案授权"),hint("Grant ID: "+res.grant_id+" · 域："+res.domain)),
        hint("将下方 JSON 粘贴到 DeepSeek Harness (dsh) / Claude Desktop / Cursor / Antigravity 的 MCP 配置中（令牌仅显示一次）："),
        pre,
        row(
          btn("复制 MCP 配置 JSON",async()=>{
            try{await navigator.clipboard.writeText(res.mcp_json);toast("已复制 MCP 配置 JSON")}
            catch{toast("请手动全选上方代码块复制")}
          },"primary"),
          btn("复制启动命令",async()=>{
            try{await navigator.clipboard.writeText(res.command);toast("已复制命令")}
            catch{toast("请手动复制")}
          }))));
      toast("已为 "+res.agent+" 签发 MCP 接入令牌");
    };
    const delegation=await api("delegation_settings");
    const switches=delegation.map(item=>box(
      title(item.agent+" · "+item.profile.slice(0,12)),
      hint("到期时间 "+new Date(item.expires*1000).toLocaleString()),
      row(badge(item.enabled?"可转授单篇只读权限":"转授已关闭"),
        btn(item.enabled?"关闭并撤销子授权":"允许转授",async()=>{
          await api("set_delegation",{profile:item.profile,enabled:!item.enabled});
          await openSettings("mcp");
        }))));
    renderSettingsShell("mcp",[
      title("MCP Agent 接入（Paper Schema 四步渐进式工具）"),
      hint("将 WarpBeam 作为高智力 Agent（Gemini / Claude / DeepSeek Harness / Cursor）的本机可信证据库接入。Agent 可按需钻取文档与图表，并将经逐字核验的发现推送到「发现」页收件箱待你一键审批。"),
      box(
        el("strong","","已暴露的渐进式 MCP 工具"),
        el("div","header-chips",...[
          "1. list_documents（总览卡片）",
          "2. search / investigate_evidence（2 跳出处）",
          "3. get_resource（按需取表/图）",
          "4. propose_finding（提交收件箱提案）",
          "5. audit_report（改版与撤稿审计）",
        ].map(x=>el("span","header-chip",x)))),
      box(
        grid(agentF.ui,ttlSel.ui),
        row(btn("生成 MCP 接入配置",generate,"primary"))),
      box(title("管理 Agent 的授权范围"),
          hint("仅可转授当前域中的单篇文档。子授权不能再次转授，到期时间受父授权限制。更改后请刷新宿主工具列表。"),
          ...(switches.length?switches:[hint("当前没有已绑定目录的管理 Agent。")])),
      outBox,
    ]);
    return;
  }

  // Section 1: LLM Model Providers (dsh style)
  if(settingsTab==="models"){
    const provCards=(cfg.providers||[]).map(p=>el("div","provider-card",
      el("div","row between",
        row(el("strong","",p.name),el("code","",p.id),badge(PROTOCOL_LABELS[p.protocol]||p.protocol,"muted")),
        row(
          btn("编辑与探测模型",()=>openProviderEditor(cfg,p)),
          btn("删除",async()=>{
            db.services=await api("delete_provider",{id:p.id});
            toast("已删除提供商 "+p.name);
            await openSettings("models");
          },"ghost"))),
      row(
        p.has_api_key?badge("已保存密钥 "+p.api_key_masked):
          p.env_detected?badge("环境变量 "+p.env_var):badge("未配置密钥","attention"),
        hint(p.base_url)),
      p.models?.length
        ?el("div","header-chips",...p.models.map(m=>el("span","header-chip",m)))
        :hint("尚未添加模型，点击「编辑与探测模型」获取或添加。")));

    renderSettingsShell("models",[
      title("模型提供商"),
      hint("填入各提供商的 API 密钥后，可实时探测端点提供的模型列表或手动添加任意模型 ID（例如 gemini-4-hydrogen），不写死模型名称。"),
      ...provCards,
      btn("+ 添加模型提供商",()=>openProviderEditor(cfg,null,"builtin"),"provider-add"),
      hint("凭据仅写入本机所有者文件 "+cfg.config_path+"（只写脱敏展示），不写入 sources.sqlite，不暴露给外部 Agent / MCP。"),
    ]);
    return;
  }

  // Section 2: Task Model Bindings (cleanly decoupled from providers & extraction)
  if(settingsTab==="bindings"){
    const allChoices=[["","（未绑定）"]];
    for(const p of cfg.providers||[]){
      for(const m of p.models||[]){
        allChoices.push([p.id+"::"+m,p.name+" · "+m]);
      }
    }
    const bProp=cfg.bindings?.proposal||{};
    const bIng=cfg.bindings?.ingest||{};
    const propSel=select("提案与发现模型（建议选用高推理能力模型）",allChoices);
    propSel.input.value=bProp.provider&&bProp.model?(bProp.provider+"::"+bProp.model):"";

    const ingCheck=el("input");ingCheck.type="checkbox";ingCheck.checked=Boolean(bIng.enabled);
    const ingSel=select("概念抽取模型（可选轻量模型）",allChoices);
    ingSel.input.value=bIng.provider&&bIng.model?(bIng.provider+"::"+bIng.model):"";

    const parsePair=val=>{const [provider="",model=""]=val?val.split("::"):[];return {provider,model}};
    const saveBind=async()=>{
      const updated=await api("save_bindings",{bindings:{
        proposal:parsePair(propSel.input.value),
        ingest:{enabled:ingCheck.checked,...parsePair(ingSel.input.value)},
      }});
      db.services=updated;
      toast("任务模型分配已保存");
      return updated;
    };

    renderSettingsShell("bindings",[
      title("任务模型分配"),
      hint("从已配置的模型提供商中为不同任务自由指定模型。所有提案均由 WarpBeam 逐字锚定至本机原段，不会绕过核验写入已审图。"),
      allChoices.length===1?box(hint("当前还没有可用模型，请先添加一个模型提供商。"),btn("前往添加模型提供商",()=>openSettings("models"),"primary")):null,
      box(
        el("strong","","跨文档发现与提案生成"),
        hint("对跨文档候选原段进行结构化研判，生成核心洞察、方法条件对比与核验风险提醒。"),
        propSel.ui,
        row(
          btn("保存分配",saveBind,"primary"),
          btn("测试提案模型",async()=>{await saveBind();const r=await api("test_service",{target:"proposal"});toast(r.detail||"连通正常")}))),
      box(
        el("strong","","（可选）轻量概念抽取建库（默认关闭）"),
        hint("WarpBeam 零模型确定性建库已在对比评测中领先 LLM 抽图且零成本；仅当资料为无显式引用的纯散文笔记时按需开启，抽取结果仅入候选线索表。"),
        el("label","check",ingCheck,el("span","","启用可选概念抽取")),
        ingSel.ui,
        row(
          btn("保存并测试抽取模型",async()=>{await saveBind();const r=await api("test_service",{target:"ingest"});toast(r.detail||"连通正常")}),
          btn("立即对当前库抽取概念",async()=>{
            await saveBind();
            inform("正在提取未显式引用的领域概念…");
            const r=await api("ai_extract_concepts",{});
            inform();
            toast("已补充 "+r.added+" 条候选概念线索（"+(r.model||"")+"）");
          }))),
    ]);
    return;
  }

  // Section 3: Pure Document Extraction Services (100% separated from LLM services!)
  if(settingsTab==="parser"){
    const p=cfg.parser||{};
    let provVal=p.provider||"builtin";
    let baseVal=p.base_url||"";
    let modeVal=p.mode||"";
    let langVal=p.language||"en";

    let keyDraft="";
    let clearKey=false;

    const PARSER_INFO={
      builtin:{desc:"PDF 文字层使用 pypdf，无需密钥。扫描件可在阅读器启动本地 OCR。"},
      mineru:{desc:"适用于扫描、公式和复杂表格。登录 mineru.net，在 API 管理页申请 Token，粘贴至密钥栏，选主语言及模式，保存后验证样例。",base:"https://mineru.net",mode:"vlm"},
      mistral_ocr:{desc:"Mistral OCR：极速同步按页解析，直接输出 Markdown、公式与表格。",base:"https://api.mistral.ai/v1/ocr",mode:"mistral-ocr-latest"},
      docling:{desc:"请先启动 Docling Serve 并核对地址。远程地址会收到文件，多页输出需包含页码标记。",base:"http://127.0.0.1:5001",mode:"accurate"},
    };

    function drawParser(){
      const provSel=select("文档提取引擎",[
        ["builtin","内置文字层（离线默认）"],
        ["mineru","MinerU 云端 API v4（科研论文首选）"],
        ["mistral_ocr","Mistral OCR（极速按页）"],
        ["docling","Docling Serve（MIT 本地服务）"],
      ]);
      provSel.input.value=provVal;
      provSel.input.onchange=()=>{
        provVal=provSel.input.value;
        keyDraft="";clearKey=false;
        const info=PARSER_INFO[provVal]||{};
        baseVal=info.base||"";
        modeVal=info.mode||"";
        drawParser();
      };

      const specific=[];
      const sameService=provVal===p.provider;
      let keyField;
      function bindAddress(field){
        field.input.oninput=()=>{
          baseVal=field.input.value;
          keyDraft="";
          if(keyField){keyField.input.value="";keyField.input.placeholder="地址已更改，请重新输入密钥"}
        };
      }
      if(provVal==="mineru"){
        const bF=field("MinerU 服务地址",baseVal,"text","https://mineru.net");
        bindAddress(bF);
        const mSel=select("解析模式",[["vlm","VLM 视觉模型（推荐，公式更准）"],["pipeline","Pipeline 传统管线"]]);
        mSel.input.value=(modeVal==="pipeline"?"pipeline":"vlm");
        mSel.input.onchange=()=>{modeVal=mSel.input.value};
        const lSel=select("主文档语言",[["en","英文（en）"],["ch","中文（ch）"]]);
        lSel.input.value=(langVal==="ch"?"ch":"en");
        lSel.input.onchange=()=>{langVal=lSel.input.value};
        const kF=field("MinerU API 密钥"+(sameService&&p.has_api_key&&!clearKey?"（"+p.api_key_masked+"，仅同地址留空保留）":""),keyDraft,"password","输入 mineru.net API 密钥");
        keyField=kF;
        kF.input.oninput=()=>{keyDraft=kF.input.value};
        specific.push(grid(bF.ui,mSel.ui),grid(lSel.ui,kF.ui));
      }else if(provVal==="mistral_ocr"){
        const bF=field("Mistral OCR 接口地址",baseVal,"text","https://api.mistral.ai/v1/ocr");
        bindAddress(bF);
        const mF=field("OCR 模型标识",modeVal,"text","mistral-ocr-latest");
        mF.input.oninput=()=>{modeVal=mF.input.value};
        const kF=field("Mistral API 密钥"+(sameService&&p.has_api_key&&!clearKey?"（"+p.api_key_masked+"，仅同地址留空保留）":""),keyDraft,"password","输入 Mistral API 密钥");
        keyField=kF;
        kF.input.oninput=()=>{keyDraft=kF.input.value};
        specific.push(grid(bF.ui,mF.ui),kF.ui);
      }else if(provVal==="docling"){
        const bF=field("Docling Serve 本地地址",baseVal,"text","http://127.0.0.1:5001");
        bindAddress(bF);
        const mSel=select("表格识别模式",[["accurate","高精度（accurate）"],["fast","快速（fast）"]]);
        mSel.input.value=(modeVal==="fast"?"fast":"accurate");
        mSel.input.onchange=()=>{modeVal=mSel.input.value};
        const kF=field("访问密钥（本地未鉴权可留空）",keyDraft,"password","可选 DOCLING_SERVE_API_KEY");
        keyField=kF;
        kF.input.oninput=()=>{keyDraft=kF.input.value};
        specific.push(grid(bF.ui,mSel.ui),kF.ui);
      }

      const clrCb=el("input");clrCb.type="checkbox";clrCb.checked=clearKey;
      clrCb.onchange=()=>{clearKey=clrCb.checked};

      const saveP=async()=>{
        const updated=await api("save_parser",{parser:{
          provider:provVal,base_url:baseVal.trim(),mode:modeVal.trim(),language:langVal,
          api_key:keyDraft.trim(),clear_api_key:clearKey,auto_on_import:false,
        }});
        db.services=updated;parserProbe=null;
        toast("文档提取服务配置已保存（"+updated.parser.provider+"）");
        await openSettings("parser");
      };

      renderSettingsShell("parser",[
        title("文档提取服务"),
        hint("独立于大模型配置，专用于将复杂 PDF 转为结构化全文、LaTeX 公式与完整表格，同时完整保留原件 PDF 字节。"),
        box(
          provSel.ui,
          hint(PARSER_INFO[provVal]?.desc||""),
          provVal!=="builtin"?hint("更换服务或地址后请重新输入密钥。导入不会自动发送 PDF，按文件确认后才会发送。"):null,
          ...specific,
          provVal==="mineru"?mineruLink():null,
          provVal!=="builtin"&&sameService?btn("解析预算与缓存",()=>parserQuota(provVal)):null,
          provVal!=="builtin"&&sameService&&p.has_api_key?el("label","check",clrCb,el("span","","清除已保存的提取服务密钥")):null,
          row(
            btn("保存提取配置",saveP,"primary"),
            provVal!=="builtin"?btn("保存并验证样例",async()=>{await saveP();verifySample(db.services.parser)}):null)),

      ]);
    }
    drawParser();
    return;
  }

  // Section 4: Local Engine Capabilities
  const caps=db.capabilities||{};
  const opt=caps.optional_adapters||{};
  const bProp=cfg.bindings?.proposal||{};
  const capCard=(name,ok,desc)=>el("div","cap-card",
    row(el("strong","",name),badge(ok?"已就绪":"未启用",ok?"":"muted")),hint(desc));
  renderSettingsShell("caps",[
    title("本机引擎状态"),
    el("div","cap-grid",
      capCard("文档提取服务",cfg.parser?.provider&&cfg.parser.provider!=="builtin","当前："+(cfg.parser?.provider||"builtin")),
      capCard("提案与发现模型",Boolean(bProp.provider&&bProp.model),bProp.model?(bProp.provider+" / "+bProp.model):"未绑定"),
      capCard("已配置模型提供商",(cfg.providers||[]).length>0,"共 "+(cfg.providers||[]).length+" 个提供商"),
      capCard("PDF 基础提取 (pypdf)",Boolean(opt.pypdf),"BSD 许可，提取文字、坐标与内嵌图片"),
      capCard("PDF 逐页红框 (pypdfium2)",Boolean(opt.pypdfium2),"Apache-2.0 可选引擎，开启 PDF 原件逐页画框"),
      capCard("本机语义检索 (BGE)",Boolean(db.semantic),"通过 --bge-dir 启用本机离线混合检索")),
    hint("提示：高推理能力模型也可通过 MCP 协议直接调用本知识库，形成「对话探索 → 收件箱一键核验」闭环。"),
  ]);
}

async function runAiDiscovery(){
  const bProp=db.services?.bindings?.proposal;
  if(!bProp?.provider||!bProp?.model){
    await openSettings((db.services?.providers||[]).length?"bindings":"models");
    toast("请先添加模型提供商并绑定提案模型");
    return;
  }
  inform("正在由 "+bProp.model+" 研读跨文档候选原段并生成提案，请稍候…");
  const res=await api("ai_discover",{limit:6});
  aiCards=res.cards||[];
  aiModelUsed=res.model||bProp.model||"AI";
  inform();
  if(aiCards.length)toast(aiModelUsed+" 已生成 "+aiCards.length+" 条带原文锚点的深度提案");
  else toast(res.message||"当前暂无新的跨文档候选线索");
  await discover();
}

function buildInboxCard(c,aiMeta=null){
  const desc=aiMeta?{headline:aiMeta.headline,why:aiMeta.why}:describeCandidate(c);
  const k=candKey(c);
  return el("div","inbox-card"+(aiMeta?" ai-card":""),
    row(
      aiMeta?badge("✨ "+(aiModelUsed||"AI")+" 提案 · "+aiMeta.relation):badge(t(c.signal),"attention"),
      hint(c.bridge+" · "+docName(c.source_doc)+" ↔ "+docName(c.target_doc))),
    el("div","inbox-headline",desc.headline),
    el("div","inbox-why",desc.why),
    aiMeta?.risk_note?el("div","risk-note","⚠ 核验提醒："+aiMeta.risk_note):null,
    grid(
      box(
        row(badge(docName(c.source_doc)),btn("原文高亮 ↗",()=>openInReader({docId:c.source_doc,ref:c.source_ref,quoteText:c.source_quote}),"ghost")),
        quote(c.source_quote),
        btn("查看原文",()=>source(c.source_ref),"ghost full-only")),
      box(
        row(badge(docName(c.target_doc)),btn("原文高亮 ↗",()=>openInReader({docId:c.target_doc,ref:c.target_ref,quoteText:c.target_quote}),"ghost")),
        quote(c.target_quote),
        btn("查看原文",()=>source(c.target_ref),"ghost full-only"))),
    row(
      btn("一键采纳 ✓",async()=>{
        await api("quick_accept",{candidate:c,author,relation:aiMeta?.relation});
        aiCards=aiCards.filter(x=>candKey(x.candidate)!==k);
        await refresh("graph");
        toast("已采纳并锚定到已审知识图，改版时将自动追踪！");
      },"primary"),
      btn("忽略 ✕",async()=>{
        await api("dismiss_candidate",{key:k});
        aiCards=aiCards.filter(x=>candKey(x.candidate)!==k);
        await refresh("graph");
        toast("已忽略该线索");
      }),
      btn("预填到待核关系",async()=>{
        const resolved=await api("resolve",{ref:c.prefill.ref});
        annotate({ref:c.prefill.ref,snippet:resolved.text||c.source_quote},c.prefill);
      },"ghost full-only")));
}

function buildAgentProposalCard(p){
  return el("div","inbox-card ai-card",
    row(
      badge("MCP Agent 提案 · "+p.agent),
      badge(p.target_ref?p.relation:"单段标注","muted"),
      !p.current?badge("原引文已变更，需重审","danger"):null),
    el("div","inbox-headline",p.headline),
    el("div","inbox-why",p.why),
    p.condition?hint("提案条件（待核对） · "+p.condition):null,
    p.risk_note?el("div","risk-note","⚠ 核验提醒："+p.risk_note):null,
    grid(
      box(
        row(badge(docName(p.source_doc)),btn("原文高亮 ↗",()=>openInReader({docId:p.source_doc,ref:p.source_ref,quoteText:p.source_quote}),"ghost")),
        quote(p.source_quote)),
      p.target_ref?box(
        row(badge(docName(p.target_doc)),btn("原文高亮 ↗",()=>openInReader({docId:p.target_doc,ref:p.target_ref,quoteText:p.target_quote}),"ghost")),
        quote(p.target_quote)):null),
    row(
      p.current?btn("一键采纳 ✓",async()=>{
        await api("accept_proposal",{id:p.id,author});
        await refresh("graph");
        toast("已采纳 MCP Agent 提案并锚定至已审图！");
      },"primary"):null,
      btn("忽略 ✕",async()=>{
        await api("dismiss_proposal",{id:p.id});
        await refresh("graph");
        toast("已忽略该 Agent 提案");
      })));
}

async function discover(){
  const edges=db.links.filter(x=>x.status==="anchored"&&x.decision!=="rejected");
  const auto=db.docs.length>=2?await api("candidates",{limit:8}):{candidates:[],excluded_homonyms:[]};
  const dismissedSet=new Set(db.dismissed||[]);
  const visibleCands=auto.candidates.filter(c=>!dismissedSet.has(candKey(c)));
  const dismissedCount=auto.candidates.length-visibleCands.length;
  const agentProps=db.proposals||[];

  setHeading("发现联系",
    btn("🔌 MCP 接入",()=>openSettings("mcp")),
    db.docs.length>=2?btn("✨ AI 深度提案",runAiDiscovery):null,
    db.demo?btn("模拟 RFC 6750 更新",async()=>preview(await api("revise_demo")),"primary"):null,
    btn("返回资料库",()=>show("library")));

  const inboxNodes=[];
  if(agentProps.length){
    inboxNodes.push(box(
      row(badge("MCP Agent 收件箱 · "+agentProps.length+" 条待审"),hint("由外部高智力 Agent 通过 propose_finding 推送，已通过逐字引文校验；点击「一键采纳」才进入已审图。")),
      ...agentProps.map(buildAgentProposalCard)));
  }
  if(aiCards.length){
    inboxNodes.push(box(
      row(badge("✨ "+(aiModelUsed||"AI")+" 主动提案 · "+aiCards.length+" 条"),hint("每条提案均已逐字锚定至本机原段，点击「原文高亮」直达论文对应段落核验，一键采纳入图。")),
      ...aiCards.map(item=>buildInboxCard(item.candidate,item))));
  }
  if(visibleCands.length){
    const foldBody=el("div","fold-body",...visibleCands.map(c=>buildInboxCard(c,null)));
    const fold=el("details","fold",
      el("summary","",el("span","","系统自动发现的待核线索（点击「原文高亮」直达对应文段 · 「一键采纳」入图）"),
        badge(visibleCands.length+" 条待核","attention")),
      foldBody);
    fold.open=true;
    inboxNodes.push(fold);
  }
  if(dismissedCount>0){
    inboxNodes.push(row(hint("已忽略 "+dismissedCount+" 条线索。"),
      btn("恢复已忽略线索",async()=>{await api("restore_dismissed");await refresh("graph")},"ghost")));
  }
  if(auto.excluded_homonyms?.length){
    inboxNodes.push(box(row(badge("已拦截同名异义陷阱","attention"),
      hint(auto.excluded_homonyms.map(h=>h.bridge+"："+docName(h.source_doc)+" ≠ "+docName(h.target_doc)).join("；")))));
  }

  if(!edges.length){
    const intro=el("div","hero",
      hint("模型主动提案 · WarpBeam 逐字锚定 · 人工一键确认"),
      title(visibleCands.length?"已为你找到 "+visibleCands.length+" 条跨文档线索":"再导入 1 份相关资料即可自动发现跨文档联系"),
      hint(visibleCands.length?"点击「原文高亮 ↗」直接定位到对应文段，核验无误后点击「一键采纳 ✓」沉淀至知识库。":"点击「✨ AI 深度提案」或在「⚙ 服务配置」添加模型提供商即可生成结构化提案。"),
      row(btn("打开资料库",()=>show("library"),"primary"),
        db.docs.length>=2?btn("✨ AI 深度提案",runAiDiscovery):null,
        btn("⚙ 模型与提取设置",()=>openSettings("models"))));
    render(intro,...inboxNodes);return;
  }

  const edge=edges.find(e=>e.id===focusEdge)||edges.find(e=>e.kind==="estimates")||edges[0];
  focusEdge=edge.id;
  const chooser=select("已审关系起点 · 文档与概念",edges.map(e=>[e.id,file(e.source)+"　"+concept(e.left)+" → "+concept(e.right)]));
  chooser.ui.classList.add("full-only");
  chooser.input.value=edge.id;chooser.input.onchange=()=>run(()=>{focusEdge=chooser.input.value;return discover()});
  const result=await api("paths",{start:edge.left,ref:edge.source});
  const lead=el("div","hero",hint(db.demo?"真实公开 IETF RFC 节选（RFC 6749 / 6750 / 9700 / 9110）· 关系经显式标注与审核":"两跳证据 · 同一授权域"),
    title(concept(edge.left)+" 能连到哪些观察？"),
    el("div","kpi-row",
      el("span","kpi",result.paths.length+" 条已审路径"),
      el("span","kpi",result.leads.length+" 条待核线索"),
      el("span","kpi",result.neighbors.length+" 条直接关系"),
      el("span","kpi",visibleCands.length+" 条自动候选")),
    hint(result.truncated||result.exhausted?"结果已截断，请缩小范围。":"点击任意步骤的「在阅读器高亮」即可回到原文上下文核验。"));
  const cards=[];
  const byFile=(a,b)=>file(a.steps[1].source).localeCompare(file(b.steps[1].source));
  for(const path of [...result.paths.sort(byFile),...result.leads.sort(byFile)]){
    const [first,second]=path.steps;
    const chain=el("div","path");
    path.nodes.forEach((n,i)=>{if(i)chain.append(el("span","arrow","→"));chain.append(el("div",i===1?"node bridge":"node",concept(n)))});
    const verified=!path.gaps.length;
    const save=btn("保存路径笔记",async()=>{
      await api("save",{keys:path.steps.map(s=>s.id),versions:path.steps.map(s=>s.reviews.length)});
      await refresh("review");const msg="已登记依赖。来源或审核变化后会提示复核。";inform(msg);toast(msg);
    },"primary");
    const reason=path.basis==="shared_term"?"仅共享术语":first.right_key?.text||"缺少定义";
    cards.push(box(row(badge(verified?"已审":"待核",verified?"":"attention"),hint(reason)),
      chain,grid(step(first),step(second)),verified?row(save):hint("待核实　"+path.gaps.join(" · "))));
  }
  for(const c of result.contrasts){
    const duel=box(row(badge("条件对峙","attention"),title(c.comparison==="different"?"观察条件不同":"需要核实观察条件")),
      el("div","duel-pills",...c.conditions.map(cond=>el("span","duel-pill",cond))),
      hint("未观察到关联不能直接证明另一份观察错误，请结合适用条件判断。"));
    duel.classList.add("duel");
    cards.unshift(duel);
  }
  if(!cards.length)cards.push(box(title("尚无可连接的第二跳"),hint("可从下方收件箱一键采纳新关系，或核对下一份材料的起点。"),...result.neighbors.map(step)));
  render(chooser.ui,lead,...cards,...inboxNodes);
}

function reviews(){
  setHeading("复核与笔记",btn("重新核验",()=>refresh("review")));
  const total=db.pins.length+db.notes.length+db.links.length;
  const pending=db.pins.filter(p=>p.stale).length+db.notes.filter(n=>!n.current).length+db.links.filter(x=>x.status!=="anchored"||x.decision==="pending").length;
  const done=Math.max(0,total-pending);
  const ratio=total?done/total:1;
  const meter=el("div","meter"+(total&&!pending?" clear":""),
    el("div","row between",
      row(badge(total?(pending?"待复核 "+pending+" 项":"当前快照全部依据已核验"):"尚无待审项",pending?"attention":""),
        hint(total?("已核验 "+done+" / "+total+" 项"):"从资料库或发现页登记路径笔记与结论依赖")),
      el("strong","nums",Math.round(ratio*100)+"%")),
    el("div","meter-track",Object.assign(el("div","meter-fill"),{style:"transform:scaleX("+ratio+")"})));
  const cards=[];
  for(const pin of db.pins){
    const c=box(badge(pin.stale?"引文需要复核":"跟踪结论",pin.stale?"attention":""),title(pin.title),hint(docName(pin.doc)),btn("选版与复核",()=>edition(pin),pin.stale?"primary":""));
    c.classList.add("review-card");if(!pin.stale)c.classList.add("review-done");cards.push(c);
  }
  for(const note of db.notes){
    const deps=note.links.map(key=>db.links.find(x=>x.id===key));
    const c=box(badge(note.current?"依据有效":"需要复核",note.current?"":"attention"),title(note.title||note.name),
      ...deps.map(e=>e?btn(file(e.source)+" · "+t(e.status==="anchored"?e.decision:e.status),()=>source(e.source)):hint("此关系在当前展示范围外")));
    c.classList.add("review-card");if(note.current)c.classList.add("review-done");cards.push(c);
  }
  for(const edge of db.links){
    const ok=edge.status==="anchored";
    const label=ok?t(edge.decision):t(edge.status);
    const c=box(row(badge(label,label==="已审"?"":"attention"),hint(file(edge.source))));
    c.classList.add("review-card");if(ok&&edge.decision!=="pending")c.classList.add("review-done");
    if(ok){
      c.append(title(concept(edge.left)+" → "+concept(edge.right)),quote(edge.evidence[0].text),
        hint([t(edge.relation||edge.kind),t(edge.stance),edge.condition,edge.left_key?.text,edge.right_key?.text].filter(Boolean).join(" · ")));
      const audit=()=>{
        const who=field("复核署名",author);
        const decide=async decision=>{
          author=who.input.value;
          await api("review",{id:edge.id,author,decision,version:edge.reviews.length});
          close();await refresh("review");toast(decision==="accepted"?"已确认标注，已进入已审图":"已驳回候选关系");
        };
        sheet("核对关系",title(concept(edge.left)+" → "+concept(edge.right)),step(edge),
          hint([edge.left_key?.text,edge.right_key?.text].filter(Boolean).join("　")),who.ui,
          row(btn("确认标注",()=>decide("accepted"),"primary"),btn("驳回",()=>decide("rejected"))));
      };
      c.append(row(btn("核对关系",audit,label==="待核"?"primary":""),edge.decision!=="rejected"?btn("探索",()=>{focusEdge=edge.id;return show("graph")}):null));
    }else c.append(hint("旧引文已停止使用，请打开当前版重新核对。"));
    cards.push(c);
  }
  if(db.truncated)cards.unshift(hint("仅展示最近 500 条关系。"));
  render(meter,cards.length?grid(...cards):box(title("暂无记录"),hint("从发现页一键采纳线索，或在资料库跟踪结论依赖。")));
}
applyMode(false);
run(()=>refresh(null));

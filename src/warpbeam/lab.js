"use strict";
const $ = id => document.getElementById(id);
const token = location.hash.slice(1);
history.replaceState(null, "", "/");
const headers = {"Content-Type":"application/json", Authorization:"Bearer " + token};
const text = {
  mapping:"核对定义映射",challenge:"原文疑点",same_source:"同一来源或副本",same_study:"同研究家族",distinct_studies:"不同研究家族（按标注）",
  bridge:"共同对象与量", overlap:"引文重叠", assess:"复核原文与概念", rejected:"不可比", insufficient:"缺少原文依据", subject:"对象", quantity:"测量量",
  operation:"定义或计算方法", unit:"单位", condition:"条件", cue:"主张措辞", premise:"方法前提", observation:"独立观察",
  question:"研究问题", prediction:"预测", falsifier:"反证条件", alternative:"替代解释", protocol:"检验计划",
  author:"提出者", reviewer:"记录人", decision:"审阅决定", note:"依据与说明", result:"本次检验", candidate:"独立测量",
  accepted:"已通过", revise:"需修改", pending:"待审阅", matched:"前提齐备", contested:"存在反向观察",
  needs_review:"需复核", rule_changed:"规则已更新", blocked:"例外阻断", exhausted:"超出预算", missing:"缺少前提",
  support:"支持", refute:"反驳", inconclusive:"未决", register:"登记预测", review:"审阅假设", test:"记录检验"
};
const fields = ["prediction","falsifier","alternative","protocol","author"];
let state, selected = 0, node = "p", eventID = 0, editing, connected = false;
const main = document.querySelector("main"), dialog = document.querySelector("dialog");
function put(parent, tag, value) {
  const el = document.createElement(tag);
  el.textContent = value;
  parent.append(el);
  return el;
}
const quote = item => item?.evidence?.map(q=>q.text).join(" · ");
const current = () => selected ? state.versions.find(v=>v.version===selected) : state.versions.at(-1);
const display = () => current()?.plan || state.draft;
const pair = () => current() ? current().pair : state.fresh.pair;
const label = e => text[e.action] + (e.data.result ? " · "+text[e.data.result] : e.data.decision ? " · "+text[e.data.decision] : "");
function cite(paper){
  const [a,b]=paper.pages;
  return [paper.title,paper.doi,a?"定义第 "+a+" 页 · 主张第 "+b+" 页":""].filter(Boolean).join(" · ");
}
function detail() {
  const box=$("detail"), v=current(), plan=display(), rule=plan.rule||state.fresh.rule;
  box.replaceChildren();
  for (const key of ["a","b","p","t"]) $(key).setAttribute("aria-pressed",key===node);
  function line(name,value) {put(box,"small",name);put(box,"p",value)}
  function source(item) {
    if(!item) {put(box,"p","当前无法核验这条证据，请检查来源版本和审阅状态。");return}
    if(item.paper)line("文献原件",cite(item.paper));
    if(item.definition_source){
      line("定义原文",item.definition.text);
      put(box,"code",item.definition_source);
    }
    line(item.definition_source?"主张原文":"原文",quote(item));
    if(item.definition_source)line("适用条件",item.condition);
    else line("索引定义与条件",item.definition.text+" · "+item.condition);
    if(item.semantic)line("语义复核",item.semantic.reviewer);
    line("研究家族与审阅",item.study+" · "+item.reviewer+" · v"+item.review);
    put(box,"code",item.source);
    if(item.receipt) line("发布回执",item.receipt);
  }
  const ev=v?.events.find(e=>e.seq===eventID);
  if(ev && ev.action!=="register"){
    put(box,"h2",label(ev)+" · v"+v.version);
    line(ev.data.reviewer,ev.data.note);
    if(ev.action==="test")source(ev.live);
  } else if(node==="p"){
    put(box,"h2",v?"登记内容 · v"+v.version:"待登记的预测");
    for(const k of fields)line(text[k],plan[k]||"尚未填写");
    line("研究者规则 · "+rule.author+" · v"+rule.revision,rule.explanation);
    if(rule.mapping)definitions(box,rule);
    if(v)put(box,"code","依赖标识 "+plan.pin);
  } else if(node==="t"){
    put(box,"h2","检验回放");
    const target=rule.meaning?.measurement;
    if(target)line("预定测量",[target.subject,target.quantity,target.operation,target.unit_phrase,
      target.alignment.condition,target.cue].join(" · "));
    else line("预定测量","本规则未指定测量目标，无法接收检验。");
    if(!v?.tests.length)line("独立检验","登记后，选择通过导入和审阅的新测量并记录判断。");
    for(const e of v?.tests||[]){line(label(e),e.data.note);source(e.live)}
  } else {
    const role=node==="a"?"premise":"observation";
    put(box,"h2",node==="a"?"方法前提":"独立观察");
    source(pair()?.[role] || (!v && state.fresh.available[role]));
    if(v)put(box,"code","登记时引用 "+plan[role].source);
  }
  if(!v || state.fresh.digest===plan.digest){
    for(const item of state.fresh.opposites){put(box,"h2","互斥观察 · 待核实");source(item)}
    for(const item of [...state.fresh.counters,...state.fresh.exceptions]){
      put(box,"h2",item.stance==="not_observed"?"未观察到预期现象":"规则例外");source(item);
    }
  }
}
function highlighted(area,card){
  const draw=(q,anchors)=>{

    const p=put(area,"p",""), chars=Array.from(q.text);
    let start=0;
    for(const [a,b] of Object.values(anchors).sort((x,y)=>x[0]-y[0])){
      if(a<q.start||b>q.end)continue;
      p.append(chars.slice(start,a-q.start).join(""));
      put(p,"mark",chars.slice(a-q.start,b-q.start).join(""));
      start=b-q.start;
    }
    p.append(chars.slice(start).join(""));
  };
  if(card.item.definition_source){
    put(area,"small","定义原文");
    draw(card.item.definition,card.definition_anchors);
    put(area,"small","主张原文 · 请确认两处指向相同的对象与测量量");
  }
  for(const q of card.item.evidence)draw(q,card.anchors);
}
function tensions(v){
  const box=$("tensions"),f=state.fresh;
  box.replaceChildren();
  if(v?.outcome==="mixed"){
    put(box,"h2","本版独立检验出现分歧");
    put(box,"p","支持与反驳均有当前证据。请逐次核对试验条件和精度，保留未决结果。");
  }
  for(const c of f.cards.filter(c=>c.concern.state==="open")){
    put(box,"h2","当前规则 · "+c.item.study+" 的原文待核实");
    put(box,"p",c.concern.note+"　·　"+c.concern.reviewer);
    put(box,"small","这条主张已暂停使用。请在语义复核中核查来源。");
  }
  if(f.opposites.length||f.counters.length){
    put(box,"h2","当前规则出现分歧 · 暂停登记");
    for(const e of [...f.counters,...f.opposites]){
      const kind=e.stance==="not_observed"?"未观察到预期现象":"报告了规则声明的互斥结果";
      put(box,"p",e.study+" · "+kind+"　"+quote(e));
      for(const x of f.contrasts.filter(x=>x.challenge===e.link)){
        const a=f.cards.find(c=>c.item.link===x.claim).item;
        put(box,"p",a.study+" · "+text[x.relation]+"　"+quote(a));
      }
    }
    put(box,"small","请先核对版本、条件、对照组和检测能力。未观察到现象不能直接推翻原观察。");
  }
  box.hidden=!box.childElementCount;
}
function definitions(box,rule){
  const diff=put(box,"div","");
  diff.className="comparison";
  for(const [label,definition,op] of [["方法",rule.alignment.definition,rule.meaning.operation],
                                      ["观察",rule.mapping.definition,rule.mapping.operation]]){
    put(diff,"b",label+" · "+op);
    put(diff,"p",definition);
  }
  put(diff,"small","映射理由 · "+rule.mapping.reason);
}
function compare(){
  const f=state.fresh, cards=f.cards, count=k=>cards.filter(c=>c.decision===k).length;
  const box=$("cards"), panel=$("meaning");
  if(!panel.dataset.ready){panel.open=f.status==="needs_review";panel.dataset.ready="1"}
  $("checks").textContent=f.requires_meaning?"旧规则缺少语义要求，请发布新修订":
    "当前规则 · 语义复核　"+count("pending")+" 待审　"+count("accepted")+" 已通过　"+
    count("rejected")+" 不可比　"+count("insufficient")+" 缺证";
  box.replaceChildren();
  if(f.requires_meaning)return;
  if(f.truncated.length)put(box,"p","候选超出预算，本次仅展示部分材料，无法登记。");
  put(box,"p","请核对高亮词在原文中的含义和适用范围。每条主张仅需复核一次，修改决定会使旧组合失效。");
  const m=f.rule.meaning, a=f.rule.alignment;
  put(box,"p",[m.subject,m.quantity,m.operation,a.unit,a.condition].join(" · "));
  if(f.mapping_review){
    const r=f.mapping_review, group=put(box,"article","");
    put(group,"b","定义映射 · "+text[r.decision]+"　同一规则下复用");
    definitions(group,f.rule);
    if(r.note)put(group,"p",r.reviewer+" · "+r.note);
    put(group,"button",r.version?"修改映射决定":"核对定义映射").onclick=()=>openForm("mapping",r);
    $("checks").textContent+="　定义映射 · "+text[r.decision];
  }
  for(const card of cards){
    const article=put(box,"article","");
    put(article,"b",text[card.role]+" · "+card.item.study+"　"+text[card.decision]);
    if(card.item.paper)put(article,"p",cite(card.item.paper));
    highlighted(article,card);
    put(article,"small","预期措辞 · "+m[card.role]+"　原标注审核 · "+card.item.reviewer+
        (card.reviewer?"　复核 · "+card.reviewer:""));
    const issue=card.concern, held=issue.state==="open";
    if(issue.original)put(article,"p","原疑点 · "+issue.original.reviewer+"　"+issue.original.note);
    if(issue.version)put(article,"p",(held?"暂停使用":"疑点已复核")+" · "+issue.reviewer+"　"+issue.note);
    if(card.note)put(article,"p","上次判断 · "+card.note);
    if(card.gaps.length)put(article,"p","缺失、重复或重叠的依据 · "+card.gaps.map(k=>text[k]).join("、"));
    else if(!held)put(article,"button",card.decision==="pending"?"核对概念":"修改决定").onclick=()=>openForm("assess",card);
    const flag=put(article,"button",held?"复核疑点":"质疑原文");
    flag.className="caution";flag.onclick=()=>openForm("challenge",card);
  }
}
function render(){
  compare();
  tensions(current());
  const n=state.latest, v=current(), plan=display(), live=!selected || selected===n;
  const dep=v?.dependency||state.fresh.status, last=v?.tests.at(-1);
  $("book").textContent=state.project?"项目 · "+state.project_name:state.domain+"   /   "+state.book;
  $("mode").textContent=state.demo?"合成演示 · 临时库":"所有者 · 本机";
  $("versions").replaceChildren(...(n?state.versions.map(i=>new Option("版本 "+i.version,i.version)):[new Option("草案",0)]));
  if(n>state.versions.length)$("versions").add(new Option("跳至版本…","jump"));
  $("versions").value=v?.version||0;
  $("question").textContent=plan.question||"从两份证据提出可检验的问题";
  const rule=plan.rule||state.fresh.rule;
  $("rule").textContent=rule.name+" · v"+rule.revision;
  const set=(id,val,style="")=>{$(id).textContent=val;$(id).className=style};
  set("rStatus",v?text[v.review]:"未登记",v?.review==="accepted"?"good":"");
  set("dStatus",text[dep],dep==="matched"?"good":"warn");
  set("tStatus",last?text[last.data.result]+(last.live?"":" · 证据失效"):"尚未检验",last&&!last.live?"warn":"");
  $("series").hidden=!last;
  $("marks").replaceChildren();
  if(last){
    const totals={support:0,refute:0,inconclusive:0,lost:0};
    for(const [i,entry] of v.tests.entries()){
      const status=entry.live?entry.data.result:"lost";
      totals[status]++;
      const mark=put($("marks"),"button","");mark.className=status;
      put(mark,"small",String(i+1).padStart(2,"0"));
      put(mark,"b",entry.live?text[status]:"证据失效");
      mark.onclick=()=>{eventID=entry.seq;node="";render();$("detail").focus()};
    }
    $("counts").textContent="支持 "+totals.support+"　反驳 "+totals.refute+"　未决 "+totals.inconclusive+"　失效 "+totals.lost;
  }
  const summary=(key,value)=>$(key).querySelector("b").textContent=value;
  summary("a",quote(pair()?.premise||(!v&&state.fresh.available.premise))||"等待核验");
  summary("b",quote(pair()?.observation||(!v&&state.fresh.available.observation))||"等待核验");
  summary("p",plan.prediction||"填写预测");
  summary("t",v?.tests.length?v.tests.length+" 次检验":"等待测量");
  $("t").classList.toggle("done",!!last);
  const writable=live && v && dep==="matched";
  $("register").textContent=n?"登记新版本":"登记假设";
  $("register").disabled=!live || state.fresh.status!=="matched";
  $("review").disabled=!writable;
  $("upload").hidden=!state.project;
  $("upload").disabled=!writable;
  $("sample").hidden=!state.demo;
  $("sample").disabled=!writable || v.candidates.length>0 || v.tests.length>=3;
  $("test").disabled=!writable || !v.candidates.length;
  $("hint").textContent=!live?"历史版本只读":dep!=="matched"?"请先复核依据与规则":!v?"先固定预测与反证条件":v.candidates.length?
      v.candidates.length+" 份新证据可检验":state.demo?(v.tests.length>=3?"本版三次模拟测量已完成":"导入模拟测量，观察证据变化"):"等待登记后发布的新证据";
  const timeline=$("timeline");timeline.replaceChildren();
  function row(title,sub,meta,click,active){
    const b=put(timeline,"button",title);
    put(b,"span",sub);put(b,"small",meta);
    b.onclick=click;b.classList.toggle("active",!!active);
  }
  for(const ver of [...state.versions].reverse()){
    for(const e of [...ver.events].reverse()){
      row(label(e),e.data.note||e.data.prediction,"v"+ver.version+"   ·   "+new Date(e.at*1000).toLocaleString("zh-CN"),
        ()=>{selected=ver.version;eventID=e.seq;node=e.action==="register"?"p":"";render();$("detail").focus()},eventID===e.seq);
    }
  }
  if(!n)row("核对方法与观察","点击证据节点查看原文","草案",()=>{$("a").click()});
  for(const c of v?.candidates||[])row("可用测量",quote(c),c.study,()=>openForm("test",c.candidate));
  detail();
}
for(const k of ["a","b","p","t"]) $(k).onclick=()=>{node=k;eventID=0;render();$("detail").focus({preventScroll:innerWidth>620})};
function select(version){
  selected=version;node="p";eventID=0;
  if(version ? !current() : state.versions.at(-1)?.version<state.latest){
    main.hidden=true;
    stream(version);
  }else render();
}
$("versions").onchange=()=>{
  let v=$("versions").value;
  if(v==="jump")v=prompt("输入版本号（1 至 "+state.latest+"）");
  const num=Number(v);
  if(Number.isInteger(num)&&num>=1&&num<=state.latest)select(num);
  else render();
};
$("follow").onclick=()=>select(0);
$("close").onclick=()=>dialog.close();
function openForm(action,key){
  const v=current(), plan=display(), area=$("fields");
  editing={action,expected:state.seq,pin:state.fresh.pair?.pin};
  $("actionTitle").textContent=action==="register"?$("register").textContent:text[action];
  $("error").textContent="";$("submit").disabled=false;area.replaceChildren();
  function field(k,value="",choices=null){
    const l=put(area,"label",text[k]);
    const el=put(l,choices?"select":(k==="author"||k==="reviewer"?"input":"textarea"),"");
    el.name=k;el.required=true;
    if(choices)for(const [id,title] of choices)el.add(new Option(title,id));
    else el.maxLength=2000;
    if(value)el.value=value;
    return el;
  }
  if(action==="mapping"){
    editing.ticket=key.ticket;
    definitions(area,state.fresh.rule);
    put(area,"p","核对分子与分母、计算方向和统计口径。只复用这对定义和当前规则，不替代每条主张的原文复核。修改判断会使原有预测依赖失效。");
    const options=[["rejected","不可比或不确定"],["accepted","条件一致且可比"]];
    field("decision","",[["","请选择判断"],...options.filter(([k])=>k!==key.decision)]);
    field("reviewer").placeholder="与规则提出者不同的英文或数字 ID";
    field("note").maxLength=512;
  }else if(action==="challenge"){
    const held=key.concern.state==="open";
    editing.ticket=key.concern.ticket;
    highlighted(area,key);
    put(area,"code",key.item.source);
    if(held)put(area,"p",key.concern.reviewer+" · "+key.concern.note);
    put(area,"p",held?"核对原始记录、勘误和版本后，另一个署名可解除暂停。旧预测仍需重新登记。":
        "仅质疑这条原文主张自身。暂停将影响所有引用它的规则和账本，分歧本身不足以判错。");
    field("decision","",[["","请选择操作"],held?["cleared","已核实，解除暂停"]:["open","存疑，暂停使用"]]);
    field("reviewer",state.demo?(held?"verifier":"reader"):"").placeholder="英文或数字 ID";
    field("note").maxLength=512;
  }else if(action==="assess"){
    editing.ticket=key.ticket;
    put(area,"p",text[key.role]+" · "+key.item.study+" · "+state.fresh.rule.explanation);
    highlighted(area,key);
    if(key.item.definition_source)put(area,"code","定义 · "+key.item.definition_source);
    put(area,"code","主张 · "+key.item.source);
    put(area,"p","请确认对象、量的定义、单位、条件和主张都指向同一研究对象和适用范围，并核实引文来自原始材料。");
    put(area,"p","索引定义 · "+key.item.definition.text+"　预期措辞 · "+state.fresh.rule.meaning[key.role]);
    const options=[["rejected","不可比"],["accepted","可比"]];
    field("decision","",[["","请选择判断"],...options.filter(([k])=>k!==key.decision)]);
    const user=field("reviewer",state.demo?"demo-reader":"");
    user.pattern="[A-Za-z0-9][A-Za-z0-9._\\-]{0,127}";
    user.placeholder="与原审核人不同的英文或数字 ID";
    field("note").maxLength=512;
  }else if(action==="register"){
    for(const k of ["question",...fields])field(k,plan[k]);
    const p=state.fresh.pair;
    put(area,"p","即将固定以下引文");
    for(const item of [p.premise,p.observation])put(area,"p",item.study+" · "+quote(item));
  }else{
    if(action==="test"){
      const pick=field("candidate",key,v.candidates.map(c=>[c.candidate,c.study]));
      const info=put(area,"p","");
      pick.onchange=()=>{const c=v.candidates.find(i=>i.candidate===pick.value);info.textContent=quote(c)+"  "+c.definition.text+" · "+c.source+(c.definition_source?" · "+c.definition_source:"")};
      pick.onchange();
      field("result","",[["inconclusive","未决"],["support","支持"],["refute","反驳"]]);
    }else field("decision","",[["revise","需修改"],["accepted","通过"]]);
    field("reviewer",state.demo?"研究员":"");field("note");
  }
  dialog.showModal();
}
for(const k of ["register","review","test"]) $(k).onclick=()=>openForm(k);
async function save(payload){
  if(!connected)return;
  const error=dialog.open?$("error"):$("notice");
  $("submit").disabled=true;
  try{
    const res=await fetch("/append",{method:"POST",headers,body:JSON.stringify(payload)});
    if(!res.ok){
      const info=await res.json();
      if(info.error==="invalid_event"){
        error.textContent="署名请使用英文字母或数字开头的 ID，可包含点、下划线或短横线。";return;
      }
      if(info.error==="second_reader_required"){
        error.textContent="请使用与首次审核或质疑者不同的复核署名。";return;
      }
      throw Error();
    }
    if(dialog.open)dialog.close();
    $("notice").textContent="";select(0);
  }catch{error.textContent="未能确认保存。请核对最新记录、证据版本和输入，再重新操作。"}
  finally{$("submit").disabled=false}
}
$("upload").onclick=()=>location.replace("/measurement#"+token);
$("sample").onclick=()=>save({action:"sample",expected:state.seq});
$("edit").onsubmit=e=>{
  e.preventDefault();
  const data=Object.fromEntries(new FormData(e.target));
  if(editing.action==="register")data.pin=editing.pin;
  if(["assess","challenge","mapping"].includes(editing.action))data.ticket=editing.ticket;
  save({action:editing.action,expected:editing.expected,data});
};
let active;
async function stream(end=0){
  active?.abort();
  const controller=active=new AbortController();
  const {signal}=controller;
  try{
    const response=await fetch("/stream",{method:"POST",signal,headers:{...headers,"X-History-End":String(end)}});
    if(!response.ok)throw Error();
    const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer="";
    while(true){
      const {value,done}=await reader.read();
      if(done)break;
      buffer+=value;
      const lines=buffer.split("\n");buffer=lines.pop();
      for(const line of lines)if(line){
        if(signal.aborted)return;
        const next=JSON.parse(line);
        if(selected && !next.versions.some(v=>v.version===selected)){
          if(selected<=next.latest)return stream(selected);
          selected=0;
        }
        const changed=dialog.open && (
          next.fresh.mapping_review?.ticket!==state?.fresh.mapping_review?.ticket ||
          (editing.action==="challenge" && !next.fresh.cards.some(c=>c.concern.ticket===editing.ticket)) ||
          (editing.action==="assess" && !next.fresh.cards.some(c=>c.ticket===editing.ticket)) ||
          next.seq!==editing.expected ||
          next.fresh.pair?.pin!==editing.pin ||
          (editing.action==="test" && JSON.stringify(next.versions.at(-1)?.candidates)!==JSON.stringify(state?.versions.at(-1)?.candidates)) ||
          next.versions.at(-1)?.dependency!==state?.versions.at(-1)?.dependency);
        if(changed && !$("submit").disabled){
          if(["test","assess","challenge","mapping","register"].includes(editing.action))dialog.close();
          else{
            $("submit").disabled=true;
            $("error").textContent="依据或记录已更新，请复制需要保留的草稿后重新打开。";
          }
        }
        state=next;
        connected=true;main.hidden=false;$("online").textContent="实时同步";$("online").className="live";
        $("notice").textContent=changed && !$("submit").disabled?"记录或候选已更新，请核对最新状态。":"";

        render();
        $("map").classList.remove("pulse");void $("map").offsetWidth;$("map").classList.add("pulse");
      }
    }
  }catch{}
  if(signal.aborted)return;
  connected=false;main.hidden=true;dialog.close();
  $("online").textContent="连接中断";$("online").className="";
  $("notice").textContent=token?"无法读取实时证据。请核对本机工作台地址和服务状态。":"本页没有会话凭据。请重新打开终端显示的完整地址。";
  if(token)setTimeout(()=>{if(!signal.aborted)stream(end)},3000);
}
stream();

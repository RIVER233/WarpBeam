"use strict";
const $=id=>document.getElementById(id), token=location.hash.slice(1);
const measure=location.pathname==="/measurement";
history.replaceState(null,"",location.pathname);
const form=$("project"), labels={
  subject:"研究对象",quantity:"测量量",operation:"计算方法",unit:"单位或单位短语",condition:"适用条件",
  premise:"前提措辞",observation:"观察措辞",measurement:"未来测量的中性措辞",definition:"完整定义原句",
  explanation:"比较理由与适用范围",left:"方法研究编号",right:"观察研究编号",study:"独立测量研究编号",
  a:"方法原文",b:"观察原文",text:"测量原文",other_definition:"观察文献的定义原句",
  other_operation:"观察文献的计算方法",reason:"为何可比，哪些差异会影响判定"
};
const sample={
  subject:"S1",quantity:"增益",operation:"输出与输入之比",unit:"V/V",condition:"20–40 °C",
  premise:"保持恒定",observation:"升至",measurement:"测得",definition:"S1 增益为输出与输入之比，单位 V/V",
  explanation:"对同一型号，核对温度变化时增益恒定的假设。",left:"manual",right:"calibration",
  a:"S1 增益为输出与输入之比，单位 V/V。\n\n方法手册假设 S1 增益在 20–40 °C 保持恒定，取 1 V/V。",
  b:"S1 增益为输出与输入之比，单位 V/V。\n\n标定报告显示 S1 增益在 20–40 °C 从 1.00 升至 1.05 V/V。"
};
const errors={
  invalid_mapping:"请核对两份不同的定义，确认计算方法及单位都可在对应原句中定位。",
  invalid_file:"只支持 4 MiB 内的 TXT 或 PDF 原件。",
  invalid_pdf:"PDF 无法解析，请检查文件或提供文本摘录。",
  pdf_unavailable:"当前环境未安装可选 PDF 组件，可换用 TXT 原件。",
  format_mismatch:"文件内容与扩展名不一致。",
  no_searchable_text:"未提取到可搜索的正文，请检查文字层。",
  invalid_utf8:"文本原件需要 UTF-8 编码。",
  title_conflict:"题名与文献首页不一致",doi_conflict:"DOI 与原件不一致",
  title_required:"请填写标题",doi_not_in_header:"未在首页核实 DOI",
  ambiguous_header:"首页包含多组题名或 DOI",unconfirmed_pdf_title:"PDF 元数据题名无法在首页确认",
  invalid_event:"编号或署名应以英文字母或数字开头，最长 128 个字符。",
  same_study:"两份材料的来源或内容相同。请分别提供独立研究。",
  invalid_rule:"请检查规则字段、完整定义和比较理由。",
  invalid_project:"请检查必填项。每份摘录至少一个有效字符，最多 48000 个字符。",
  invalid_meaning:"核对各项措辞。请分别填写不同的原文短语，数字单位请连同「单位」一起填写。",
  invalid_bridge:"完整定义中需要明确出现对象和测量量，结果句中请使用相同的对象与量短语。",
  invalid_unit:"定义中找不到指定单位。请检查大小写和单位前缀。",
  not_ready:"摘录未通过导入检查，请检查是否包含空白、异常字符或互相冲突的题录。",
  study_used:"该研究编号已有记录。仅可添加来自独立研究的新测量。",
  ineligible:"测量重复或来源不独立，未保存。",
  conflict:"工作台记录已更新，请返回工作台后重新添加。",
  stale:"材料或规则已变更，请重新预览并检查依据。",
  occupied_project:"目录已有其他内容。请重新运行命令打开已有项目，或指定空目录。",
  storage_error:"无法保存。请检查目录权限、可用空间和本地文件系统。",
  invalid_entry:"无法读取输入。请缩短摘录后重试。"
};
const roles={premise:"方法前提",observation:"独立观察",measurement:"独立测量"};
const gaps={definition:"定义",result:"结果",subject:"对象",quantity:"测量量",unit:"单位",condition:"条件",
  operation:"计算方法",cue:"措辞",overlap:"句子重叠",stance:"否定表达",bridge:"共同短语"};
function explain(code){
  const [role,status,fields]=code.split(".");
  if(role==="intake")return "原件未通过预检 · "+status.split(",").map(k=>errors[k]||k).join("、");
  if(!roles[role])return errors[code]||"无法完成检查，请核对材料和输入 · "+code;
  const tips={missing:"找不到定义或结果原句。",ambiguous:"发现多处候选，请缩小摘录范围并保留必要上下文。",
    exhausted:"命中段落过多，请缩小范围。",insufficient:"无法唯一核对原句，请检查条件、单位与措辞。"};
  return roles[role]+" · "+tips[status]+(fields?" 请核对"+fields.split(",").map(k=>gaps[k]||k).join("、")+"。":"");
}
async function send(payload){
  const result=await fetch("/project",{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+token},
    body:JSON.stringify(payload)});
  if(result.status===403)throw Error("请重新打开终端提供的完整地址。");
  const data=await result.json();
  if(!result.ok)throw Error(explain(data.error));
  return data;
}
let ticket,expected,revision=0;
function reset(){
  revision++;
  ticket=null;
  $("feedback").textContent="";
  $("approval").hidden=true;$("agree").checked=false;$("confirm").disabled=true;
}
form.elements.reviewer.addEventListener("input",reset);
function put(parent,tag,text){
  const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
}
function field(box,key,large=false){
  const label=put(box,"label",labels[key]);
  const el=put(label,large?"textarea":"input","");
  el.name=key;el.required=true;el.maxLength=large?48000:key==="explanation"?1024:key==="definition"?1000:128;
  el.placeholder=sample[key]||"";
  if(large)el.rows=6;
  el.addEventListener("input",reset);
  return el;
}
const uploads=new Map(), clearFiles=[];
function note(id,key){
  const col=put($("notes"),"div","");
  field(col,id);
  const source=put(col,"label","来源类型"), type=put(source,"select","");
  type.add(new Option("摘录 · 粘贴或选 TXT","note"));
  type.add(new Option("文献原件 · TXT 或文本 PDF","paper"));
  type.setAttribute("aria-label",labels[key]+"来源类型");
  const file=put(col,"input","");
  file.type="file";
  file.setAttribute("aria-label","读取"+labels[key]);
  const meta=put(col,"div","");
  function metadata(label){
    const box=put(meta,"label",label), input=put(box,"input","");
    input.maxLength=512;
    input.addEventListener("input",reset);
    return input;
  }
  const title=metadata("核对题名"), doi=metadata("核对 DOI（如有）");
  const area=field(col,key,true), info=put(col,"p","");
  const configure=()=>{
    const paper=type.value==="paper";
    file.accept=paper?".txt,.pdf":".txt,text/plain";
    file.required=paper;title.required=paper;meta.hidden=!paper;
    area.readOnly=paper;area.required=!paper;
    area.placeholder=paper?"选择文献后查看前 32 段提取结果":sample[key]||"粘贴测量原句";
    file.value=area.value=title.value=doi.value=info.textContent="";
    uploads.delete(key);reset();
  };
  configure();
  type.onchange=()=>{
    if((area.value||file.value)&&!window.confirm("切换来源类型会清除该份输入，继续吗？")){
      type.value=type.value==="paper"?"note":"paper";return;
    }
    configure();
  };
  clearFiles.push(()=>{type.value="note";configure()});
  area.addEventListener("input",()=>{file.value=""});
  file.onchange=async()=>{
    const picked=file.files[0]; if(!picked)return;
    reset();
    const paper=type.value==="paper";
    uploads.delete(key);
    const locked=[...form.elements,$("example"),$("back")];
    locked.forEach(el=>el.disabled=true);
    info.textContent="正在读取本机文件…";
    try{
      if(!paper){
        if(picked.size>192000)throw Error();
        const value=new TextDecoder("utf-8",{fatal:true}).decode(await picked.arrayBuffer());
        if(value.length>48000)throw Error();
        area.value=value;info.textContent="";
      }else{
        area.value=title.value=doi.value="";
        if(picked.size>4194304)throw Error("每份原件最多 4 MiB。");
        const upload={format:picked.name.split(".").pop().toLowerCase()};
        upload.body=await new Promise((resolve,reject)=>{
          const reader=new FileReader();
          reader.onload=()=>resolve(reader.result.split(",")[1]);
          reader.onerror=()=>reject(Error("读取失败，请重新选择文件。"));
          reader.readAsDataURL(picked);
        });
        const result=await send({action:"inspect",upload});
        title.value=result.title;doi.value=result.doi;
        area.value=result.preview;
        info.textContent=result.passages+" 段 · SHA-256 "+result.sha256.slice(0,12)+"… · 请与原件核对题名和 DOI。";
        uploads.set(key,{upload,title,doi});
      }
    }catch(err){
      file.value="";
      info.textContent=paper?err.message:"请选取不超过 48000 个字符的 UTF-8 纯文本。";
    }finally{
      locked.forEach(el=>el.disabled=false);
      reset();
    }
  };
}
function toggleMapping(){
  const enabled=$("different").checked;
  $("variants").hidden=!enabled;
  $("mappingFields").replaceChildren();
  if(enabled){
    for(const key of ["other_definition","other_operation","reason"])field($("mappingFields"),key).maxLength=1000;
  }
  reset();
}
$("different").onchange=toggleMapping;
const home=()=>location.replace("/#"+token);
$("back").onclick=home;
$("example").onclick=()=>{
  if((uploads.size||$("different").checked||Object.keys(sample).some(k=>form.elements[k].value))&&!window.confirm("用虚构示例替换当前未保存的输入？"))return;
  for(const clear of clearFiles)clear();
  $("different").checked=false;toggleMapping();
  for(const [k,v] of Object.entries(sample))form.elements[k].value=v;
  reset();
};
$("agree").onchange=()=>{$("confirm").disabled=!ticket||!$("agree").checked};
async function submit(save){
  const start=revision;
  const data=Object.fromEntries(new FormData(form));
  const papers={};
  for(const [key,{upload,title,doi}] of uploads){
    papers[key]={upload,title:title.value,doi:doi.value};
    data[key]="";
  }
  const controls=[...form.elements,$("example"),$("back")];
  controls.forEach(el=>el.disabled=true);
  $("feedback").textContent=save?"正在保存…":"正在核对两段原文…";
  try{
    const result=await send({action:save?"confirm":"preview",form:data,papers,expected,ticket,approved:$("agree").checked});
    if(result.saved){home();return}
    if(start!==revision)return;
    ticket=result.ticket;
    $("feedback").textContent="请检查原文位置，确认单位和条件属于同一对象。";
    const matches=$("matches");matches.replaceChildren();
    for(const card of result.cards){
      const p=card.proposal, article=put(matches,"article","");
      put(article,"b",roles[card.role]+" · "+card.study);
      if(card.paper)put(article,"p",[card.paper.title,card.paper.doi,"SHA-256 "+card.paper.sha256].filter(Boolean).join(" · "));
      for(const [name,q,ref] of [["定义",p.definition,p.definition_source],["主张",p.evidence[0],p.source]]){
        put(article,"p",q.text);
        const page=p.pages[name==="定义"?0:1];
        put(article,"small",name+(page?" · 第 "+page+" 页":"")+" · 段落 "+ref.slice(-10)+" · 字符 "+q.start+"–"+q.end);
      }
    }
    $("approval").hidden=false;
    $("approval").scrollIntoView({block:"nearest"});
  }catch(err){reset();$("feedback").textContent=err.message}
  finally{controls.forEach(el=>el.disabled=false);$("confirm").disabled=!ticket||!$("agree").checked}
}
form.onsubmit=e=>{e.preventDefault();reset();submit(false)};
$("confirm").onclick=()=>{if(ticket&&$("agree").checked)submit(true)};
send({action:"status"}).then(info=>{
  if(info.created!==measure){if(info.created)home();else location.replace("/setup#"+token);return}
  expected=info.seq;
  $("mode").textContent="项目 · "+info.name;
  $("online").className="live";$("online").textContent="本机已连接";
  $("heading").textContent=measure?"添加独立测量":"建立研究项目";
  if(measure){
    $("settings").hidden=true;$("back").hidden=false;
    $("sources").textContent="01　导入登记后的测量";$("step").textContent="02　检查证据";
    const m=info.rule.meaning.measurement;
    $("intro").textContent="原文须包含完整定义「"+m.alignment.definition+"」，另一句包含「"+info.rule.measurement_bridge+"」、"+
       m.alignment.condition+"、"+m.unit_phrase+" 和「"+m.cue+"」。";
    note("study","text");
    form.elements.text.placeholder="粘贴独立测量的定义与结果原句";
  }else{
    $("intro").textContent="创建可重开的本机项目。预览后再保存，随后由另一位读者复核语义。";
    $("example").hidden=false;
    for(const k of Object.keys(labels).slice(0,10))field($("terms"),k);
    note("left","a");note("right","b");
  }
  form.hidden=false;
}).catch(e=>{$("online").textContent="连接失败";$("intro").textContent=e.message});

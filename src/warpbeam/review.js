"use strict";
const $ = id => document.getElementById(id);
const form = document.querySelector("form");
const token = location.hash.slice(1);
history.replaceState(null, "", "/");
const kinds = {claim:"单篇主张", link:"跨文献关联", counter:"反证候选"};
const decisions = {useful:"有效发现", wrong:"错误", uncertain:"存疑"};
const errors = {conflict:"材料或复核记录已变更，请刷新后重新核对。", stale:"原文已修订或撤回，此项不可复核。",
  unavailable:"原授权不可用，已停止展示。", invalid_review:"请检查署名与理由，署名应与提议者不同。",
  invalid_event:"请检查编号，仅使用英文字母、数字、点、下划线和短横线。"};
let page = 0, epoch = 0, current, started, elapsed = 0;
function seconds(){
  return Math.max(1, Math.ceil((elapsed + (started == null ? 0 : performance.now() - started))/1000));
}
document.addEventListener("visibilitychange", () => {
  if(started != null) elapsed += performance.now() - started;
  started = current && !document.hidden ? performance.now() : null;
});
setInterval(() => { if(current) $("elapsed").textContent = "本次查看 " + seconds() + " 秒"; }, 500);
async function post(action, args){
  const response = await fetch("/review", {method:"POST", headers:{"Content-Type":"application/json",
    Authorization:"Bearer " + token}, body:JSON.stringify({action, ...args})});
  if(response.status === 403) throw Error("请从终端重新打开完整地址。");
  const result = await response.json();
  if(!response.ok) throw Error(errors[result.error] || "无法核对当前记录，请刷新队列。");
  return result;
}
function add(parent, tag, text){
  const child = document.createElement(tag);
  child.textContent = text;
  parent.append(child);
  return child;
}
function clear(){
  current = started = null;
  form.hidden = true;
  $("cards").replaceChildren();
  $("headline").textContent = "请选择一项候选";
  $("reason").textContent = "核对对象、条件、单位和研究来源。引文命中只说明文字存在。";
  $("notice").textContent = "";
  return ++epoch;
}
async function load(message = ""){
  const generation = clear();
  $("timeline").replaceChildren();
  try {
    const result = await post("list", {page});
    if(generation !== epoch) return;
    $("status").textContent = message || (result.items.length ? "待审优先 · 选择候选查看原文" : "本页暂无候选");
    $("page").textContent = "第 " + (page + 1) + " 页";
    $("prev").disabled = !page;
    $("next").disabled = !result.more;
    for(const item of result.items){
      const btn = add($("timeline"), "button", kinds[item.kind] + " · " + item.agent);
      add(btn, "small", item.id.slice(0,8) + " · " + (decisions[item.decision] || "待复核") + (item.active ? "" : " · 授权失效"));
      btn.disabled = !item.active;
      btn.onclick = () => inspect(item.id, btn);
    }
  } catch(e){ if(generation === epoch) $("notice").textContent = e.message; }
}
function render(item){
  const p = item.proposal;
  $("headline").textContent = p.statement;
  $("reason").textContent = "模型理由 · " + p.reason;
  for(const e of item.evidence){
    const card = add($("cards"), "article", "");
    add(card, "b", e.doc_id + " · v" + e.revision + (e.page == null ? "" : " · 第 " + e.page + " 页"));
    const chars = Array.from(e.text);
    const para = add(card, "p", chars.slice(0,e.start).join(""));
    add(para, "mark", chars.slice(e.start,e.end).join(""));
    para.append(chars.slice(e.end).join(""));
    add(card, "small", "[" + e.start + ", " + e.end + ") · " + e.ref);
  }
  const leads = add($("cards"), "article", "");
  add(leads, "b", "当前反证检索 · " + p.counter_query);
  if(item.submitted_snapshot !== item.snapshot) add(leads, "p", "可见语料已变化，以下为重新检索结果。");
  if(!item.leads.length) add(leads, "p", "检索窗口内没有其他命中，仍可能存在反例。");
  for(const hit of item.leads){
    add(leads, "p", hit.snippet);
    add(leads, "small", hit.ref);
  }
  if(item.review){
    const v = item.review;
    const card = add($("cards"), "article", "");
    add(card, "b", "历史复核 · " + decisions[v.decision] + " · " + v.reviewer + " · " + v.seconds + " 秒");
    add(card, "p", (v.finding || "") + " " + v.note);
    if(v.snapshot !== item.snapshot) add(card, "small", "这项判断基于较早的检索快照。");
    return;
  }
  current = item;
  $("decision").value = $("finding").value = $("note").value = "";
  $("decision").onchange();
  $("elapsed").textContent = "";
  $("submit").disabled = false;
  form.hidden = false;
  elapsed = 0;
  started = document.hidden ? null : performance.now();
}
async function inspect(id, btn){
  const generation = clear();
  for(const b of $("timeline").children) b.classList.toggle("active", b === btn);
  try {
    const item = await post("inspect", {id});
    if(generation !== epoch) return;
    render(item);
    $("headline").scrollIntoView({block:"nearest"});
  } catch(e){ if(generation === epoch) $("notice").textContent = e.message; }
}
$("decision").onchange = () => {
  $("finding").required = $("decision").value === "useful";
  $("findingLabel").hidden = !$("finding").required;
};
form.onsubmit = async event => {
  event.preventDefault();
  if(!current || $("submit").disabled) return;
  const generation = epoch;
  $("submit").disabled = true;
  try {
    await post("decide", {id:current.id, snapshot:current.snapshot, reviewer:$("reviewer").value,
      decision:$("decision").value, finding:$("finding").value, note:$("note").value, seconds:seconds()});
    if(generation === epoch) await load("复核已保存");
  } catch(e){
    if(generation !== epoch) return;
    if([errors.conflict, errors.stale, errors.unavailable].includes(e.message)) clear();
    $("notice").textContent = e.message;
    $("submit").disabled = false;
  }
};
$("prev").onclick = () => { page--; load(); };
$("next").onclick = () => { page++; load(); };
$("reload").onclick = () => { page = 0; load(); };
load();

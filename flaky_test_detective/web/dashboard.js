"use strict";

const $ = (id) => document.getElementById(id);
const state = {project: "dashboard-demo", days: 7, rank: [], trends: [], selection: null, generation: 0, historyGeneration: 0, busy: false};
const validKey = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/;
const palette = {passed:"#07998d", failed:"#cf397d", skipped:"#ec9944"};
const svgNs = "http://www.w3.org/2000/svg";

function element(tag, text, classes) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (classes) el.className = classes;
  return el;
}
function svgElement(tag, attrs, text) {
  const el = document.createElementNS(svgNs, tag);
  Object.entries(attrs).forEach(([key, value]) => el.setAttribute(key, String(value)));
  if (text !== undefined) el.textContent = text;
  return el;
}
function percent(value, precision = 1) {
  return value == null ? "—" : (Number(value) * 100).toFixed(precision).replace(/\.0$/, "") + "%";
}
function shortDay(value) {
  const d = new Date(value.slice(0,10) + "T00:00:00Z");
  return new Intl.DateTimeFormat("en-GB", {day:"numeric", month:"short", timeZone:"UTC"}).format(d);
}
function announce(text, error = false) {
  $("notice").textContent = text;
  $("notice").classList.toggle("error", error);
}
function uploadNotice(text, error = false) {
  $("upload-status").textContent = text;
  $("upload-status").classList.toggle("error", error);
}
function path(project = state.project) {
  return "/v1/projects/" + encodeURIComponent(project);
}
async function api(url, options) {
  const response = await fetch(url, options);
  let data;
  try { data = await response.json(); }
  catch { throw new Error("Unexpected response from the API."); }
  if (!response.ok) {
    const message = typeof data.detail === "string" ? data.detail
      : Array.isArray(data.detail) ? data.detail.map((x) => String(x.msg || "Validation failed")).join("; ")
      : "Request failed with status " + response.status;
    throw new Error(message);
  }
  return {status: response.status, data};
}
function empty(container, message) {
  container.replaceChildren(element("div",message,"empty-state"));
}
function selectedKey(row) {
  return JSON.stringify([row.suite,row.classname,row.name]);
}
function resetKpis() {
  for (const id of ["kpi-executions","kpi-failure","kpi-flaky","kpi-skipped"]) $(id).textContent = "—";
  $("kpi-executions-detail").textContent = "Selected date window";
  $("kpi-failure-detail").textContent = "Passed + failed only";
  $("kpi-flaky-detail").textContent = "Matching volatility threshold";
  $("kpi-skipped-detail").textContent = "Excluded from rate denominator";
}
function renderKpis() {
  const rows = state.trends;
  const count = rows.reduce((a,b) => a+b.test_executions,0);
  const failed = rows.reduce((a,b) => a+b.failures,0);
  const passed = rows.reduce((a,b) => a+b.passes,0);
  const skipped = rows.reduce((a,b) => a+b.skipped,0);
  $("kpi-executions").textContent = count.toLocaleString();
  $("kpi-executions-detail").textContent = rows.length + " reported date" + (rows.length !== 1 ? "s" : "");
  $("kpi-failure").textContent = percent((passed+failed) ? failed/(passed+failed) : null);
  $("kpi-failure-detail").textContent = failed+" failed of "+(passed+failed)+" comparable";
  $("kpi-flaky").textContent = state.rank.length >= 200 ? "200+" : state.rank.length.toLocaleString();
  $("kpi-flaky-detail").textContent = "All history · ≥ "+$("min-observations").value+" runs";
  $("kpi-skipped").textContent = skipped.toLocaleString();
}
function renderTrend() {
  const chart = $("trend-chart");
  if (!state.trends.length) {
    empty(chart,"No reports in this project yet.");
    $("trend-note").textContent = "Import a report or load sample data to see a trend.";
    return;
  }
  chart.replaceChildren();
  const rows = [...state.trends].reverse();
  const w = Math.max(320, chart.clientWidth || 600), h = 190, margin = {l:32,r:7,t:9,b:30};
  const plotW = w-margin.l-margin.r, plotH = h-margin.t-margin.b;
  const max = Math.max(...rows.map(r=>r.test_executions),1);
  const step = Math.max(1, Math.ceil(max/4)), ceiling = step*4;
  const svg = svgElement("svg",{viewBox:`0 0 ${w} ${h}`,role:"img","aria-label":"Stacked daily test results: passed, failed and skipped"});
  for (let i=0;i<=4;i++) {
    const y=margin.t+plotH-i*plotH/4;
    svg.append(svgElement("line",{x1:margin.l,y1:y,x2:w-margin.r,y2:y,stroke:"#e5e8e5","stroke-width":1}));
    svg.append(svgElement("text",{x:margin.l-7,y:y+4,"font-size":10,fill:"#63707e","text-anchor":"end"},String(i*step)));
  }
  const dx=plotW/rows.length, bw=Math.max(2,Math.min(37,dx*.62));
  rows.forEach((row,i)=>{
    const x=margin.l+dx*(i+.5)-bw/2;
    let y=margin.t+plotH;
    const g=svgElement("g",{});
    for (const [status,key] of [["passed","passes"],["failed","failures"],["skipped","skipped"]]) {
      const value=row[key], size=value*plotH/ceiling;
      if (size>0) {
        y-=size;
        const rect=svgElement("rect",{x,y,width:bw,height:size,fill:palette[status],rx:1});
        rect.append(svgElement("title",{},row.day+": "+status+" "+value));
        g.append(rect);
      }
    }
    if (i % Math.max(1,Math.ceil(rows.length/7))===0 || i===rows.length-1) {
      g.append(svgElement("text",{x:x+bw/2,y:h-8,"font-size":10,fill:"#63707e","text-anchor":"middle"},shortDay(row.day)));
    }
    svg.append(g);
  });
  chart.append(svg);
  const eligible=rows.filter(r=>r.failure_rate!==null);
  if (eligible.length) {
    const peak=eligible.reduce((a,b)=>a.failure_rate>=b.failure_rate?a:b);
    $("trend-note").textContent = "Peak failure rate: "+percent(peak.failure_rate)+" on "+shortDay(peak.day)+".";
  } else $("trend-note").textContent = "Only skipped outcomes; failure rate is unavailable.";
}
function renderRank() {
  const search=$("rank-search").value.trim().toLowerCase();
  const displayed=state.rank.filter(r=>[r.name,r.classname,r.suite].some(x=>x.toLowerCase().includes(search)));
  const body=$("rank-rows");
  body.replaceChildren();
  if (!displayed.length) {
    const tr=element("tr"),td=element("td",search ? "No tests match your search." : "No unstable tests meet the minimum observation count.");
    td.colSpan=4; tr.append(td);body.append(tr);
  }
  displayed.forEach(row=>{
    const tr=element("tr");
    const active=state.selection && selectedKey(state.selection)===selectedKey(row);
    if (active) tr.classList.add("rank-selected");
    const name=element("td"), btn=element("button",row.name,"rank-button");
    btn.type="button"; btn.setAttribute("aria-pressed",String(Boolean(active)));
    btn.append(element("small",row.suite+" / "+row.classname));
    btn.addEventListener("click",()=>selectTest(row));
    name.append(btn);
    const rate=element("td"), rateBox=element("div",undefined,"rank-rate"),track=element("div",undefined,"rate-track"),fill=element("div",undefined,"rate-fill");
    const numeric=Math.min(1,Math.max(0,Number(row.switch_rate)));
    fill.style.width=(numeric*100)+"%";
    if(numeric<.67)fill.classList.add(numeric>=.34?"medium":"low");
    track.append(fill);
    rateBox.append(track,element("span",percent(row.switch_rate,1)));
    rate.append(rateBox);
    tr.append(name,element("td",String(row.observations)),element("td",String(row.switches)),rate);
    body.append(tr);
  });
  $("rank-count").textContent=displayed.length+" of "+state.rank.length+(state.rank.length===200 ? "+":"")+" ranked candidates";
}
function clearHistory(message) {
  state.historyGeneration++;
  state.selection=null;
  $("history-test").textContent=message || "Choose a ranked test to inspect its history.";
  $("history-metrics").replaceChildren();
  $("history-strip").replaceChildren();
  empty($("history-list"),"No selected test.");
  $("history-note").textContent="Outcomes sorted by run event time.";
}
async function selectTest(row) {
  state.selection=row;
  const generation=++state.historyGeneration, project=state.project;
  renderRank();
  $("history-test").textContent=row.name+" · "+row.suite+" / "+row.classname;
  $("history-metrics").replaceChildren();
  function metric(value,label,accent=false) {
    const item=element("div",undefined,"history-metric");
    item.append(element("strong",String(value),accent?"flake":""),element("span",label));
    return item;
  }
  $("history-metrics").append(metric(percent(row.switch_rate),"switch rate",true),metric(row.observations,"runs"),metric(row.switches,"switches"));
  $("history-strip").replaceChildren();
  empty($("history-list"),"Loading history…");
  try {
    const params=new URLSearchParams({suite:row.suite,classname:row.classname,name:row.name,limit:"30"});
    const {data}=await api(path(project)+"/history?"+params);
    if(generation!==state.historyGeneration || project!==state.project)return;
    const history=data.items;
    $("history-list").replaceChildren();
    if(!history.length){empty($("history-list"),"No history found.");return;}
    [...history].reverse().forEach(run=>{
      const item=element("span",undefined,"strip-cell "+run.status);
      item.title=run.run_key+" · "+run.status+" · "+run.started_at;
      item.setAttribute("aria-label",item.title);$("history-strip").append(item);
    });
    history.forEach(run=>{
      const line=element("div",undefined,"history-row");
      const status=element("span",undefined,"history-status");
      status.append(element("i",undefined,"dot "+run.status),element("span",run.status));
      line.append(element("strong",run.run_key),status,element("span",shortDay(run.started_at)));
      $("history-list").append(line);
    });
    $("history-note").textContent="Latest "+history.length+" executions · strip reads oldest → newest";
  } catch(err) {
    if(generation===state.historyGeneration)empty($("history-list"),err.message);
  }
}
async function refresh() {
  const generation=++state.generation;
  const project=state.project;
  $("context-label").textContent="Project: "+project+" · loading";
  try {
    const [ranking,trend] = await Promise.all([
      api(path(project)+"/flaky?"+new URLSearchParams({min_observations:$("min-observations").value,limit:"200"})),
      api(path(project)+"/trends?"+new URLSearchParams({limit:String(state.days)}))
    ]);
    if(generation!==state.generation)return;
    state.rank=ranking.data.items;state.trends=trend.data.items;
    $("context-label").textContent="Project: "+project+" · "+state.trends.length+" recent reported dates";
    renderKpis();renderTrend();
    const selected=state.selection ? state.rank.find(r=>selectedKey(r)===selectedKey(state.selection)) : undefined;
    if(selected || state.rank.length) await selectTest(selected || state.rank[0]);
    else {clearHistory();renderRank();}
  } catch(err) {
    if(generation!==state.generation)return;
    state.rank=[];state.trends=[];resetKpis();renderTrend();clearHistory();renderRank();
    $("context-label").textContent="Project: "+project+" · unavailable";
    announce("Unable to load data: "+err.message,true);
  }
}
function setProject(project) {
  if(!validKey.test(project)||project.length>80){announce("Enter a valid project name (letters, numbers, dash, dot or underscore).",true);return false;}
  if(project!==state.project){state.selection=null;state.historyGeneration++;state.rank=[];state.trends=[];resetKpis();renderRank();renderTrend();clearHistory();}
  state.project=project;$("project").value=project;
  return true;
}
function toggleBusy(value) {
  state.busy=value;
  $("load-demo").disabled=value;
  $("open-upload").disabled=value;
  $("project-form").querySelector("button").disabled=value;
}
async function healthCheck() {
  try {
    await api("/healthz");
    $("health").replaceChildren(element("span",undefined,"dot online"),document.createTextNode(" API online"));
  } catch {
    $("health").replaceChildren(element("span",undefined,"dot failed"),document.createTextNode(" API unavailable"));
  }
}

$("project-form").addEventListener("submit",evt=>{
  evt.preventDefault();if(state.busy)return;
  const p=$("project").value.trim();
  if(setProject(p)){announce("");refresh();}
});
$("date-filter").addEventListener("click",evt=>{
  const btn=evt.target.closest("button[data-days]");
  if(!btn)return;
  state.days=Number(btn.dataset.days);
  for(const b of $("date-filter").querySelectorAll("button"))b.setAttribute("aria-pressed",String(b===btn));
  refresh();
});
$("min-observations").addEventListener("change",refresh);
$("rank-search").addEventListener("input",renderRank);

const sampleTests=[
  ["checkout_reserves_inventory","PurchaseFlow","billing",["passed","failed","passed","failed","passed","failed","passed","failed"]],
  ["refresh_session_token","AuthSuite","auth",["failed","passed","failed","skipped","passed","failed","passed","passed"]],
  ["retry_webhook_delivery","IntegrationTest","events",["passed","failed","failed","passed","passed","failed","failed","passed"]],
  ["write_audit_record","PersistenceSuite","storage",["passed","passed","passed","failed","passed","passed","failed","passed"]],
  ["read_catalog_cache","CatalogSuite","catalog",["passed","passed","skipped","passed","failed","passed","passed","passed"]],
  ["legacy_tax_calculation","PurchaseFlow","billing",Array(8).fill("failed")],
  ["list_orders","PurchaseFlow","billing",Array(8).fill("passed")],
  ["validate_jwt_signature","AuthSuite","auth",["passed","passed","passed","passed","passed","passed","skipped","passed"]],
  ["render_invoice","PurchaseFlow","billing",Array(8).fill("passed")],
  ["record_joined_event","IntegrationTest","events",["passed","skipped","passed","passed","passed","passed","passed","passed"]],
  ["close_connection","PersistenceSuite","storage",Array(8).fill("passed")],
  ["search_catalog","CatalogSuite","catalog",Array(8).fill("passed")]
];
function sampleXml(index) {
  const xml=document.implementation.createDocument(null,"testsuites");
  const root=xml.documentElement,suites=new Map();
  sampleTests.forEach(([name,classname,suite,outcomes])=>{
    if(!suites.has(suite)){
      const el=xml.createElement("testsuite");el.setAttribute("name",suite);root.append(el);suites.set(suite,el);
    }
    const tc=xml.createElement("testcase");
    tc.setAttribute("name",name);tc.setAttribute("classname",classname);tc.setAttribute("time","0.075");
    if(outcomes[index]==="failed")tc.append(xml.createElement("failure"));
    if(outcomes[index]==="skipped")tc.append(xml.createElement("skipped"));
    suites.get(suite).append(tc);
  });
  return new XMLSerializer().serializeToString(xml);
}
$("load-demo").addEventListener("click",async()=>{
  if(state.busy)return;
  toggleBusy(true);
  setProject("dashboard-demo");
  announce("Loading 8 synthetic CI reports…");
  let created=0,replayed=0;
  try{
    for(const i of [7,4,0,1,2,6,3,5]){
      const params=new URLSearchParams({run_key:"build-"+(101+i),started_at:"2026-12-"+String(19+i)+"T10:00:00Z"});
      const {status}=await api(path("dashboard-demo")+"/runs?"+params,{method:"POST",headers:{"Content-Type":"application/xml"},body:sampleXml(i)});
      if(status===201)created++;else replayed++;
    }
    await refresh();
    announce(created+" sample reports imported · "+replayed+" already recorded");
  } catch(err) {announce("Sample load interrupted: "+err.message,true);await refresh();}
  finally {toggleBusy(false);}
});

const dialog=$("upload-dialog");
function closeDialog(){if(!$("submit-upload").disabled)dialog.close();}
$("open-upload").addEventListener("click",()=>{
  $("upload-form").reset();
  $("upload-project").textContent=state.project;
  const now=new Date(),local=new Date(now.getTime()-now.getTimezoneOffset()*60000);
  $("started-at").value=local.toISOString().slice(0,16);
  uploadNotice("");dialog.showModal();
});
$("close-upload").addEventListener("click",closeDialog);
$("cancel-upload").addEventListener("click",closeDialog);
dialog.addEventListener("cancel",(evt)=>{if($("submit-upload").disabled)evt.preventDefault();});
$("upload-form").addEventListener("submit",async evt=>{
  evt.preventDefault();
  const file=$("report-file").files[0];
  if(!file || file.size>2*1024*1024){uploadNotice("Choose a JUnit XML file no larger than 2 MiB.",true);return;}
  const runKey=$("run-key").value.trim(), date=new Date($("started-at").value);
  if(!validKey.test(runKey)||runKey.length>120||!Number.isFinite(date.getTime())){uploadNotice("Enter a valid run ID and start time.",true);return;}
  const project=state.project;
  $("submit-upload").disabled=true;uploadNotice("Uploading report…");
  try{
    const params=new URLSearchParams({run_key:runKey,started_at:date.toISOString()});
    const result=await api(path(project)+"/runs?"+params,{method:"POST",headers:{"Content-Type":"application/xml"},body:file});
    dialog.close();
    await refresh();
    announce(result.status===201 ? runKey+" imported · "+result.data.test_count+" test results" : runKey+" already recorded · no duplicates");
  } catch(err){uploadNotice(err.message,true);}
  finally{$("submit-upload").disabled=false;}
});

new ResizeObserver(()=>{if(state.trends.length)renderTrend();}).observe($("trend-chart"));
resetKpis();clearHistory();healthCheck();refresh();

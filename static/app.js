"use strict";
const $=id=>document.getElementById(id);
let report=null, cases=[], selectedCase=null;
const pretty=s=>s.replaceAll("_"," ");
const money=(n,c)=>n===null||n===undefined||!c?"—":new Intl.NumberFormat("en-US",{style:"currency",currency:c}).format(n/100);
function make(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e}
async function api(path,options={}){
  const response=await fetch(path,{...options,headers:{"Content-Type":"application/json",...options.headers},credentials:"same-origin"});
  const data=await response.json();
  if(!response.ok)throw new Error(typeof data.detail==="string"?data.detail:"Request failed ("+response.status+")");
  return data;
}
function status(el,text,error=false){el.textContent=text;el.classList.toggle("error",error)}
function renderReport(){
  const {counts,totals,results}=report;
  $("count").textContent=counts.references;$("matched").textContent=counts.matched;$("unmatched").textContent=counts.exceptions;
  const pct=counts.references?100*counts.matched/counts.references:0;
  $("rate").textContent=pct.toFixed(1)+"%";$("matchbar").value=pct;
  $("totals").replaceChildren(...Object.entries(totals).map(([currency,row])=>{
    const tr=make("tr");[currency,money(row.expected_minor,currency),money(row.actual_minor,currency),money(row.variance_minor,currency)].forEach((v,i)=>tr.append(make("td",v,i===3&&row.variance_minor!==0?"variance":"amount")));return tr;
  }));
  renderRows();$("export").disabled=false;
}
function renderRows(){
  if(!report)return;
  const mode=$("filter").value, q=$("search").value.trim().toUpperCase();
  const rows=report.results.filter(r=>(mode==="all"||r.status===mode)&&r.reference.includes(q));
  $("results").replaceChildren(...rows.map(r=>{
    const tr=make("tr");const fields=[r.reference,r.ledger_currency&&r.settlement_currency&&r.ledger_currency!==r.settlement_currency?r.ledger_currency+" / "+r.settlement_currency:r.currency??"—",money(r.expected_minor,r.ledger_currency),money(r.actual_minor,r.settlement_currency),money(r.difference_minor,r.currency)];
    fields.forEach((x,i)=>tr.append(make("td",x,i===4&&r.difference_minor!==null&&r.difference_minor!==0?"variance":i>=2?"amount":"")));
    const cell=make("td");cell.append(make("span",r.status==="matched"?"Matched":"Exception","label "+(r.status==="matched"?"good":"warn")));
    if(r.reasons.length)cell.append(make("span",r.reasons.map(pretty).join(" · "),"reason"));
    tr.append(cell);return tr;
  }));
  if(!rows.length){const tr=make("tr"),td=make("td","No records match the current filters.","empty");td.colSpan=6;tr.append(td);$("results").append(tr)}
  $("result-count").textContent=rows.length+" of "+report.counts.references+" references";
}
async function run(){
  const button=$("run");button.disabled=true;status($("report-status"),"Reconciling the selected batch…");
  try{
    const batch=await api("/api/sample/"+$("scenario").value);
    report=await api("/api/reconcile",{method:"POST",body:JSON.stringify(batch)});
    renderReport();status($("report-status"),`Reconciled ${report.counts.ledger_rows} ledger rows against ${report.counts.settlement_rows} settlement rows. Fictional data only.`);
  }catch(e){status($("report-status"),e.message,true)}finally{button.disabled=false}
}
function exportResults(){
  if(!report)return;
  const cols=["reference","ledger_currency","settlement_currency","expected_minor","actual_minor","difference_minor","status","reasons"];
  const values=report.results.map(row=>cols.map(k=>'"'+String(row[k]??"").replaceAll('"','""')+'"').join(","));
  const blob=new Blob([[cols.join(","),...values].join("\n")],{type:"text/csv"});
  const link=make("a");link.href=URL.createObjectURL(blob);link.download="ledgerbridge-reconciliation.csv";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
async function workspace(){
  $("workspace").disabled=true;status($("case-notice"),"Opening isolated workspace…");
  try{const data=await api("/api/workspace",{method:"POST"});cases=data.cases;renderCases();status($("case-notice"),"Workspace active for one hour. Case actions are recorded in the server-side audit history.")}
  catch(e){status($("case-notice"),e.message,true)}finally{$("workspace").disabled=false}
}
function renderCases(){
  $("cases").replaceChildren(...cases.map(c=>{
    const wrap=make("article",undefined,"case-card");wrap.append(make("h3",c.id+" · "+c.reference),make("span",pretty(c.status),"label "+(c.status==="closed"?"good":"warn")),make("p",pretty(c.reason)),make("strong",money(c.amount_minor,"USD")),make("p","Illustrative deadline: "+c.deadline),make("p","Evidence checklist"));
    const checks=[];
    c.required.forEach(item=>{const label=make("label");const input=make("input");input.type="checkbox";input.checked=c.evidence.includes(item);input.disabled=c.status!=="investigating";checks.push([item,input]);label.append(input,document.createTextNode(pretty(item)));wrap.append(label)});
    const actions=make("div",undefined,"case-actions");
    const transitions={open:["start","Start review"],investigating:["review","Mark ready"],ready:["close","Close demo case"]};
    if(transitions[c.status]){
      const [action,label]=transitions[c.status], btn=make("button",label);btn.addEventListener("click",async()=>{
        btn.disabled=true;
        try{const evidence=checks.filter(([,input])=>input.checked).map(([k])=>k);
          await api("/api/cases/"+c.id+"/transition",{method:"POST",body:JSON.stringify({expected_version:c.version,action,evidence})});
          cases=(await api("/api/cases")).cases;renderCases();status($("case-notice"),c.id+" updated successfully.");if(selectedCase===c.id)await loadAudit(c.id)
        }catch(e){status($("case-notice"),e.message,true);btn.disabled=false}
      });actions.append(btn)
    }
    const auditBtn=make("button","Audit history","secondary");auditBtn.addEventListener("click",()=>loadAudit(c.id));actions.append(auditBtn);wrap.append(actions);return wrap;
  }))
}
async function loadAudit(id){
  selectedCase=id;
  try{const data=await api("/api/cases/"+id+"/audit");
    const box=$("audit");box.hidden=false;box.replaceChildren(make("h3",id+" · Audit history"),make("p",data.integrity_valid?"Event hash chain verified":"Event integrity check failed",data.integrity_valid?"":"error"));
    const ol=make("ol");data.events.forEach(event=>{const li=make("li",event.at+" · "+pretty(event.action)+" → "+pretty(event.status)+" · ");li.append(make("code",event.hash));ol.append(li)});box.append(ol);
  }catch(e){status($("case-notice"),e.message,true)}
}
$("run").addEventListener("click",run);$("filter").addEventListener("change",renderRows);$("search").addEventListener("input",renderRows);$("export").addEventListener("click",exportResults);$("workspace").addEventListener("click",workspace);
run();

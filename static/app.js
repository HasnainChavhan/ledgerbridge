"use strict";
const $=id=>document.getElementById(id);
let report=null, selectedCase=null, sourceBatch=null;
const pretty=s=>s.replaceAll("_"," ");
const money=(n,c)=>n===null||n===undefined||!c?"—":new Intl.NumberFormat("en-US",{style:"currency",currency:c}).format(n/100);
function make(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e}
async function api(path,options={}){
  const response=await fetch(path,{...options,headers:{"Content-Type":"application/json",...options.headers},credentials:"same-origin"});
  const data=await response.json();
  if(!response.ok){
    const error=new Error(typeof data.detail==="string"?data.detail:"Request failed ("+response.status+")");
    if(response.status===409)error.currentCase=data.current_case;
    throw error;
  }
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
    const tr = make("tr");
    // Preserve ledger / settlement order for a pair. Duplicates can span more currencies.
    const currencyLabel = r.ledger_currency && r.settlement_currency && r.ledger_currency !== r.settlement_currency
      ? r.ledger_currency + " / " + r.settlement_currency
      : Object.keys(r.variance_by_currency).join(" / ");
    const fields = [currencyLabel, money(r.expected_minor, r.ledger_currency),
                    money(r.actual_minor, r.settlement_currency), money(r.difference_minor, r.currency)];
    const refCell = make("td");
    const inspect = make("button", r.reference, "reference-link");
    inspect.addEventListener("click", () => showReference(r));
    refCell.append(inspect);
    tr.append(refCell);
    fields.forEach((x,i)=>tr.append(make("td",x,i===3&&r.difference_minor?"variance":i>=1?"amount":"")));
    const cell=make("td");cell.append(make("span",r.status==="matched"?"Matched":"Exception","label "+(r.status==="matched"?"good":"warn")));
    if(r.reasons.length)cell.append(make("span",r.reasons.map(pretty).join(" · "),"reason"));
    tr.append(cell);return tr;
  }));
  if(!rows.length){const tr=make("tr"),td=make("td","No records match the current filters.","empty");td.colSpan=6;tr.append(td);$("results").append(tr)}
  $("result-count").textContent=rows.length+" of "+report.counts.references+" references";
}
const guidance = {
  duplicate_ledger_reference: "Check the ledger entry IDs before attributing a payment.",
  duplicate_settlement_reference: "Compare settlement row IDs to the processor report. Check for a repeated posting.",
  missing_ledger: "Trace the settlement to an internal posting or a different ledger batch.",
  missing_settlement: "Check the next settlement file and the processor cutoff time.",
  currency_mismatch: "Check the original currency on each side. No exchange rate is assumed.",
  settlement_arithmetic: "Recalculate processor net as gross minus fees and compare it to the reported net.",
  fee_mismatch: "Compare the processor fee with the fee recorded in the ledger.",
  gross_mismatch: "Check the signed amount and transaction type on the original posting.",
  net_mismatch: "Confirm the net credited after fees."
};

function showReference(row) {
  const box = $("breakdown");
  $("detail-heading").textContent = row.reference + " · " + pretty(row.status);
  const group = make("div", undefined, "impact");
  for (const [currency, amount] of Object.entries(row.variance_by_currency)) {
    const summary = make("div");
    summary.append(make("small", currency + " variance contribution"),
                   make("strong", money(amount, currency)));
    group.append(summary);
  }
  box.replaceChildren(group, make("p", "Settlement net less ledger net, including all rows for this reference. Each currency is calculated separately."));
  const scroll = make("div", undefined, "table-scroll");
  const table = make("table");
  const header = make("tr");
  for (const label of ["Source", "Row ID", "Currency", "Gross", "Fee", "Net"]) {
    header.append(make("th", label));
  }
  table.append(header);
  for (const source of ["ledger", "settlement"]) {
    for (const item of sourceBatch[source].filter(x => x.reference === row.reference)) {
      const gross = source === "ledger"
        ? (item.kind === "charge" ? item.amount_minor : -item.amount_minor)
        : item.gross_minor;
      const net = source === "ledger" ? gross - item.fee_minor : item.net_minor;
      const tr = make("tr");
      const amounts = [gross, item.fee_minor, net].map(n => money(n, item.currency));
      for (const value of [source, item.row_id, item.currency, ...amounts]) tr.append(make("td", value));
      table.append(tr);
    }
  }
  scroll.append(table);
  box.append(scroll);
  if (row.reasons.length) {
    box.append(make("h3", "Investigation checklist"));
    const list = make("ul");
    for (const code of row.reasons) list.append(make("li", guidance[code] || pretty(code)));
    box.append(list);
  }
  $("detail").showModal();
}
$("dismiss").addEventListener("click", () => $("detail").close());

async function run(){
  const button=$("run");button.disabled=true;$("scenario").disabled=true;status($("report-status"),"Reconciling the selected batch…");
  try{
    const batch=await api("/api/sample/"+$("scenario").value);
    report=await api("/api/reconcile",{method:"POST",body:JSON.stringify(batch)});
    sourceBatch = batch;
    $("filter").value="exception";$("search").value="";
    renderReport();status($("report-status"),`Reconciled ${report.counts.ledger_rows} ledger rows against ${report.counts.settlement_rows} settlement rows. Fictional data only.`);
  }catch(e){status($("report-status"),e.message,true)}finally{button.disabled=false;$("scenario").disabled=false}
}
function exportResults(){
  if(!report)return;
  const cols=["reference","ledger_currency","settlement_currency","expected_minor","actual_minor","difference_minor","status","reasons","ledger_rows","settlement_rows","variance_by_currency"];
  const values=report.results.map(row=>cols.map(k=>'"'+String(k==="variance_by_currency"?JSON.stringify(row[k]):row[k]??"").replaceAll('"','""')+'"').join(","));
  const blob=new Blob([[cols.join(","),...values].join("\n")],{type:"text/csv"});
  const link=make("a");link.href=URL.createObjectURL(blob);link.download="ledgerbridge-reconciliation.csv";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
async function workspace(){
  $("workspace").disabled=true;status($("case-notice"),"Opening isolated workspace…");
  try{const data=await api("/api/workspace",{method:"POST"});$("cases").replaceChildren(...data.cases.map(caseCard));status($("case-notice"),"Workspace active for one hour. Case actions are recorded in the server-side audit history.")}
  catch(e){status($("case-notice"),e.message,true)}finally{$("workspace").disabled=false}
}
function caseCard(c){
  const wrap=make("article",undefined,"case-card");wrap.append(make("h3",c.id+" · "+c.reference),make("span",pretty(c.status),"label "+(c.status==="closed"?"good":"warn")),make("p",pretty(c.reason)),make("strong",money(c.amount_minor,"USD")),make("p","Illustrative deadline: "+c.deadline),make("p","Evidence checklist"));
  const checks=[];
  c.required.forEach(item=>{const label=make("label");const input=make("input");input.type="checkbox";input.checked=c.evidence.includes(item);input.disabled=c.status!=="investigating";checks.push([item,input]);label.append(input,document.createTextNode(pretty(item)));wrap.append(label)});
  const actions=make("div",undefined,"case-actions");
  const transitions={open:["start","Start review"],investigating:["review","Mark ready"],ready:["close","Close demo case"]};
  if(transitions[c.status]){
    const [action,label]=transitions[c.status], btn=make("button",label);
    btn.addEventListener("click",async()=>{
      btn.disabled=true;
      const evidence=checks.filter(([,input])=>input.checked).map(([k])=>k);
      let current, stale=false;
      try{
        current=await api("/api/cases/"+c.id+"/transition",{
          method:"POST",body:JSON.stringify({expected_version:c.version,action,evidence})
        });
      }catch(e){
        if(e.currentCase?.id!==c.id){
          status($("case-notice"),e.message,true);
          btn.disabled=false;
          return;
        }
        current=e.currentCase;
        stale=true;
      }
      // Keep unsaved checklists on other cards and never replay a stale action.
      if(!wrap.isConnected)return;
      wrap.replaceWith(caseCard(current));
      status($("case-notice"),stale
        ? c.id+" changed elsewhere. The case has been refreshed. Your action was not applied."
        : c.id+" updated successfully.",stale);
      if(selectedCase===c.id)await loadAudit(c.id);
    });
    actions.append(btn);
  }
  const auditBtn=make("button","Audit history","secondary");auditBtn.addEventListener("click",()=>loadAudit(c.id));actions.append(auditBtn);wrap.append(actions);return wrap;
}

let auditRequest=0;
async function loadAudit(id){
  selectedCase=id;
  const request=++auditRequest;
  try{
    const data=await api("/api/cases/"+id+"/audit");
    // A slower response must not replace a newer case history.
    if(request!==auditRequest)return;
    const box=$("audit");box.hidden=false;box.replaceChildren(make("h3",id+" · Audit history"),make("p",data.integrity_valid?"Event hash chain verified":"Event integrity check failed",data.integrity_valid?"":"error"));
    const ol=make("ol");data.events.forEach(event=>{const li=make("li",event.at+" · "+pretty(event.action)+" → "+pretty(event.status)+" · ");li.append(make("code",event.hash));ol.append(li)});box.append(ol);
  }catch(e){if(request===auditRequest)status($("case-notice"),e.message,true)}
}
$("run").addEventListener("click",run);$("filter").addEventListener("change",renderRows);$("search").addEventListener("input",renderRows);$("export").addEventListener("click",exportResults);$("workspace").addEventListener("click",workspace);
run();

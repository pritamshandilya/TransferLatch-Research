const $ = id => document.getElementById(id)
const paths = {
  valid:'M12 2 3 6v5q0 7 9 11 9-4 9-11V6z M8 12l3 3 5-6',
  app:'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2z M2 9h20M6 6.5h.1M9 6.5h.1M12 12v3m0 2h.1',
  forged:'M12 2 3 6v5q0 7 9 11 9-4 9-11V6z M9 9l6 6m0-6-6 6',
  tamper:'M14 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M2 20q1-7 10-5M13 21l1-4 6-6 3 3-6 6z',
  duplicate:'M9 9h12v12H9zM15 6V3H3v12h3',
  expired:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
  conflict:'M7 4v5q0 3 5 5t5 6M17 4v5q0 3-5 5t-5 6M3 8l4-4 4 4M13 8l4-4 4 4',
  lock:'M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3M12 14v3',
  play:'M6 4l13 8-13 8z',
  again:'M3 11a9 9 0 1 1 2 7M3 4v7h7',
  check:'M5 12l5 5 9-10', cross:'M6 6l12 12M6 18 18 6',
  arrow:'M4 12h16m-6-6 6 6-6 6', ledger:'M3 9l9-6 9 6zM5 12v6m5-6v6m4-6v6m5-6v6M3 21h18',
  chevron:'M9 6l6 6-6 6'
}
const icon = name => '<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="'+paths[name]+'"/></svg>'
const recorded = !!data.traces
const money = n => new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'}).format(n/100)
const date = t => new Date(t*1000).toISOString().replace('T',' ').replace('.000Z',' UTC')
Object.assign(data.cases, data.signals)
const cases = Object.keys(data.cases)
$('policy').onchange=()=>show(current)
let current, busy = false, latest
$('mode').className = recorded ? 'recorded' : 'live'
$('mode').innerHTML = (recorded ? icon('play')+'Recorded replay' : '<i></i>Live simulation')
document.querySelector('.safe').insertAdjacentHTML('afterbegin',icon('lock'))
$('total').textContent = cases.length
$('choices').innerHTML = cases.map(k=>'<button data-case="'+k+'">'+icon(paths[k]?k:'lock')+'<span>'+data.cases[k][0]+'</span>'+icon('chevron')+'</button>').join('')
$('picker').innerHTML=cases.map(k=>'<option value="'+k+'">'+data.cases[k][0]+'</option>').join('')
$('picker').onchange=()=>show($('picker').value)
function view(id){
  for(const section of document.querySelectorAll('section')) section.hidden = section.id !== id
  for(const button of document.querySelectorAll('nav button')) button.setAttribute('aria-pressed',button.dataset.view===id)
  window.scrollTo(0,0)
}
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>view(b.dataset.view))
$('guide').onclick=()=>view('flow')
document.querySelectorAll('[data-case]').forEach(b=>b.onclick=()=>{
  if(busy)return
  if($('lab').hidden)view('lab')
  show(b.dataset.case)
})
$('run').onclick=()=>show(current,true)
$('expand').onclick=()=>{
  const open=!!document.querySelector('details:not([open])')
  document.querySelectorAll('details').forEach(d=>d.open=open)
}
$('steps').addEventListener('toggle',()=>{
  $('expand').textContent=document.querySelector('details:not([open])')?'Expand all':'Collapse all'
},true)
const descriptions={
  admitted:'The authority authorised this payment and account pair.',
  absent:'The application skipped independent authorisation.',
  pending:'The first approval was recorded. A second is required.',
  settled:'Both approvals matched the authorised payment.',
  duplicate:'This transaction was already recorded. No second debit.',
  conflict:'Signed instructions disagree. This ID cannot settle.',
  rejected:'The service refused this submission.'
}
function step(s){
  if(s.signal){
    const failed=s.verification==='failed'
    s.desc='Synthetic · '+(s.required?'Required':'Advisory')+' · '+s.issuer
    s.status=failed?'Invalid':s.signal
    s.style=failed||s.signal!=='pass'?'bad':'good'
    s.symbol=s.style==='bad'?'cross':'check'
    s.extra={'Transaction digest':s.digest}
  }
  const good=['admitted','pending','settled'].includes(s.result)
  const neutral=s.result==='duplicate'
  const status={admitted:'Verified',pending:'Accepted',settled:'Verified',duplicate:'Ignored',conflict:'On hold',absent:'Missing',rejected:'Rejected'}[s.result]
  const fields={
    'Service result':s.result,
    'Signature check':s.verification,
    'Beneficiary':s.beneficiary,'Submitted amount':s.amount && money(s.amount),
    'Issued':s.issued && date(s.issued),'Expires':s.expires && date(s.expires),
    'Event ID':s.event,'Challenge':s.challenge,'Ed25519 signature':s.signature,'Event signature':s.envelope,
    ...s.extra
  }
  const desc=s.result==='rejected'?({
    forged:s.event?'No authorised instruction exists for this payment.':'The admission signature failed verification.',
    app:'No authorised instruction exists for this payment.',
    expired:'The signature is valid, but its approval window has closed.',
    tamper:'The signed details no longer match the submitted recipient.'
  }[current]||descriptions.rejected):descriptions[s.result]
  return `<details class="${s.style||(neutral?'neutral':good?'good':'bad')}">
    <summary><b class="dot">${icon(s.symbol||(neutral?'duplicate':good?'check':'cross'))}</b>
    <span class="explain"><strong>${s.role}${s.event?' approval':''}</strong><small>${s.desc||desc}</small></span>
    <span class="pill">${s.status||status}</span>${icon('chevron')}</summary>
    <dl>${Object.entries(fields).filter(([,v])=>v!==undefined).map(([k,v])=>'<dt>'+k+'</dt><dd>'+v+'</dd>').join('')}</dl></details>`
}
function render(t){
  const p=t.payment, ok=t.count===1 && t.reconciled, duplicate=t.steps.some(s=>s.result==='duplicate')
  const outcome=t.count&&!ok?'Review required':ok?(duplicate?'Duplicate blocked':'Payment settled'):t.held?'Payment on hold':'Payment blocked'
  $('hero').className=ok?'':t.held?'hold':'blocked'
  $('outcome').textContent=outcome
  $('mark').setAttribute('d',ok?'M190 98l18 17 35-41':t.held?'M205 78v36M227 78v36':'M197 76l38 38M197 114l38-38')
  $('payment').innerHTML=`<div><label>Payer</label>${p.payer}</div>${icon('arrow')}<div><label>Beneficiary</label>${p.beneficiary}</div><div><label>Instructed amount</label>${money(p.amount_minor)}</div><div><label>Ledger entries</label>${t.count}</div>`
  const ledger={role:'Settlement ledger',style:t.count&&!ok?'bad':ok?'good':'neutral',symbol:'ledger',
    desc:t.count?money(t.posted)+' posted. '+(ok?'Required signatures reconciled.':'Reconciliation failed.'):'No debit recorded.'+(t.held?' A new transaction ID is required.':''),
    status:t.count?t.count+' posted':'No debit',extra:{'Transaction ID':p.transaction_id,'Recorded amount':money(t.posted),'Conflict hold':t.held?'Yes':'No','Historical reconciliation':t.reconciled===null?'No settlement':ok?'Passed':'Failed'}}
  $('steps').innerHTML=[...t.steps,ledger].map(step).join('')
  $('stamp').textContent=(recorded?'Recorded · Read-only':'Live simulation')+' · Policy '+t.policy+' · '+t.timestamp.replace('T',' ')+' · '+p.transaction_id
}
async function show(k,animate=false){
  if(busy)return
  busy=true
  current=k
  const signal=!!data.signals[k]
  const mode=$('policy').value
  $('profiles').hidden=!signal
  $('policy').disabled=true
  $('picker').value=k
  $('picker').disabled=true
  document.querySelectorAll('[data-case]').forEach(b=>{b.setAttribute('aria-pressed',b.dataset.case===k);b.disabled=true})
  $('label').textContent='Scenario '+String(cases.indexOf(k)+1).padStart(2,'0')+'   /   '+data.cases[k][0]
  $('story').textContent=data.cases[k][1]
  $('outcome').textContent=recorded?'Loading trace…':'Verifying payment…'
  $('run').disabled=true
  $('run').textContent=recorded?'Loading…':'Running…'
  $('expand').textContent='Expand all'
  $('mark').setAttribute('d','')
  for(const id of ['steps','payment','stamp'])$(id).textContent=''
  try{
    if(recorded) latest=signal?data.profiles[mode][k]:data.traces[k]
    else{
      const r=await fetch('/run/'+(signal?mode+'/':'')+k,{method:'POST',headers:{'X-Lab':'synthetic'}})
      if(!r.ok)throw Error()
      latest=await r.json()
    }
    render(latest)
    if(animate&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
      const nodes=[...document.querySelectorAll('details')]
      nodes.forEach((el,i)=>el.animate([{opacity:0,transform:'translateY(6px)'},{opacity:1,transform:'none'}],{duration:300,delay:i*240,fill:'backwards'}))
    }
  }catch{
    $('outcome').textContent='Trace unavailable'
    $('story').textContent=recorded?'Reopen the original replay file.':'Check that the local service is running, then retry.'
  }finally{
    $('run').innerHTML=recorded?icon('play')+'Replay trace':icon('again')+'Run again'
    $('policy').disabled=false
    $('picker').disabled=false
    $('run').disabled=busy=false
    document.querySelectorAll('[data-case]').forEach(b=>b.disabled=false)
  }
}
$('diagram').innerHTML=[
  ['app','Payment app','Requests a payment. It cannot post a debit.'],
  ['lock','Admission authority','Signs the exact amount, recipient and expiry for a one-use challenge.'],
  ['valid','Maker & checker','Two distinct people sign matching instructions with separate keys.'],
  ['lock','Independent checks','Trusted providers sign specific decisions. Required checks must pass, while advisory signals inform review.'],
  ['ledger','Settlement service','Checks the evidence and records each authorised payment once.']
].map(([ic,title,text],i)=>`<div class="panel note">${icon(ic)}<label>Step 0${i+1}</label><h2>${title}</h2><p>${text}</p></div>`).join('')
const reports=data.reports.sort((a,b)=>a.size-b.size||b.transport.localeCompare(a.transport))
const sum=key=>reports.reduce((n,r)=>n+r[key],0)
$('metrics').innerHTML=[['Instructions',sum('size').toLocaleString('en-US')],['Unauthorised settlements',sum('unauthorised_settlements')],['Duplicate settlements',sum('duplicate_settlements')],['Recoveries',sum('recovered')+' / '+sum('recoveries')]].map(([title,n])=>`<div class="panel note"><label>${title}</label><h2>${n}</h2></div>`).join('')
const peak=Math.max(...reports.map(r=>r.transactions_per_second))
$('reports').innerHTML=reports.map(r=>`<div class="report"><strong>${r.transport==='memory'?'In-memory':'Kafka'} · ${r.size.toLocaleString('en-US')}</strong><div class="track"><div class="${r.transport}" style="width:${r.transactions_per_second*100/peak}%"></div></div><span>${r.transactions_per_second.toFixed(2)} /s</span><span>p95 · ${r.latency_ms.p95} ms</span></div>`).join('')
$('method').textContent=reports.length+' measured runs with seed '+reports[0].seed+' · '+reports[0].environment.cpu+'. Both the in-memory queue and local Apache Kafka broker used the same synthetic workload at each size. The lab itself uses local service messages.'
view('lab')
show('valid')

'use strict'
const el=id=>document.getElementById(id)
const query=new URLSearchParams(location.search)
const claim={nonce:query.get('nonce'),time:query.get('time')}
if(location.search)history.replaceState(null,'','/')
let info
let rulesLoaded=false
const ruleNames={rapid_descent:'Rapid descent',persistent_low_pose:'Prolonged low pose',lost_after_descent:'Tracking lost after a drop',bedside_stumble:'Possible bedside stumble (owner only)'}
async function loadRules(){
 const rules=await api('rules')
 el('choices').replaceChildren()
 for(const [key,label] of Object.entries(ruleNames)){
   const box=document.createElement('input'),field=document.createElement('input'),row=document.createElement('label')
   box.type='checkbox';box.checked=rules[key].push;box.id='push-'+key
   field.type='text';field.id='text-'+key;field.maxLength=140;field.required=true;field.value=rules[key].message;field.setAttribute('aria-label',label+' alert text')
   row.append(box,document.createTextNode(label));el('choices').append(row,field)
 }
 el('saveRules').disabled=false;rulesLoaded=true
}
async function api(path,body){
 const res=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
 if(!res.ok){
  if(res.status===401){el('login').hidden=false;el('dashboard').hidden=true;info=null;rulesLoaded=false;clearCameras()}
  throw Error(({400:'Check your input and retry.',401:'Sign in to continue.',403:'Access denied or link expired.',409:path==='room'?'Stop this camera before changing its map.':'A different phone is already paired.',429:'Wait ten seconds between tests.',502:'Ring access failed. Check the link and server.'})[res.status]||'Unable to complete request.')
 }
 return res.json()
}
function row(node,msg){const a=document.createElement('article');a.textContent=msg;node.append(a)}
async function status(){
 const s=await api('status')
 info=s
 if(!rulesLoaded)await loadRules()
 el('login').hidden=true;el('dashboard').hidden=false
 el('claim').hidden=!claim.nonce
 el('linked').textContent=!s.configured?'Waiting for private Ring app credentials.':s.linked?'Ring account linked.':'Waiting for Ring authorization.'
 el('refresh').disabled=!s.linked
 el('cameraLimit').textContent=s.max_cameras
 if(!s.linked)clearCameras()
 el('stop').disabled=!s.selected_count
 const recent=s.feeds.filter(f=>f.last_analyzed_s!=null&&f.last_analyzed_s<=2&&f.status!=='stopped'&&f.status!=='recovering detector').length
 el('coverage').textContent=s.selected_count?recent+' of '+s.selected_count+' selected cameras analyzed a frame in the last 2 seconds.':'No cameras selected.'
 el('recovery').textContent=s.recovery||''
 el('issues').replaceChildren()
 for(const f of s.feeds){
   const notes=[]
   if(f.status==='recovering detector')notes.push('Restarting analysis')
   if(f.last_analyzed_s==null||f.last_analyzed_s>2)notes.push(f.last_analyzed_s==null?'Waiting for first analysis':'Last analysis '+f.last_analyzed_s+' seconds ago')
   if(f.quality_warning)notes.push(f.quality_warning)
   if(f.dispatch_failures)notes.push(f.dispatch_failures+' alert dispatch errors since start')
   if(f.bedside)notes.push('Bedside check '+(!f.bedside.ready?'starting or recovering':s.bedside_alerts?'active · owner alerts':'active · observation only')+' · '+f.bedside.processed+' frames analyzed · '+f.bedside.flags+' flags · '+f.bedside.errors+' errors')
   if(notes.length)row(el('issues'),f.name+' · '+notes.join(' · '))
 }
 if(s.feeds.some(f=>!f.mapped))row(el('issues'),'Room maps incomplete. Lying on a bed or sofa may trigger an alert.')
 el('family').hidden=!s.family?.contacts?.length
 if(!el('family').hidden)el('familyState').textContent=(s.family.enabled?'Calls enabled':'Contacts saved · Calls off')+(s.family.enabled?' · '+s.family.status:'')
 el('tg').hidden=!s.telegram
 if(s.telegram)el('tgStatus').textContent=(s.telegram.online?'Connected':'Connecting or offline')+' · '+s.telegram.status
 el('paired').textContent=s.phone?'One browser paired':'No browser paired'
 el('delivery').textContent=s.delivery
 el('test').disabled=el('unpair').disabled=!s.phone
 el('pair').disabled=s.phone
 el('rate').hidden=!s.feeds.length
 for(const control of el('cameras').querySelectorAll('.camera')) {
   const mapped=s.mapped.includes(control.querySelector('input[type=checkbox]').value)
   const furniture=s.furniture_only?.includes(control.querySelector('input[type=checkbox]').value)
   control.querySelector('small').textContent=furniture?'Furniture only · floor unrestricted':mapped?'Room map saved':'No room map'
   control.querySelector('button').hidden=!mapped
 }
 el('feeds').replaceChildren()
 for(const f of s.feeds)row(el('feeds'),f.name+' · '+f.status+' · '+(f.mapped?'mapped':'unmapped')+' · '+(f.analysis_hz==null?'measuring rate':f.analysis_hz+' analyses/s over 10 s')+' · '+f.processed+' frames analyzed · '+f.skipped+' skipped · '+f.sessions+' sessions · longest frame gap '+f.max_gap_s+' s · longest analysis gap '+f.max_analysis_gap_s+' s · '+f.model+' model · last analysis '+(f.last_analyzed_s==null?'pending':f.last_analyzed_s+' s ago'))
 el('events').replaceChildren()
 if(!s.events.length)el('events').textContent='No flags yet.'
 for(const e of s.events)row(el('events'),new Date(e.at*1000).toLocaleString()+' · '+e.name+' · '+e.reason.replaceAll('_',' '))
}
function report(e){
 el('notice').textContent=e.message
 if(info){
   el('coverage').textContent=el('feeds').textContent='Camera status unknown. Waiting for an update.'
   el('issues').replaceChildren()
   el('tgStatus').textContent='Status unknown'
 }
}
function on(id,fn,event='click'){
 el(id).addEventListener(event,async e=>{
 e.preventDefault();el('notice').textContent=''
 try{await fn();await status()}catch(e){report(e)}
 })
}
on('rules',async()=>{
 const rules={}
 for(const key of Object.keys(ruleNames))rules[key]={push:el('push-'+key).checked,message:el('text-'+key).value}
 await api('rules',rules);el('notice').textContent='Alert settings saved.'
},'submit')
on('sign',async()=>{await api('login',{key:el('key').value});el('key').value=''},'submit')
on('link',async()=>{const r=await api('claim',claim);claim.nonce=null;clearCameras();el('notice').textContent='Linked '+r.account})
on('refresh',async()=>{
 const devs=await api('devices')
 clearCameras()
 for(const [id,name] of Object.entries(devs)){
  const box=document.createElement('input'),label=document.createElement('label')
  box.type='checkbox';box.value=id;box.onchange=updateSelection
  const panel=document.createElement('div'),state=document.createElement('small')
  const file=document.createElement('input'),clear=document.createElement('button')
  panel.className='camera'
  file.type='file';file.accept='.json,application/json';file.setAttribute('aria-label','Room map for '+name)
  clear.textContent='Remove map';clear.className='secondary';clear.hidden=true
  async function update(room){
   file.disabled=clear.disabled=true
   try {
    await api('room',{device:id,room})
    el('notice').textContent=(room?'Saved map for ':'Removed map for ')+name
    await status()
   } catch(err){el('notice').textContent=err.message}
   finally{file.disabled=clear.disabled=false;file.value=''}
  }
  file.onchange=async()=>{
   const chosen=file.files[0];if(!chosen)return
   try{
    if(chosen.size>32000)throw Error()
    const data=JSON.parse(await chosen.text())
    if(!data?.floor?.length&&!data?.support?.length)throw Error()
    const areas=list=>list.map(poly=>poly.map(([x,y])=>{
     if(!Number.isFinite(x)||!Number.isFinite(y))throw Error()
     return [x,y]
    }))
    if(info.mapped.includes(id)&&!confirm('Replace the room map for '+name+'?')){file.value='';return}
    await update({floor:areas(data.floor||[]),support:areas(data.support||[])})
   }catch{el('notice').textContent='Choose a valid room map JSON file.';file.value=''}
  }
  clear.onclick=()=>{if(confirm('Remove the room map for '+name+'?'))update(null)}
  label.append(box,document.createTextNode(name));panel.append(label,state,file,clear);el('cameras').append(panel)
 }
 if(!Object.keys(devs).length)el('cameras').textContent='No shared devices found.'
})
function clearCameras(){el('cameras').replaceChildren();el('start').disabled=true}
function selected(){return [...document.querySelectorAll('#cameras input:checked')].map(b=>b.value)}
function updateSelection(){
 const count=selected().length
 el('start').disabled=count===0||count>info.max_cameras
 for(const box of el('cameras').querySelectorAll('input[type=checkbox]')){
  box.disabled=!box.checked&&count>=info.max_cameras
 }
}
on('start',()=>api('start',{devices:selected()}))
on('stop',()=>api('stop',{}))
on('test',async()=>{el('notice').textContent=(await api('test',{})).message})
on('unpair',async()=>{await api('unpair',{});if('serviceWorker' in navigator){const sub=await (await navigator.serviceWorker.ready).pushManager.getSubscription();if(sub)await sub.unsubscribe()}})
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(report)
on('pair',async()=>{
 if(!('PushManager' in window)||!('Notification' in window))throw Error('Open this app from your iPhone Home Screen to enable push.')
 if(await Notification.requestPermission()!=='granted')throw Error('Notifications were not enabled.')
 const reg=await navigator.serviceWorker.ready
 const key=Uint8Array.from(atob(info.push_key.replaceAll('-','+').replaceAll('_','/')+'='),c=>c.charCodeAt(0))
 const sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key})
 await api('phone',sub.toJSON())
})
status().catch(e=>{if(!e.message.startsWith('Sign in'))report(e)})
setInterval(()=>{if(info)status().catch(report)},5000)

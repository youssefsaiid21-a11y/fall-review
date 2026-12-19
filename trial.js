'use strict'
const $=id=>document.getElementById(id)
let info,registration,pending=false
const messages={
 authorized:['One last step','Tap below and allow notifications when your iPhone asks.'],
 paired:['Ready to test','Tap below, then lock your iPhone. Look for a notification marked TEST.'],
 scheduled:['Lock your iPhone now','The test will be sent in eight seconds.'],
 sending:['Sending your test','Waiting for Apple’s push service.'],
 accepted:['Test sent','Waiting for the iPhone to confirm that it posted the notification.'],
 posted:['Your iPhone posted the test','Check that you saw and heard it. You can remove the Alert test icon now.'],
 unconfirmed:['No confirmation yet','Check your connection, notification settings and Focus. You can try again.'],
 expired:['Subscription expired','This phone needs a fresh subscription. Start a new trial.'],
 failed:['The test could not be sent','Check your connection and try again in 30 seconds.']
}
async function api(path,data){
 const r=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 if(!r.ok)throw Error(({400:'Use your iPhone to pair.',401:'Pair this iPhone first.',403:'Check the pairing code.',409:'This test is already paired.',410:'The code has been used or expired.',429:'Wait 30 seconds before retrying. Up to four tests are available.'})[r.status]||'Test unavailable. Check the temporary link.')
 return r.json()
}
function report(e){$('error').textContent=e.message}
async function refresh(){
 info=await api('/test/status')
 $('login').hidden=true;$('actions').hidden=false
 const [title,body]=messages[info.phase]
 $('title').textContent=title;$('message').textContent=body
 $('enable').hidden=info.paired
 $('send').hidden=!['paired','unconfirmed','failed'].includes(info.phase)
 if(info.phase==='posted')$('error').textContent=''
}
function action(id,event,fn){
 $(id).addEventListener(event,async e=>{
  e.preventDefault();if(pending)return
  pending=true;$('error').textContent=''
  try{await fn();await refresh()}catch(e){report(e)}finally{pending=false}
 })
}
action('form','submit',async()=>{await api('/pair',{code:$('code').value});$('code').value=''})
action('enable','click',async()=>{
 if(await Notification.requestPermission()!=='granted')throw Error('Allow notifications for Alert test in iPhone Settings.')
 const reg=await registration
 const key=Uint8Array.from(atob(info.key.replaceAll('-','+').replaceAll('_','/')+'='),c=>c.charCodeAt(0))
 const sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key})
 await api('/test/subscribe',sub.toJSON())
})
action('send','click',()=>api('/test/send',{}))
if(navigator.standalone||matchMedia('(display-mode: standalone)').matches){
 $('install').hidden=true
 if(!('serviceWorker' in navigator)||!('Notification' in window)||!('PushManager' in window)){
  $('error').textContent='This test needs an iPhone with iOS 16.4 or later and Web Push support.'
 }else{
  registration=navigator.serviceWorker.register('/sw.js').then(()=>navigator.serviceWorker.ready)
  registration.then(()=>refresh().catch(()=>{$('login').hidden=false})).catch(report)
  const tick=()=>{if(info&&!pending&&info.phase!=='posted'&&!document.hidden)refresh().catch(report)}
  setInterval(tick,2500);document.addEventListener('visibilitychange',tick)
 }
}

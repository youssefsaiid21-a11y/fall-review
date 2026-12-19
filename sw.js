self.addEventListener('push',event=>{
 const data=event.data.json()
 event.waitUntil((async()=>{
   await self.registration.showNotification('Fall review',{body:data.body,tag:data.id,icon:'/icon.svg'})
   if(data.receipt)await fetch('/phone/receipt',{method:'POST',credentials:'omit',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:data.receipt})})
 })())
})
self.addEventListener('notificationclick',event=>{
 event.notification.close()
 event.waitUntil(self.clients.openWindow('/'))
})

'use strict';
// No fetch interception, caching, or access to trading endpoints.
self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('notificationclick',event=>{
 event.notification.close();
 event.waitUntil((async()=>{
  if(event.action==='markets'&&Date.now()<event.notification.data?.end*1000){
   return self.clients.openWindow('https://www.coinbase.com/predictions/crypto/15%20min');
  }
  const windows=await self.clients.matchAll({type:'window',includeUncontrolled:true});
  const existing=windows.find(client=>new URL(client.url).pathname==='/guide');
  if(existing)return existing.focus();
  return self.clients.openWindow('/guide');
 })());
});

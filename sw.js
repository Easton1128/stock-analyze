// 只做一件事：接住手机“分享到风控终端”的文件，存在本机，交给页面识别。不缓存页面，打开的总是最新版。
self.addEventListener('install', function(){ self.skipWaiting(); });
self.addEventListener('activate', function(e){ e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function(e){
  var url = new URL(e.request.url);
  if(e.request.method!=='POST' || !/\/share$/.test(url.pathname)) return;
  e.respondWith((async function(){
    var go = new URL('./?shared=1', self.registration.scope).href;
    try{
      var form = await e.request.formData(), box = await caches.open('share-inbox'), n = 0;
      for(var k of await box.keys()) await box.delete(k);
      for(var f of form.getAll('files')) if(f && f.size) await box.put('./share-inbox/'+(n++)+'?name='+encodeURIComponent(f.name||''), new Response(f));
      var text = form.get('text'); if(!n && text) await box.put('./share-inbox/0?name=text', new Response(text));
    }catch(err){ go += '&failed=1'; }
    return Response.redirect(go, 303);
  })());
});

"use strict";
// Adapter for the preserved frontend contract. No filesystem access in JavaScript.
(() => {
  const listeners=new Set(),base=new URL('.',location.href);let after=0,stopped=false,key='',keyHeader='X-AstroArchive-Key',bootstrapExpired=false;
  const viewerNavigation = new Set(['function.image', 'image.open', 'viewer.neighbor', 'viewer.close']);
  let pollTimer, polling = false, pollAgain = false;
  async function connect(){
    let delay=1000;
    while(!stopped){
      const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),10000);
      try{
        let x;
        try{const response=await fetch(new URL('api/hello',base),{signal:controller.signal});if(!response.ok)throw Error('Локалната връзка не е достъпна.');x=await response.json();}
        finally{clearTimeout(timeout);}
        if(typeof x.key!=='string'||!x.key)throw Error('Невалиден отговор от програмата.');
        key=x.key;after=Math.max(0,Number(x.eventSequence)||0);if(x.app!=='Astro Archive')keyHeader='X-PhotoSorter-Key';if(bootstrapExpired)location.reload();return x;
      }catch(error){
        if(stopped)throw error;
        window.dispatchEvent(new CustomEvent('astroarchive-python-offline',{detail:error.message}));
        await new Promise(resolve=>setTimeout(resolve,delay));delay=Math.min(15000,delay*2);
      }
    }
    throw Error('Локалната връзка е спряна.');
  }
  const ready=connect();
  const emit=data=>{for(const listener of listeners){try{listener({data});}catch(error){console.error(error);}}};
  window.chrome=window.chrome||{};
  window.chrome.webview={addEventListener(type,listener){if(type==='message')listeners.add(listener);},removeEventListener(type,listener){listeners.delete(listener);},postMessage(message){
    // Do not queue commands while hello is unavailable: the caller's timeout
    // could expire before reconnect and a late mutation would surprise users.
    if(!key){
      if(message.method==='app.bootstrap'){
        // Bootstrap is a read-only startup call; expire it before the UI's
        // 60s deadline and reload only the never-initialized page on recovery.
        let expired=false;const timer=setTimeout(()=>{expired=true;bootstrapExpired=true;emit({type:'response',id:message.id,ok:false,error:'Връзката още не е готова.'});},50000);
        ready.then(()=>{clearTimeout(timer);if(!expired)window.chrome.webview.postMessage(message);}).catch(error=>{clearTimeout(timer);if(!expired)emit({type:'response',id:message.id,ok:false,error:error.message});});return;
      }
      emit({type:'response',id:message.id,ok:false,error:'Връзката още не е готова. Опитай отново.'});return;
    }
    ready.then(()=>fetch(new URL('api/rpc',base),{method:'POST',headers:{'Content-Type':'application/json',[keyHeader]:key},body:JSON.stringify(message)})).then(r=>r.json()).then(result=>{
      // Beta 1.3 UI: a command the running Python part does not know means it is older than this screen.
      if(result&&result.ok===false&&/^Непозната команда: /.test(result.error||''))result.error=stale();
      emit(result);
      if (viewerNavigation.has(message.method)) poll();
      if(message.method==='ui.storage')window.dispatchEvent(new Event('astroarchive-python-settings'));
    }).catch(error=>emit({type:'response',id:message.id,ok:false,error:error.message}));
  }};
  async function poll(){
    if(stopped)return;
    if(polling){pollAgain=true;return;}
    clearTimeout(pollTimer);
    polling=true;
    try{await ready;const response=await fetch(new URL('api/events?after='+after,base));if(response.ok){const data=await response.json();for(const event of data.events){after=Math.max(after,event.sequence);emit(event);window.dispatchEvent(new CustomEvent('astroarchive-python-event',{detail:event}));}}}
    catch(error){window.dispatchEvent(new CustomEvent('astroarchive-python-offline',{detail:error.message}));}
    finally {
      polling=false;
      pollTimer=setTimeout(poll,pollAgain ? 0 : 700);
      pollAgain=false;
    }
  }
  function stale(){const t=window.AstroArchiveI18n?.t?.('app.staleBackend');return t&&t!=='app.staleBackend'?t:'Програмата е обновена. Затвори я и я пусни отново, за да работят новите функции.';}
  poll();window.addEventListener('beforeunload',()=>{stopped=true;});
  // Beta 1.3 UI: closing the window tells the Python part; it stops when no window comes back and nothing runs.
  window.addEventListener('pagehide',()=>{if(key)fetch(new URL('api/bye',base),{method:'POST',keepalive:true,headers:{[keyHeader]:key}}).catch(()=>{});});
  window.AstroArchivePython={call:(method,params={},source)=>window.AstroArchiveFunctions.call(method,params,source),
    async task(method,params={},progress){const started=await this.call(method,params);if(!started?.taskId)return started;
      for(;;){const snapshot=await this.call('python.task',{id:started.taskId});progress?.(snapshot);
        if(snapshot.state==='completed')return snapshot.result;if(snapshot.state==='blocked')throw Error(snapshot.problem||'Задачата е спряна.');if(snapshot.state==='cancelled')throw Error('Задачата е отменена.');await new Promise(resolve=>setTimeout(resolve,500));}},
    // Beta 1.3 UI: one dropped file goes to the program, which keeps it until it is imported.
    async upload(session,name,file){await ready;const response=await fetch(new URL('api/upload?session='+session+'&name='+encodeURIComponent(name),base),{method:'POST',headers:{[keyHeader]:key},body:file});const result=await response.json();if(!response.ok)throw Error(result.error||'Файлът не беше приет.');return result;},
    image:(id,source,nearby)=>window.AstroArchiveFunctions.call('function.image',{id,...(nearby && {nearby})},source),
    navigate:section=>window.AstroArchiveFunctions.navigate(section)};
})();

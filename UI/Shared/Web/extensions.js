"use strict";
// Fixed declarative controls. Plugin code never becomes HTML or JavaScript here.
(() => {
  const U=window.AstroArchiveFunctions,{$,node}=U;
  const {t,pluginText}=window.AstroArchiveI18n;
  const labels=new WeakMap();
  function localized(tag,key,className){
    const element=node(tag,t(key),className);element.dataset.i18n=key;return element;
  }
  function pluginLabel(tag,render,className){
    const element=node(tag,render(),className);
    element.dataset.pluginCopy='true';
    labels.set(element,render);
    return element;
  }
  const active={analysis:null,preparation:null},mounts=new Map(),values=new Map(),publishedDefaults=new Map(),clientValues=new Map();
  let plugins=[],api,loaded=false,viewerContext=null,viewerHost=null;
  const key=(p,c)=>p.id+':'+c.id;
  const approved=slot=>plugins.filter(p=>p.enabled&&p.available&&p.uiAllowed).flatMap(p=>(p.contributions||[]).filter(c=>c.slot===slot&&(!c.clients||c.clients.includes(window.AstroArchiveRemote?'remote':'desktop'))).map(c=>({p,c}))).sort((a,b)=>(a.c.order||0)-(b.c.order||0));
  const color=name=>getComputedStyle(document.documentElement).getPropertyValue('--'+name).trim();
  // Named core anchors. Dynamic anchors (e.g. archive.location) register through
  // AstroArchiveExtensions.anchor(). Without an approved plugin nothing is added.
  const ANCHORS={'header.actions':'#settings-open','archive.heading':'#page-archive .page-heading','archive.actions':'#page-archive .archive-actions','archive.layout':'#page-archive .archive-layout','archive.sidebar':'#page-archive .archive-sidebar','archive.navigation':'#archive-roots','archive.summary':'#folder-summary','archive.toolbar':'#page-archive .content-toolbar','archive.empty':'#empty','archive.footer':'#page-archive .table-footer','analysis.heading':'#page-analysis .page-heading','preparation.heading':'#page-preparation .page-heading','viewer.sidebar':'#v-sidebar','settings.appearance':'#settings-panel-appearance'};
  const THEME_COLORS=['background','surface','surface-raised','surface-hover','border','text','muted','accent','accent-surface','on-accent','success','warning','error','error-surface'],THEME_SIZES={radius:[0,32],space:[2,24],'font-size':[10,22]};
  const anchorContexts=new WeakMap(),anchorHosts=new Map(),hostTargets=new WeakMap(),containerContexts=new WeakMap();
  let appTheme=null;
  function layout(){
    if(!$('header-extensions')&&document.querySelector('.header-disk-copy')){const host=node('div');host.id='header-extensions';host.hidden=true;document.querySelector('.header-disk-copy').append(host);}
    for(const slot of ['analysis','preparation']){
      const base=$(slot+'-content');
      if(!$(slot+'-extension-tabs')){const menu=node('nav',null,'function-segmented extension-tabs');menu.id=slot+'-extension-tabs';menu.hidden=true;base.before(menu);}
      if(!$(slot+'-extensions')){const host=node('div');host.id=slot+'-extensions';host.hidden=true;base.after(host);}
    }
    if(!$('archive-extensions')){const host=node('div');host.id='archive-extensions';$('page-archive').append(host);}
    if(!$('preparation-activity')){const host=node('section',null,'preparation-activity');host.id='preparation-activity';const core=$('w-history-area');if(core)host.append(core);const plugins=node('div');plugins.id='preparation-plugin-activity';host.append(plugins);$('page-preparation').append(host);}
    if(!$('extension-permission-notice')){
      const notice=node('div',null,'extension-notice');notice.id='extension-permission-notice';notice.hidden=true;notice.append(node('span'));
      const button=localized('button','plugins.reviewPermissions','quiet-button');button.onclick=()=>window.AstroArchivePreferences.open('plugins');notice.append(button);$('main').prepend(notice);
    }
  }
  function fields(p,c){const id=key(p,c);if(!values.has(id))values.set(id,new Map());return values.get(id);}
  function readValues(p,c){return Object.fromEntries(fields(p,c));}
  const actionQueues=new Map(),saveTimers=new Map(),returnTasks=new Set();
  async function returnToPicker(){await window.AstroArchivePreparation?.newSelection?.();select('preparation',null,false);}
  async function leavePreparation(p,c){for(const[id,pending]of [...saveTimers])if(id.startsWith(key(p,c)+':')){clearTimeout(pending.timer);pending.flush();}await actionQueues.get(p.id);await returnToPicker();}
  function finishNavigation(tasks){for(const task of tasks||[])if(returnTasks.has(task.id)&&task.state!=='running'){returnTasks.delete(task.id);if(task.state==='completed')returnToPicker().catch(error=>U.error('preparation',error));}}
  async function runActions(p,c,response,sourceSelection){
    const actions=Array.isArray(response?.uiActions)?response.uiActions.slice(0,16):[];
    for(const item of actions){
      if(!item||typeof item!=='object')continue;
      if(item.type==='message'&&typeof item.text==='string')window.dispatchEvent(new CustomEvent('astroarchive-plugin-message',{detail:{plugin:p.id,message:item.text}}));
      else if(item.type==='copy'&&typeof item.text==='string')await navigator.clipboard.writeText(item.text);
      else if(item.type==='navigate'&&['archive','plans','analysis','preparation'].includes(item.route))window.AstroArchivePython.navigate(item.route);
      else if(item.type==='open-archive'&&typeof item.archiveId==='string'){window.AstroArchiveArchiveView.navigate(item.archiveId,typeof item.relativePath==='string'?item.relativePath:'');window.AstroArchivePython.navigate('archive');}
      else if(item.type==='open-settings'&&!window.AstroArchiveRemote)window.AstroArchivePreferences.open(item.tab);
      else if(item.type==='open-contribution'){
        const target=['analysis','preparation'].map(slot=>({slot,item:approved(slot).find(x=>x.p.id===p.id&&x.c.id===item.contributionId)})).find(x=>x.item);
        if(!target)throw Error('Непознато поле на добавката: '+item.contributionId);
        select(target.slot,key(target.item.p,target.item.c));window.AstroArchivePython.navigate(target.slot);
      }else if(item.type==='refresh'&&item.target==='archive'){const current=window.AstroArchiveArchiveView.current();window.AstroArchiveArchiveView.navigate(current.archiveId,current.path);}
      else if(item.type==='refresh'&&item.target==='plugins'){const state=await U.call('plugin.ui.state');window.AstroArchiveExtensions.update(state.plugins);}
      else if(item.type==='choose-archive-source'&&!window.AstroArchiveRemote){
        // The user picks and confirms in the core dialog; the plugin never binds by itself.
        const schema=window.AstroArchiveArchiveSchema,archive={id:item.archiveId};
        if(!schema?.chooseShared||!schema.usesSharedSource(item.archiveId))throw Error('Този архив не приема споделен източник.');
        const apply=sourceSelection?.archiveId===item.archiveId?sourceSelection.apply:async source=>{
          const result=await U.call('archive.shared.bind',{archiveId:item.archiveId,sourceId:source.id});
          window.AstroArchiveCustomization?.locationsSaved(result.archives);
        };
        await schema.chooseShared(archive,apply,{confirm:true});
      }
    }
  }
  function action(p,c,e,row,itemId,context){
    const {applySharedSource,...scope}=context||selection(c.slot);
    // Selected catalog IDs are sent only to plugins allowed to read the archive.
    if(!(p.permissions||[]).some(x=>(x?.id||x)==='archive.read'))delete scope.ids;
    const parameters={pluginId:p.id,contributionId:c.id,element:e.id,values:readValues(p,c),row,itemId,context:scope};
    const perform=async()=>{try{
      const response=await U.call('plugin.ui.input',parameters);
      if(response?.returnToPreparation===true&&c.slot==='preparation'&&typeof response.taskId==='string'){returnTasks.add(response.taskId);U.call('activity.state').then(state=>finishNavigation(state.tasks)).catch(()=>{});}
      if(response?.openContribution){const target=approved('preparation').find(x=>x.p.id===p.id&&x.c.id===response.openContribution);if(!target)throw Error('Непознато поле за връщане.');select('preparation',key(target.p,target.c),false);window.AstroArchivePython.navigate('preparation');}
      if(response?.archiveSettings)window.AstroArchiveCustomization?.archiveUpdated(response.archiveSettings);
      if(response?.copyText)await navigator.clipboard.writeText(response.copyText);
      if(response?.navigation){window.AstroArchiveArchiveView.navigate(response.navigation.archiveId,response.navigation.relativePath);window.AstroArchivePython.navigate('archive');}
      if(response?.advanceViewer===true&&p.id==='ai-training'&&c.id==='rating'&&c.slot==='viewer-tools'&&viewerContext?.viewerId===parameters.context.viewerId)await window.AstroArchiveViewer?.next(parameters.context.viewerId);
      if(response?.message)window.dispatchEvent(new CustomEvent('astroarchive-plugin-message',{detail:{plugin:p.id,message:response.message}}));
      await runActions(p,c,response,applySharedSource?{archiveId:scope.archiveId,apply:applySharedSource}:null);
      return true;
    }catch(error){
      if((e.type==='checkbox'||e.presentation==='segments')&&e.command&&fields(p,c).get(e.id)===parameters.values[e.id]){
        fields(p,c).set(e.id,e.type==='checkbox'?!!e.value:e.value);
        for(const container of mounts.get(key(p,c))||[]){
          const input=[...container.querySelectorAll('[data-plugin-field]')].find(field=>field.dataset.pluginField===e.id);
          if(input)input.checked=!!e.value;
        }
      }
      U.modal(p.name,body=>body.append(node('p',error.message,'error-banner')));
      return false;
    }};
    const next=(actionQueues.get(p.id)||Promise.resolve()).then(perform);actionQueues.set(p.id,next.catch(()=>{}));return next;
  }
  function selection(slot){if(slot==='viewer-tools')return viewerContext||{};return (slot.startsWith('preparation')?window.AstroArchivePreparation:window.AstroArchiveAnalysis)?.selection?.(slot)||{};}
  function chart(plugin,element,host){
    const wrap=node('section',null,'extension-chart'),heading=node('strong',pluginText(plugin,element.label)||t('plugins.chart'));
    const canvas=node('canvas');canvas.setAttribute('role','img');canvas.setAttribute('aria-label',pluginText(plugin,element.label)||t('plugins.chartAlt'));
    const legend=node('div',null,'py-legend');wrap.append(heading,canvas,legend);host.append(wrap);
    const series=element.series||[],palette=[color('accent'),color('success'),color('warning'),color('error'),'#b69dff','#6ed5d1'];
    for(const [i,s]of series.entries()){const label=node('span',pluginText(plugin,s.name));label.style.color=s.color||palette[i%palette.length];legend.append(label);}
    let attached=false;const observer=new ResizeObserver(draw);observer.observe(canvas);
    function draw(){
      if(!canvas.isConnected){if(attached)observer.disconnect();return;}attached=true;
      const w=canvas.getBoundingClientRect().width;if(!w)return;const h=330,ratio=devicePixelRatio||1;canvas.width=w*ratio;canvas.height=h*ratio;const ctx=canvas.getContext('2d');ctx.scale(ratio,ratio);
      const m={l:62,r:24,t:20,b:52},pw=w-m.l-m.r,ph=h-m.t-m.b;let xmin=Infinity,xmax=-Infinity,ymin=Infinity,ymax=-Infinity;
      for(const s of series)for(const p of s.points){xmin=Math.min(xmin,p.x);xmax=Math.max(xmax,p.x);ymin=Math.min(ymin,p.y);ymax=Math.max(ymax,p.y);}
      if(!Number.isFinite(xmin)){ctx.fillStyle=color('muted');ctx.fillText(t('plugins.noChartData'),20,45);return;}
      if(element.chartType==='bar'){ymin=Math.min(0,ymin);xmin-=.5;xmax+=.5;}if(xmin===xmax){xmin-=.5;xmax+=.5;}if(ymin===ymax){ymin-=.5;ymax+=.5;}
      const px=x=>m.l+(x-xmin)/(xmax-xmin)*pw,py=y=>m.t+ph-(y-ymin)/(ymax-ymin)*ph;
      ctx.font='12px Segoe UI';ctx.strokeStyle=color('border');ctx.fillStyle=color('muted');
      for(let i=0;i<=4;i++){const x=m.l+pw*i/4,y=m.t+ph*i/4;ctx.beginPath();ctx.moveTo(x,m.t);ctx.lineTo(x,m.t+ph);ctx.moveTo(m.l,y);ctx.lineTo(m.l+pw,y);ctx.stroke();ctx.fillText(U.number(xmin+(xmax-xmin)*i/4,1),x-12,h-29);ctx.fillText(U.number(ymax-(ymax-ymin)*i/4,2),2,y+4);}
      ctx.fillText(pluginText(plugin,element.xLabel)||'',m.l+pw/2,h-6);ctx.fillText(pluginText(plugin,element.yLabel)||'',m.l,13);
      ctx.save();ctx.beginPath();ctx.rect(m.l,m.t,pw,ph);ctx.clip();
      for(const [i,s]of series.entries()){
        ctx.strokeStyle=ctx.fillStyle=s.color||palette[i%palette.length];ctx.lineWidth=2;ctx.beginPath();
        s.points.forEach((p,j)=>{const x=px(p.x),y=py(p.y);if(element.chartType==='bar'){const width=Math.min(36,pw/Math.max(2,s.points.length*2));ctx.fillRect(x-width/2,y,width,py(0)-y);}else if(element.chartType==='scatter'){ctx.moveTo(x+4,y);ctx.arc(x,y,4,0,Math.PI*2);}else j?ctx.lineTo(x,y):ctx.moveTo(x,y);});
        element.chartType==='scatter'?ctx.fill():ctx.stroke();
      }ctx.restore();
    }
    draw();
  }
  function renderSegments(p,c,e,box,old,context){
    const group=old||node('div',null,'function-segmented extension-segments');
    box.append(group);
    group.dataset.segmentField=e.id;
    group.setAttribute('role','group');
    group.setAttribute('aria-label',pluginText(p,e.label)||e.id);
    const previous=new Map([...group.querySelectorAll('button')].map(button=>[button.value,button]));
    const saved=fields(p,c);
    if(e.command||!saved.has(e.id))saved.set(e.id,e.value??e.options?.[0]?.value??'');
    for(const [index,choice] of (e.options||[]).entries()){
      const button=previous.get(choice.value)||node('button');
      previous.delete(choice.value);
      button.type='button';button.value=choice.value;
      const label=pluginText(p,choice.label);
      if(button.textContent!==label)button.textContent=label;
      button.setAttribute('aria-pressed',String(button.value===saved.get(e.id)));
      button.disabled=!!e.disabled;
      button.dataset.unavailable=String(!!e.disabled);
      button.onclick=async()=>{
        if(group.dataset.pending||button.getAttribute('aria-pressed')==='true')return;
        const previousValue=saved.get(e.id);
        const select=value=>{
          saved.set(e.id,value);
          for(const tab of group.querySelectorAll('button'))tab.setAttribute('aria-pressed',String(tab.value===value));
        };
        select(button.value);
        if(!e.command)return;
        group.dataset.pending='true';
        try{if(!await action(p,c,e,undefined,undefined,context))select(previousValue);}
        finally{delete group.dataset.pending;}
      };
      if(group.querySelectorAll('button')[index]!==button)group.insertBefore(button,group.querySelectorAll('button')[index]||null);
    }
    for(const button of previous.values())button.remove();
  }
  function controls(p,c,elements,host,imageNodes,segmentNodes,context){
    const saved=fields(p,c);
    if(!publishedDefaults.has(key(p,c)))publishedDefaults.set(key(p,c),new Map());const previous=publishedDefaults.get(key(p,c));
    for(const declared of elements){
      const e={...declared,...clientValues.get(key(p,c))?.get(declared.id)};
      const display=value=>pluginText(p,value);
      if(e.visible===false)continue;const box=node('div',null,'extension-control');box.dataset.element=e.id;if(e.span===2)box.classList.add('extension-span');
      if(e.type==='group'){box.classList.add('extension-group');box.append(node('h3',display(e.label)||''));const grid=node('div',null,'extension-grid');box.append(grid);controls(p,c,e.children||[],grid,imageNodes,segmentNodes,context);}
      else if(e.type==='text')box.append(node('p',display(e.value??e.label??''),'extension-tone-'+(e.tone||'normal')));
      else if(e.type==='metric'){box.classList.add('extension-metric');box.dataset.tone=e.tone||'normal';box.append(node('small',display(e.label)),node('strong',String(display(e.value??'—'))+(e.unit?' '+display(e.unit):''),'extension-tone-'+(e.tone||'normal')));}
      else if(e.type==='button'){
        const button=node('button',display(e.label)||t('plugins.run'),e.tone==='primary'?'primary-button':'quiet-button');button.disabled=!!e.disabled;button.dataset.unavailable=String(!!e.disabled);
        button.onclick=async()=>{for(const[id,pending]of [...saveTimers])if(id.startsWith(key(p,c)+':')){clearTimeout(pending.timer);pending.flush();}button.disabled=true;try{await action(p,c,e,undefined,undefined,context);}finally{if(button.isConnected)button.disabled=!!e.disabled;button.dataset.unavailable=String(!!e.disabled);}};box.append(button);
      }else if(e.type==='select'&&e.presentation==='segments'){
        host.append(box);
        renderSegments(p,c,e,box,segmentNodes.get(e.id),context);
      }else if(['input','textarea','number','checkbox','select'].includes(e.type)){
        const published=JSON.stringify(e.value);if(previous.has(e.id)&&previous.get(e.id)!==published)saved.delete(e.id);previous.set(e.id,published);
        const label=node('label',null,e.type==='checkbox'?'checkbox-field':'function-field');const input=node(e.type==='select'?'select':e.type==='textarea'?'textarea':'input');input.dataset.pluginField=e.id;input.setAttribute('aria-label',display(e.label)||e.id);input.disabled=!!e.disabled;input.dataset.unavailable=String(!!e.disabled);
        if(e.type==='select')for(const choice of e.options||[]){const option=node('option',display(choice.label));option.value=choice.value;input.append(option);}
        else if(e.type==='textarea'){input.rows=9;input.className='extension-multiline';}else input.type=e.type==='input'?'text':e.type;
        if(e.placeholder)input.placeholder=display(e.placeholder);
        for(const property of ['min','max','step','maxLength'])if(e[property]!=null)input[property]=e[property];
        const value=saved.has(e.id)?saved.get(e.id):e.value??(e.type==='checkbox'?false:e.type==='number'?Math.max(e.min??-Infinity,Math.min(e.max??Infinity,0)):e.type==='select'?e.options?.[0]?.value??'':'');
        if(e.type==='checkbox')input.checked=!!value;else input.value=String(value);
        const capture=()=>saved.set(e.id,e.type==='checkbox'?input.checked:e.type==='number'?input.valueAsNumber:input.value);
        const timerKey=key(p,c)+':'+e.id;capture();input.oninput=()=>{capture();if(e.command&&['input','textarea','number'].includes(e.type)){clearTimeout(saveTimers.get(timerKey)?.timer);if(e.type!=='number'||Number.isFinite(input.valueAsNumber)){const flush=()=>{saveTimers.delete(timerKey);action(p,c,e,undefined,undefined,context);};saveTimers.set(timerKey,{timer:setTimeout(flush,400),flush});}}};input.onchange=()=>{clearTimeout(saveTimers.get(timerKey)?.timer);saveTimers.delete(timerKey);capture();if(e.command)action(p,c,e,undefined,undefined,context);};
        if(e.type==='checkbox')label.append(input,node('span',display(e.label)));else label.append(node('span',display(e.label)),input);box.append(label);
      }else if(e.type==='list'){
        box.classList.add('extension-span');if(e.label)box.append(node('h3',display(e.label)));const list=node('ul',null,'extension-list');box.append(list);
        for(const item of e.items||[]){const row=node('li',null,'extension-list-item'),copy=node('div',null,'extension-list-copy');row.dataset.itemId=item.id;copy.append(node('strong',display(item.label)||item.id));if(item.description)copy.append(node('small',display(item.description)));row.append(copy);
          if(item.status)row.append(node('span',display(item.status),'extension-list-status extension-tone-'+(item.tone||'normal')));
          if(e.command){const button=node('button',display(e.actionLabel)||t('plugins.run'),'quiet-button');button.disabled=!!e.disabled||!!item.disabled;button.dataset.unavailable=String(button.disabled);button.setAttribute('aria-label',(display(e.actionLabel)||t('plugins.run'))+' · '+(display(item.label)||item.id));button.onclick=async()=>{button.disabled=true;try{await action(p,c,e,undefined,item.id,context);}finally{if(button.isConnected)button.disabled=!!e.disabled||!!item.disabled;}};row.append(button);}list.append(row);}
        if(!e.items?.length)list.append(node('li',t('plugins.emptyList'),'settings-note'));
      }else if(e.type==='table'){
        box.classList.add('extension-span');box.append(node('h3',display(e.label)||''));const table=node('div');box.append(table);
        U.table(table,e.columns.map(column=>({title:display(column.label),value:row=>column.format==='number'?U.number(row[column.key]):column.format==='exposure'?U.time(row[column.key]):row[column.key]})),e.rows,e.command?row=>action(p,c,e,e.rows.indexOf(row),undefined,context):undefined);
      }else if(e.type==='console'){box.classList.add('extension-span');box.append(node('h3',display(e.label)||t('plugins.console')),node('pre',e.value||'','extension-console'));
      }else if(e.type==='image'){box.classList.add('extension-span');const src=e.assetId?'plugin-image/'+encodeURIComponent(p.id)+'/'+e.assetId:e.value,old=imageNodes.get(e.id),img=old?.getAttribute('src')===src?old:node('img');if(img.getAttribute('src')!==src)img.src=src;img.dataset.uiImage=e.id;img.loading='lazy';img.decoding='async';img.alt=display(e.label)||t('plugins.result');img.className='extension-result-image';box.append(img);
      }else if(e.type==='chart'){box.classList.add('extension-span');chart(p,e,box);}
      if(e.help)box.append(node('small',display(e.help),'settings-note'));if(!box.parentNode)host.append(box);
    }
  }
  function mount(container,p,c){
    const id=key(p,c);if(!mounts.has(id))mounts.set(id,new Set());mounts.get(id).add(container);renderDocument(container,p,c);
  }
  function renderDocument(container,p,c){
    const imageNodes=new Map([...container.querySelectorAll('[data-ui-image]')].map(img=>[img.dataset.uiImage,img]));
    const segmentNodes=new Map([...container.querySelectorAll('[data-segment-field]')].map(group=>[group.dataset.segmentField,group]));
    const focusedSegment=container.contains(document.activeElement)&&document.activeElement.closest('[data-segment-field]')?document.activeElement:null;
    const known=new Set();const visit=items=>{for(const e of items){if(e.type==='group')visit(e.children||[]);else if(['input','textarea','number','select','checkbox'].includes(e.type))known.add(e.id);}};visit(c.elements||[]);
    for(const id of fields(p,c).keys())if(!known.has(id))fields(p,c).delete(id);
    const focused=container.contains(document.activeElement)?document.activeElement.dataset.pluginField:null;const offsets=new Map([...container.querySelectorAll('.extension-console,[data-element]')].map(e=>[e.dataset.element||'console',e.scrollTop]));
    container.replaceChildren();
    const anchored=c.slot==='anchor',presentation=anchored?(c.presentation||'bare'):'panel';
    if(presentation==='panel'){const title=node('header',null,'extension-heading');if(p.logoDataUrl){const logo=node('img');logo.src=p.logoDataUrl;logo.alt='';logo.className='extension-logo';title.append(logo);}title.append(node('span',pluginText(p,p.name)+' · '+t('plugins.badge'),'eyebrow'),node('h2',pluginText(p,c.title)));if(c.description)title.append(node('p',pluginText(p,c.description),'settings-note'));container.append(title);}
    const grid=node('div',null,(presentation==='inline'?'extension-inline':'extension-grid')+(c.layout==='workbench'?' extension-workbench':''));container.append(grid);controls(p,c,c.elements||[],grid,imageNodes,segmentNodes,containerContexts.get(container));if(focusedSegment?.isConnected)focusedSegment.focus({preventScroll:true});for(const e of container.querySelectorAll('.extension-console,[data-element]'))e.scrollTop=offsets.get(e.dataset.element||'console')||0;if(focused){const input=[...container.querySelectorAll('[data-plugin-field]')].find(e=>e.dataset.pluginField===focused);input?.focus({preventScroll:true});}
    // Anchored blocks stay invisible until the plugin publishes content, so the
    // core look is unchanged while a plugin loads or has nothing to show.
    if(anchored){container.hidden=!c.elements?.length;const target=hostTargets.get(container);if(target)syncReplace(target);}
    else if(!c.elements?.length)grid.append(node('p',t('plugins.noDocument'),'settings-note'));
    if(container.parentElement?.id==='w-plugin-options')window.AstroArchivePreparation?.pluginStage?.(stageOf(c));
  }
  function syncReplace(target){target.classList.toggle('plugin-replacing',(anchorHosts.get(target)||[]).some(host=>host.isConnected&&host.dataset.anchorMode==='replace'&&!host.hidden));}
  function clearAnchor(target){for(const host of anchorHosts.get(target)||[])host.remove();anchorHosts.delete(target);target.classList.remove('plugin-replacing');}
  const matchingAnchors=(name,archiveId)=>approved('anchor').filter(({c})=>c.anchor===name&&(!c.archiveIds||c.archiveIds.includes(archiveId)));
  function renderAnchor(target,activate){
    clearAnchor(target);const name=target.dataset.pluginAnchor,hosts=[];let after=target,prepend=null;
    const {applySharedSource,...scope}=anchorContexts.get(target)||{};
    for(const{p,c}of matchingAnchors(name,scope.archiveId)){
      const mode=c.mode||'append',host=node('section',null,'plugin-anchor plugin-anchor-'+(c.presentation||'bare')+(c.presentation==='panel'?' panel declarative-plugin':''));
      host.dataset.pluginAnchorHost=key(p,c);host.dataset.anchorMode=mode;host.hidden=true;
      const context={...scope,anchor:name};containerContexts.set(host,{...context,applySharedSource});hostTargets.set(host,target);
      if(mode==='before')target.before(host);else if(mode==='after'){after.after(host);after=host;}
      else if(mode==='prepend'){if(prepend)prepend.after(host);else target.prepend(host);prepend=host;}else target.append(host);
      hosts.push(host);anchorHosts.set(target,hosts);mount(host,p,c);
      if(activate&&c.activate)U.call('plugin.ui.activate',{pluginId:p.id,contributionId:c.id,context}).then(response=>runActions(p,c,response,applySharedSource?{archiveId:scope.archiveId,apply:applySharedSource}:null)).catch(error=>console.warn(error.message));
    }
    if(!hosts.length)anchorHosts.delete(target);syncReplace(target);
  }
  function renderAnchors(root=document,activate=true){
    for(const target of [...anchorHosts.keys()])if(!target.isConnected)clearAnchor(target);
    for(const[name,selector]of Object.entries(ANCHORS)){const target=document.querySelector(selector);if(target)target.dataset.pluginAnchor=name;}
    const targets=[...root.querySelectorAll('[data-plugin-anchor]')];if(root!==document&&root.dataset?.pluginAnchor)targets.unshift(root);
    for(const target of targets)if(approved('anchor').some(x=>x.c.anchor===target.dataset.pluginAnchor)||anchorHosts.has(target))renderAnchor(target,activate);
  }
  function applyThemes(){
    const active=plugins.filter(p=>p.enabled&&p.available&&p.uiAllowed&&p.theme&&typeof p.theme==='object').sort((a,b)=>a.id.localeCompare(b.id));
    const declarations=theme=>Object.entries(theme?.tokens||{}).flatMap(([name,value])=>THEME_COLORS.includes(name)&&/^#[0-9a-f]{6}$/i.test(value)?[['--'+name,value]]:THEME_SIZES[name]&&Number.isInteger(value)&&value>=THEME_SIZES[name][0]&&value<=THEME_SIZES[name][1]?[['--'+name,value+'px']]:[]);
    // App-wide tokens live in one constructable sheet; removing the plugin drops
    // the sheet and the user's own appearance settings apply again unchanged.
    const global=active.filter(p=>p.theme.scope==='app').flatMap(p=>declarations(p.theme));
    if('adoptedStyleSheets' in document&&typeof CSSStyleSheet==='function'){
      try{if(!appTheme){appTheme=new CSSStyleSheet();document.adoptedStyleSheets=[...document.adoptedStyleSheets,appTheme];}appTheme.replaceSync(global.length?'html:root{'+global.map(([n,v])=>n+':'+v+' !important').join(';')+'}':'');}catch(error){console.warn(error.message);}
    }
    for(const[id,holders]of mounts){
      const plugin=active.find(p=>id.startsWith(p.id+':')&&p.theme.scope==='plugin'),values=plugin?declarations(plugin.theme):[];
      for(const holder of holders){for(const property of [...holder.style])if(property.startsWith('--'))holder.style.removeProperty(property);for(const[n,v]of values)holder.style.setProperty(n,v);}
    }
  }
  // Beta 1.3 UI: Preparation plugins show their settings in the right column of step 2, next to the other ways of working.
  const inlineHost=slot=>slot==='preparation'?$('w-plugin-options'):null;
  // A document that starts with a group "settings" is set up next to the other ways of working (step 2); any other document is the run itself (step 3).
  const stageOf=c=>{const first=(c.elements||[])[0];return !first||first.type==='group'&&first.id==='settings'?'settings':'run';};
  function selectInline(slot,id,notify){
    const host=inlineHost(slot);active[slot]=id;$(slot+'-content').hidden=false;$(slot+'-extensions').hidden=true;$(slot+'-extensions').replaceChildren();host.replaceChildren();
    for(const card of $('w-plugin-actions')?.querySelectorAll('[data-extension-key]')||[])card.setAttribute('aria-pressed',String(card.dataset.extensionKey===id));
    const current=approved(slot).find(x=>key(x.p,x.c)===id);
    if(current){const content=node('section',null,'declarative-plugin');host.append(content);mount(content,current.p,current.c);if(notify&&current.c.activate)U.call('plugin.ui.activate',{pluginId:current.p.id,contributionId:current.c.id,context:selection(slot)}).catch(error=>U.error(slot,error));}
    window.AstroArchivePreparation?.plugin?.(current?id:null);if(current)window.AstroArchivePreparation?.pluginStage?.(stageOf(current.c));
    if(notify)window.AstroArchiveSession?.changed('extensions');
  }
  // Leave an inline plugin without resetting the chosen data (pending field saves are sent first).
  async function deselect(slot){const current=approved(slot).find(x=>key(x.p,x.c)===active[slot]);if(current){for(const[id,pending]of [...saveTimers])if(id.startsWith(key(current.p,current.c)+':')){clearTimeout(pending.timer);pending.flush();}await actionQueues.get(current.p.id);}select(slot,null);}
  function select(slot,id,notify=true){
    if(inlineHost(slot))return selectInline(slot,id,notify);
    active[slot]=id;$(slot+'-content').hidden=!!id;const host=$(slot+'-extensions');host.hidden=!id;host.replaceChildren();
    for(const button of $(slot+'-extension-tabs').querySelectorAll('button'))button.setAttribute('aria-pressed',String((button.dataset.extensionKey||null)===id));
    const current=approved(slot).find(x=>key(x.p,x.c)===id);if(current){if(slot==='preparation'){const back=localized('button','plugins.backToPicker','flow-back');back.onclick=()=>leavePreparation(current.p,current.c).catch(error=>U.error(slot,error));host.append(back);}const content=node('section',null,'declarative-plugin');host.append(content);mount(content,current.p,current.c);if(notify&&current.c.activate)U.call('plugin.ui.activate',{pluginId:current.p.id,contributionId:current.c.id,context:selection(slot)}).catch(error=>U.error(slot,error));}
    if(!id)window.AstroArchiveFunctions.show(slot).then(()=>window.AstroArchiveSession?.activate(slot)).catch(error=>U.error(slot,error));
    if(notify)window.AstroArchiveSession?.changed('extensions');
  }
  function renderActivities(){const activity=$('preparation-plugin-activity');activity.replaceChildren();for(const{p,c}of approved('preparation-activity')){if(!c.elements?.length)continue;const section=node('section',null,'panel declarative-plugin');activity.append(section);mount(section,p,c);}}
  function render(){
    layout();
    renderHeader();
    for(const slot of ['analysis','preparation']){
      const menu=$(slot+'-extension-tabs'),entries=approved(slot);menu.replaceChildren();menu.hidden=slot==='preparation'||!entries.length;
      const base=localized('button',slot==='analysis'?'plugins.coreAnalysis':'plugins.corePreparation');base.onclick=()=>select(slot,null);menu.append(base);
      for(const {p,c}of entries){const button=pluginLabel('button',()=>pluginText(p,c.title));button.dataset.extensionKey=key(p,c);button.onclick=()=>select(slot,key(p,c));menu.append(button);}
      const actionHost=$(slot==='analysis'?'q-plugin-actions':'w-plugin-actions');
      if(actionHost){actionHost.replaceChildren();actionHost.hidden=!entries.length;for(const{p,c}of entries){const button=node('button',null,'flow-card');button.dataset.extensionKey=key(p,c);button.setAttribute('aria-pressed',String(active[slot]===key(p,c)));button.append(localized('span','plugins.badge','extension-plugin-badge'));if(p.logoDataUrl){const img=node('img');img.src=p.logoDataUrl;img.alt='';img.className='extension-card-logo';button.append(img);}button.append(pluginLabel('strong',()=>pluginText(p,c.title)),pluginLabel('small',()=>pluginText(p,p.name)+' · '+(pluginText(p,c.description)||t('plugins.single'))));button.onclick=()=>select(slot,key(p,c));actionHost.append(button);}}
      const selected=entries.some(x=>key(x.p,x.c)===active[slot])?active[slot]:null;
      if(selected)select(slot,selected,false);else if(inlineHost(slot)&&active[slot])select(slot,null,false);else{$(slot+'-content').hidden=false;$(slot+'-extensions').hidden=true;active[slot]=null;base.setAttribute('aria-pressed','true');}
    }
    renderActivities();
    const archive=$('archive-extensions');archive.replaceChildren();
    for(const{p,c}of approved('archive')){const section=node('section',null,'panel declarative-plugin');archive.append(section);mount(section,p,c);}
    const analysisTools=$('q-plugin-tools');if(analysisTools){analysisTools.replaceChildren();for(const{p,c}of approved('analysis-tools')){const section=node('section',null,'analysis-plugin-tool');analysisTools.append(section);mount(section,p,c);}analysisTools.hidden=!analysisTools.children.length;}
    const custom=$('custom-plugin-panels');if(custom){custom.replaceChildren();for(const{p,c}of approved('customization').filter(x=>!x.c.archiveKey)){const section=node('section',null,'declarative-plugin');custom.append(section);mount(section,p,c);}if(!custom.children.length)custom.append(localized('p','plugins.noCustomPanels','settings-note'));}
    renderPermissionNotice();
    renderAnchors(document,true);
    for(const[id,holders]of mounts){for(const holder of holders)if(!holder.isConnected)holders.delete(holder);if(!holders.size)mounts.delete(id);}
    applyThemes();
    for(const id of values.keys())if(!plugins.some(p=>p.enabled&&id.startsWith(p.id+':'))){values.delete(id);publishedDefaults.delete(id);}
    for(const id of clientValues.keys())if(!plugins.some(p=>p.enabled&&p.uiAllowed&&id.startsWith(p.id+':')))clientValues.delete(id);
    renderViewer(true);
    window.dispatchEvent(new Event('astroarchive-extensions-rendered'));
  }
  function renderPermissionNotice(){
    const pending=plugins.filter(p=>p.enabled&&!p.uiAllowed&&p.contributions?.length);
    const notice=$('extension-permission-notice');notice.hidden=!pending.length;
    notice.querySelector('span').textContent=t('plugins.requestNotice',{plugins:pending.map(p=>pluginText(p,p.name)).join(', ')});
  }
  function renderViewer(notify=false){
    if(!viewerHost?.isConnected)return;
    viewerHost.replaceChildren();
    for(const{p,c}of approved('viewer-tools')){
      const section=node('section',null,'viewer-plugin-tool');viewerHost.append(section);mount(section,p,c);
      if(notify&&c.activate&&viewerContext?.viewerId)U.call('plugin.ui.activate',{pluginId:p.id,contributionId:c.id,context:{...viewerContext}}).catch(error=>{
        // Beta 1.3 UI: a missing helper plugin is only worth a notice when it is installed but switched off.
        const needed=/PLUGINS\.md/.test(error.message)&&/[„“"«「]([a-z][a-z0-9_.-]{0,119})[“”"»」]/.exec(error.message)?.[1];
        const providers=needed?plugins.filter(x=>(x.capabilities||[]).some(entry=>entry.id===needed)):null;
        if(providers&&!providers.length){section.remove();return;}
        section.replaceChildren(node('p',providers?t('plugins.capabilityMissing',{capability:needed}):error.message,'settings-note'));
      });
    }
    const ratingPlugin=plugins.find(p=>p.id==='ai-training');
    if(loaded&&ratingPlugin&&!approved('viewer-tools').some(({p,c})=>p.id==='ai-training'&&c.id==='rating')){
      const plugin=ratingPlugin,section=node('section',null,'viewer-plugin-tool');
      section.append(localized('h3','plugins.manualRating'));
      const reason=!plugin?'plugins.ratingMissing':!plugin.enabled?'plugins.ratingDisabled':!plugin.uiAllowed?'plugins.ratingPermission':'plugins.ratingUnavailable';
      section.append(plugin?.problem?pluginLabel('p',()=>pluginText(plugin,plugin.problem),'extension-tone-warning'):localized('p',reason,'extension-tone-warning'));
      if(!window.AstroArchiveRemote){const button=localized('button','plugins.settingsLink','quiet-button');button.onclick=()=>window.AstroArchivePreferences.open('plugins');section.append(button);}
      viewerHost.append(section);
    }
    viewerHost.hidden=!viewerHost.children.length;
  }
  function renderHeader(){const host=$('header-extensions');if(!host)return;host.replaceChildren();for(const{p,c}of approved('header')){const section=node('section');section.dataset.plugin=p.id;section.dataset.contribution=c.id;controls(p,c,c.elements||[],section);host.append(section);}host.hidden=!host.children.length;}
  window.AstroArchiveSession.register('extensions',{read:()=>({...active}),write:async value=>{for(const slot of ['analysis','preparation']){const id=value[slot]||null;if(active[slot]===id)continue;if(id&&!approved(slot).some(x=>key(x.p,x.c)===id))continue;select(slot,id,false);}}});
  window.AstroArchiveExtensions={
    viewerReady(dialog,data){const changed=viewerContext?.viewerId!==data.id;viewerContext={ids:data.sourceId?[data.sourceId]:[],stage:'viewer',viewerId:data.id};viewerHost=dialog.querySelector('#v-plugin-tools');if(changed){renderViewer(true);renderAnchors(dialog,true);applyThemes();}},
    viewerClosed(){viewerContext=null;if(viewerHost)viewerHost.replaceChildren();viewerHost=null;},
    connect(bindings){api=bindings;},update(value){plugins=value||[];loaded=true;render();},
    toolsStatus(slot,pluginId=null){
      if(!loaded)return{reason:'loading'};
      const declared=plugins.filter(p=>(!pluginId||p.id===pluginId)&&p.contributions?.some(c=>c.slot===slot&&(!c.clients||c.clients.includes(window.AstroArchiveRemote?'remote':'desktop'))));
      if(approved(slot).some(({p})=>!pluginId||p.id===pluginId))return{reason:'ready'};
      const failed=declared.find(p=>p.problem);
      if(failed)return{reason:'error',message:failed.problem};
      if(declared.some(p=>p.enabled&&!p.uiAllowed))return{reason:'permission'};
      return{reason:declared.length?'disabled':'missing'};
    },
    mountSettings(container,p,c){if(p.enabled&&p.uiAllowed&&p.available)mount(container,p,c);},
    mountArchiveSettings(container,archive){for(const{p,c}of approved('customization').filter(x=>x.p.id===archive.ownerPlugin&&x.c.archiveKey===archive.pluginArchiveKey)){const section=node('section',null,'plugin-archive-options');container.append(section);mount(section,p,c);}},
    setClientValues(pluginId,contributionId,updates){
      const item=approved('header').find(x=>x.p.id===pluginId&&x.c.id===contributionId);if(!item)return false;
      if(!updates||typeof updates!=='object'||Array.isArray(updates))throw Error('Невалидни локални UI стойности.');const mapped=new Map();
      for(const[id,value]of Object.entries(updates)){const element=item.c.elements?.find(e=>e.id===id&&['metric','text'].includes(e.type));if(!element||!value||Object.keys(value).some(k=>!['value','tone','unit'].includes(k))||typeof value.value!=='string'||value.value.length>4000||value.tone&&!['normal','success','warning','error','primary'].includes(value.tone)||value.unit!=null&&(typeof value.unit!=='string'||value.unit.length>100))throw Error('Непозволени локални UI данни.');mapped.set(id,{...value});}
      clientValues.set(key(item.p,item.c),mapped);renderHeader();return true;
    },
    select,deselect,isActive:slot=>!!active[slot],
    // Core code may register a dynamic anchor; plugins add/replace only while approved.
    anchor(element,name,context={}){if(!(element instanceof Element)||typeof name!=='string'||!/^[a-z]+\.[a-z-]+$/.test(name))return;element.dataset.pluginAnchor=name;anchorContexts.set(element,{...context});if(loaded){renderAnchor(element,true);applyThemes();}},
    hasCapability:id=>plugins.some(p=>p.enabled&&p.available&&(p.capabilities||[]).some(c=>c.id===id)),
    hasAnchor:(name,archiveId,capability)=>matchingAnchors(name,archiveId).some(({p,c})=>c.elements?.length&&p.capabilities?.some(entry=>entry.id===capability)),
    translate(){
      for(const element of document.querySelectorAll('[data-plugin-copy]')){
        const render=labels.get(element);if(render)element.textContent=render();
      }
      renderPermissionNotice();
      renderHeader();
      this.theme();
    },
    broadcast(){},theme(){for(const[id,holders]of mounts){const item=plugins.flatMap(p=>(p.contributions||[]).map(c=>({p,c}))).find(x=>key(x.p,x.c)===id);if(item)for(const holder of holders)if(holder.isConnected)renderDocument(holder,item.p,item.c);}}
  };
  window.addEventListener('astroarchive-python-event',async event=>{
    const data=event.detail;
    if(data.name==='activity.changed')finishNavigation(data.snapshot?.tasks);
    if(data.name==='plugins.changed'){
      try{const state=await U.call('plugin.ui.state');window.AstroArchiveExtensions.update(state.plugins);}catch(error){console.warn(error.message);}
    }
    if(data.name==='plugin.ui.changed'){
      const plugin=plugins.find(p=>p.id===data.plugin&&p.uiAllowed&&p.enabled&&p.uiRevision===data.revision),c=plugin?.contributions.find(c=>c.id===data.contribution);
      if(c){
        c.elements=data.elements;
        if(c.slot==='header')renderHeader();
        if(c.slot==='preparation-activity')renderActivities();
        else for(const holder of mounts.get(key(plugin,c))||[]){
          if(!holder.isConnected)continue;
          renderDocument(holder,plugin,c);
        }
      }
    }
    if(data.name==='plugin.theme.changed'){const plugin=plugins.find(p=>p.id===data.plugin&&p.uiRevision===data.revision);if(plugin){plugin.theme=data.theme||null;applyThemes();}}
    if(data.name==='plugin.message'){const plugin=plugins.find(p=>p.id===data.plugin&&p.enabled&&p.uiAllowed&&p.uiRevision===data.revision);if(plugin&&typeof data.message==='string')window.dispatchEvent(new CustomEvent('astroarchive-plugin-message',{detail:{plugin:plugin.id,message:data.message.slice(0,500),tone:data.tone}}));}
    if(data.name==='plugin.ui.removed'){plugins=plugins.map(p=>p.id===data.plugin?{...p,enabled:false}:p);render();}
  });
  window.addEventListener('astroarchive-locations-saved',event=>{for(const archive of event.detail.archives||[])for(const{p,c}of approved('customization').filter(x=>x.p.id===archive.ownerPlugin&&x.c.archiveKey===archive.pluginArchiveKey&&x.c.activate))U.call('plugin.ui.activate',{pluginId:p.id,contributionId:c.id,context:{archiveId:archive.id}}).catch(error=>console.warn(error.message));});
  let messageTimer;
  window.addEventListener('astroarchive-plugin-message',event=>{
    let status=$('extension-message');
    if(!status){status=node('div',null,'extension-message');status.id='extension-message';status.setAttribute('role','status');document.body.append(status);}
    const {plugin:id,message,tone}=event.detail;
    status.textContent=pluginText(plugins.find(plugin=>plugin.id===id),message);
    status.dataset.tone=['success','warning','error','primary'].includes(tone)?tone:'normal';
    status.hidden=false;
    clearTimeout(messageTimer);
    messageTimer=setTimeout(()=>{status.hidden=true;},4500);
  });
  layout();
})();

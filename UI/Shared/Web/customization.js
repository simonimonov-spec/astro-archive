"use strict";
(() => {
  const $=id=>document.getElementById(id), clone=value=>JSON.parse(JSON.stringify(value));
  const columns=[['name','Име'],['kind','Тип'],['size','Размер'],['date','Дата според вида на реда'],['object','Обект'],['telescope','Телескоп'],['filter','Филтър'],['exposure','Експозиция [s]'],['frames','Кадри'],['totalExposure','Обща експозиция [s]']];
  const metrics=window.AstroArchiveAnalysisMetrics.items.map(m=>[m.key,m.label]);
  const analysisTools=[['run','Анализирай'],['export','Изнасяне на отчета'],['force','Преизчисли измерванията'],['toqueue','Към подготовката'],['y','Показател'],['reset','1:1 · 100%'],['nights','Вечери'],['coverage','Маска на покритието'],['noise','Карта на шума']];
  const prepColumns=[['observation','Наблюдение / обект'],['frames','Кадри'],['exposure','Експозиция'],['files','Файлове'],['state','Състояние'],['mode','Режим']];
  const prepTools=[['refresh','Обнови'],['open-program','Отвори програмата'],['open-folder','Работна папка'],['darks','Dark'],['flats','Flat'],['biases','Bias'],['check-all','Отметни видимите'],['uncheck','Без отметки'],['show-processed','Покажи обработените'],['remove','Премахни от опашката'],['up','Премести нагоре'],['down','Премести надолу'],['history','Завършени задачи']];
  const roles=[['archive','Друг архив'],['archive-frames','Архив на кадри'],['archive-stacks','Архив на стакове'],['archive-photos','Архив на снимки'],['telescope','Телескоп'],['object','Обект'],['day','Ден'],['folder','Папка'],['fits','FITS'],['image','Снимка']];
  const defaults=()=>({archive:{columns:['name','kind','size','modified'],formula:'{filename}',telescopeLabels:{},icons:{},iconStyle:'outline'},analysis:{metrics:metrics.map(x=>x[0]),tools:analysisTools.map(x=>x[0]),fwhmRatio:1.5,roundness:.6,starsPercent:65,backgroundRatio:1.25,absoluteFwhm:0,checkFwhm:true,checkRoundness:true,checkStars:true,checkBackground:true,checkAbsolute:true},preparation:{columns:prepColumns.map(x=>x[0]),tools:prepTools.map(x=>x[0])}});
  let value=defaults(),icons=[],api,stamp='',catalog,busy=false,locationsDirty=false,archiveSection='frames',baseline=null;
  const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const button=(label,action)=>{const b=make('button',label,'quiet-button');b.type='button';b.onclick=action;return b;};
  function message(text,error=false){$('custom-status').textContent=text;$('custom-status').dataset.tone=error?'error':'info';}
  async function work(action){if(busy)return;busy=true;$('customization-editor').setAttribute('aria-busy','true');try{await action();}catch(e){message(e.message,true);}finally{busy=false;$('customization-editor').setAttribute('aria-busy','false');}}
  function changed(){window.AstroArchivePreferences.customizationChanged();}
  function checkGroup(container,items,selected,onchange,required=[]){window.AstroArchiveLayoutEditor.group(container,items,selected,onchange,required);}
  const effective=(section,context={})=>window.AstroArchiveLayoutEditor.effective(value[section],context);
  function preparationTools(){const profile=effective('preparation',window.AstroArchivePreparation?.context()||{});for(const[key]of prepTools){const item=$('p-'+key);if(item)(item.closest('label')||item).dataset.customizationHidden=String(!profile.tools.includes(key));}window.AstroArchiveLayoutEditor.orderControls(profile.tools,'p-');}
  function apply(){
    window.AstroArchiveAnalysis?.customize(value.analysis);
    preparationTools();
    window.AstroArchivePreparation?.customize(value.preparation);
    for(const id of ['a-telescope','p-telescope','q-telescope','w-telescope']){const select=$(id);if(select)for(const option of select.options){option.dataset.originalLabel ||= option.textContent;option.textContent=value.archive.telescopeLabels[option.dataset.originalLabel]||option.dataset.originalLabel;}}
    window.AstroArchiveArchiveIcons?.refresh();
    window.dispatchEvent(new Event('astroarchive-customization'));
  }
  function fill(){
    checkGroup($('custom-columns'),columns,value.archive.columns,v=>{value.archive.columns=v;changed();},['name']);
    $('custom-formula').value=value.archive.formula;$('custom-icon-style').value=value.archive.iconStyle;
    checkGroup($('custom-metrics'),metrics,value.analysis.metrics,v=>{value.analysis.metrics=v.length?v:['fwhm'];changed();fill();});
    checkGroup($('custom-analysis-tools'),analysisTools,value.analysis.tools,v=>{value.analysis.tools=v;changed();});
    checkGroup($('custom-prep-columns'),prepColumns,value.preparation.columns,v=>{value.preparation.columns=v;changed();},['observation']);
    checkGroup($('custom-prep-tools'),prepTools,value.preparation.tools,v=>{value.preparation.tools=v;changed();});
    for(const key of ['fwhmRatio','roundness','starsPercent','backgroundRatio','absoluteFwhm'])$('custom-'+key).value=value.analysis[key];
    for(const key of ['checkFwhm','checkRoundness','checkStars','checkBackground','checkAbsolute'])$('custom-'+key).checked=value.analysis[key];
    const group=(key,label,items,required=[],minimum=false)=>({key,label,items,required,minimum});
    window.AstroArchiveLayoutEditor.editor($('custom-archive-variants'),'archive',value.archive,[group('columns','Колони',columns,['name'])],changed);
    window.AstroArchiveLayoutEditor.editor($('custom-analysis-variants'),'analysis',value.analysis,[group('metrics','Показатели',metrics,[],true),group('tools','Инструменти и раздели',analysisTools)],changed);
    window.AstroArchiveLayoutEditor.editor($('custom-preparation-variants'),'preparation',value.preparation,[group('columns','Колони',prepColumns,['observation']),group('tools','Настройки и действия',prepTools)],changed);
    fillLabels();fillIcons();
  }
  function fillLabels(){const host=$('custom-labels');host.replaceChildren();const names=[...new Set([...(catalog?.telescopes||[]),...Object.keys(value.archive.telescopeLabels)])].sort();
    for(const name of names){const row=make('div',null,'custom-name-row'),input=make('input');input.maxLength=120;input.value=value.archive.telescopeLabels[name]||'';input.placeholder=name;input.setAttribute('aria-label','Показвано име за '+name);input.onchange=()=>{if(input.value.trim())value.archive.telescopeLabels[name]=input.value.trim();else delete value.archive.telescopeLabels[name];changed();};row.append(make('span',name),input);host.append(row);}
    if(!names.length)host.append(make('p','Няма открити телескопи. Обнови списъка или добави име ръчно.','settings-note'));
  }
  function fillIcons(){const host=$('custom-icons');host.replaceChildren();for(const[key,label]of roles){const row=make('label',null,'custom-icon-row'),select=make('select');select.setAttribute('aria-label',label);select.append(new Option('По подразбиране',''));for(const[id,title]of roles)select.append(new Option(title,'builtin:'+id));icons.forEach((icon,index)=>select.append(new Option('Собствена икона '+(index+1),icon.fileName)));select.value=value.archive.icons[key]||'';select.onchange=()=>{if(select.value)value.archive.icons[key]=select.value;else delete value.archive.icons[key];changed();fillIcons();};const preview=window.AstroArchiveArchiveIcons?.create(key)||make('span');row.append(preview,make('span',label),select);host.append(row);}}
  function fillLocations(){
    const host=$('custom-locations');host.replaceChildren();if(!catalog)return;
    const main=['frames','stacks','photos'],groups=[['frames','Астро кадри'],['stacks','Астро стакове'],['photos','Астро снимки']];
    if(catalog.archives.some(a=>!main.includes(a.id)&&!a.ownerPlugin))groups.push(['other','Допълнителни архиви']);
    if(!groups.some(([key])=>key===archiveSection))archiveSection='frames';
    const tabs=make('div',null,'archive-settings-tabs');tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Настройки по вид архив');host.append(tabs);
    for(const[key,title]of groups){const active=key===archiveSection,tab=button(title,()=>{archiveSection=key;fillLocations();});tab.id='custom-archive-tab-'+key;tab.setAttribute('role','tab');tab.setAttribute('aria-selected',String(active));tab.setAttribute('aria-controls','custom-archive-panel-'+key);tab.tabIndex=active?0:-1;
      tab.onkeydown=event=>{const index=groups.findIndex(g=>g[0]===key),next=event.key==='Home'?0:event.key==='End'?groups.length-1:event.key==='ArrowRight'?(index+1)%groups.length:event.key==='ArrowLeft'?(index+groups.length-1)%groups.length:null;if(next!=null){event.preventDefault();archiveSection=groups[next][0];fillLocations();$('custom-archive-tab-'+archiveSection).focus();}};tabs.append(tab);
      const panel=make('div',null,'archive-settings-panel');panel.id='custom-archive-panel-'+key;panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',tab.id);panel.hidden=!active;host.append(panel);if(!active)continue;
      const roots=catalog.archives.filter(a=>key==='other'?!main.includes(a.id)&&!a.ownerPlugin:a.id===key);panel.append(make('h4',title));
      for(const root of roots){const card=window.AstroArchiveArchiveSchema.render(panel,root,()=>{locationsDirty=true;},icons);card.querySelector('.archive-schema-options').open=true;if(root.id.startsWith('library-'))card.append(button('Премахни от списъка',()=>{catalog.archives=catalog.archives.filter(a=>a!==root);locationsDirty=true;fillLocations();}));}
    }
    const pluginRoots=catalog.archives.filter(a=>a.ownerPlugin);
    if(pluginRoots.length){const section=make('section',null,'plugin-archive-section');section.append(make('h4','Плъгин архиви'),make('p','Допълнителни архиви от включени плъгини. Името, папката и показваната информация се запазват от същите общи настройки.','settings-note'));host.append(section);
      for(const root of pluginRoots){const item=make('div',null,'plugin-archive-item');item.dataset.pluginArchive=root.id;item.append(make('span','ПЛЪГИН · '+root.ownerPlugin,'plugin-archive-badge'));section.append(item);const card=window.AstroArchiveArchiveSchema.render(item,root,()=>{locationsDirty=true;},icons);card.querySelector('.archive-schema-options').open=true;window.AstroArchiveExtensions?.mountArchiveSettings(item,root);}}
    fillManager();
  }
  // Beta 1.3 UI: Settings → Архиви. One row per archive (name, storage, folder, state) and the database folder.
  const tr=(key,values)=>window.AstroArchiveI18n.t(key,values),shownName=archive=>window.AstroArchiveI18n.archiveName(archive);
  // Shared and plugin archives are managed by their plugin: no Change or Remove here.
  const managedByPlugin=a=>!!(a.ownerPlugin||a.sharedSource||/^(shared|plugin)-/.test(String(a.id||'')));
  const MARKED_STATES=['unavailable','needsReview','unproven'];
  function managerStatus(text,error=false){const line=$('archive-manager-status');if(!line)return;line.textContent=text||'';line.dataset.tone=error?'error':'info';}
  async function managerWork(action){if(busy)return;busy=true;$('archive-manager')?.setAttribute('aria-busy','true');try{await action();}catch(e){managerStatus(e?.message||String(e),true);}finally{busy=false;$('archive-manager')?.setAttribute('aria-busy','false');}}
  function badge(state,text){const mark=make('span',text,'am-badge');mark.dataset.state=state;return mark;}
  function fillManager(){
    const host=$('archive-manager-list');if(!host)return;host.replaceChildren();
    if(!catalog){host.append(make('p',tr('manage.loading'),'settings-note'));return;}
    const rows=catalog.archives.filter(a=>a&&!a.hidden);
    if(!rows.length)host.append(make('p',tr('manage.empty'),'settings-note'));
    for(const archive of rows){
      const row=make('div',null,'am-row'),name=make('span',null,'am-name'),title=make('span',shownName(archive),'am-title'),state=catalog.states?.[archive.id];
      row.dataset.archiveId=archive.id;title.title=title.textContent;name.append(title);
      if(MARKED_STATES.includes(state))name.append(badge(state,tr('manage.state.'+state)));
      const plugin=managedByPlugin(archive);if(plugin)name.append(badge('plugin',tr('manage.plugin')));
      const folder=archive.path||(archive.sharedSource?.name?tr('archive.sharedPrefix',{name:archive.sharedSource.name}):tr('manage.noFolder'));
      const path=make('span',folder,'am-path');path.title=archive.path||'';
      const actions=make('div',null,'am-actions');
      if(!plugin)actions.append(button(tr('manage.change'),()=>editArchive(archive)),button(tr('manage.remove'),()=>removeArchive(archive)));
      row.append(name,make('span',tr('create.storage.'+(archive.storage||'folder')),'am-storage'),path,actions);host.append(row);
    }
  }
  // Opens the create/edit screen; the shared busy flag stays set until that dialog closes.
  function openEditor(options){return managerWork(async()=>{const dialog=await window.AstroArchiveCreate.open(options);if(dialog?.open)await new Promise(resolve=>dialog.addEventListener('close',resolve,{once:true}));});}
  // The editor gets the record exactly as stored, so unknown fields and a legacy structure stay as they are.
  async function editArchive(archive){
    let stored;
    try{stored=((await api.call('python.settings.get'))?.archives||[]).find(a=>a?.id===archive.id);}catch(e){managerStatus(e?.message||String(e),true);return;}
    if(!stored){managerStatus(tr('create.missingArchive'),true);return;}
    const before=JSON.stringify((baseline||[]).find(a=>a.id===archive.id)?.structure??null);
    await openEditor({archive:clone(stored),onSaved:saved=>afterEdit(saved,before)});
  }
  // A changed structure moves nothing by itself: the before/after preview waits for "Пренареди".
  async function afterEdit(saved,before){
    if(!saved)return;const name=shownName(saved);managerStatus(tr('manage.saved',{name}));
    if(saved.managedStructure||JSON.stringify(saved.structure??null)===before)return;
    let plan;
    try{plan=await api.call('archive.metadata.preview',{archiveId:saved.id,relativePath:'',values:null,restructure:true});}
    catch(error){managerStatus(tr('manage.reorderSkipped',{name,problem:error?.message||String(error)}));return;}
    if(!plan?.moves){managerStatus(tr('manage.reorderNone',{name}));return;}
    managerStatus(tr('manage.reorderWaiting',{name}));
    window.AstroArchiveArchiveSchema.showPreview(plan,{title:tr('manage.reorderTitle',{name}),action:tr('manage.reorder'),onSaved:()=>managerStatus(tr('manage.reordered',{name}))});
  }
  async function removeArchive(archive){
    const name=shownName(archive),kind=['frames','stacks','photos'].includes(archive.type)?archive.type:['frames','stacks','photos'].includes(archive.id)?archive.id:null;
    // Imports of this kind are routed to the remaining archives of the same type; warn when none is left.
    const last=kind&&!(catalog?.archives||[]).some(a=>a&&a.id!==archive.id&&!a.hidden&&(a.type||a.id)===kind);
    const body=tr('manage.removeBody')+(last?' '+tr('manage.removeLast.'+kind)+' '+tr('manage.removeLastSources'):'');
    if(!await window.AstroArchiveFunctions.confirm(tr('manage.removeTitle',{name}),body,tr('manage.remove')))return;
    await managerWork(async()=>{await api.call('archive.remove',{archiveId:archive.id,confirmed:true});await reloadFromServer();managerStatus(tr('manage.removed',{name}));});
  }
  // Fresh list from the program; local unsaved edits in Къстамизация are kept (see locationsSaved).
  async function reloadFromServer(){const fresh=await api.call('customization.catalog');if(catalog)catalog.states=fresh.states||{};locationsSaved(fresh.archives);}
  function drawDatabase(value){
    const current=$('database-current'),pending=$('database-pending'),problem=$('database-error');if(!current)return;
    current.textContent=tr('database.current',{folder:value?.folder||'—'});current.title=value?.folder||'';
    pending.hidden=!value?.pending;pending.textContent=value?.pending?tr('database.pending',{folder:value.pending}):'';pending.title=value?.pending||'';
    // lastError may be raw English text from the system, so it follows a translated lead-in.
    problem.hidden=!value?.lastError;problem.textContent=value?.lastError?tr('database.lastError',{problem:value.lastError}):'';
  }
  async function loadDatabase(){if(!api?.desktop||!$('database-current'))return;try{drawDatabase(await api.call('data.location.get'));}catch(error){managerStatus(error?.message||String(error),true);}}
  // Every archive not shown in the catalog (hidden ones, plugins that are off) is sent back as stored.
  async function fullList(list){const stored=(await api.call('python.settings.get'))?.archives||[],known=new Set([...list.map(a=>a.id),...(baseline||[]).map(a=>a.id)]);return [...list,...clone(stored.filter(a=>a&&!known.has(a.id)))];}
  async function loadCatalog(force=false){if(!api?.desktop||busy||catalog&&!force)return;await work(async()=>{message('Зареждане на архивните места…');catalog=await api.call('customization.catalog');baseline=clone(catalog.archives);fillLabels();fillLocations();message(catalog.problem||'Архивните места са заредени.',!!catalog.problem);});}
  function build(){const host=$('customization-editor');host.innerHTML=`
    <p id="custom-status" class="settings-note" role="status"></p>
    <section id="custom-archive-structure" class="custom-block"><h3>Архиви — структура, имена и информация</h3>      <p class="settings-note">Име, местоположение и собствен изглед за всеки архив. Плъгин архивите са отделно под основните. Съществуващите файлове се преместват само чрез отделен преглед и потвърждение.</p><div id="custom-locations"></div><div class="custom-actions"><button type="button" id="custom-archive-add" class="quiet-button">Добави архив</button><button type="button" id="custom-locations-save" class="quiet-button">Запази архивните места</button></div><p class="settings-note">Архивните места се запазват с общия бутон „Запази“ или веднага със „Запази архивните места“. Двете менюта използват едни и същи настройки.</p></section>
    <details class="custom-block"><summary>Архив — общ външен вид</summary><h4>Колони на началния изглед</h4><p class="settings-note">Вътре в архивите колоните са според собствената им структура в раздела отгоре. Вариантите с условия могат да ги заменят.</p><div id="custom-columns" class="custom-check-grid"></div>
      <h4>Показван текст за FITS файловете</h4><label class="settings-field"><span>Формула</span><input id="custom-formula" maxlength="512" spellcheck="false"></label><div class="custom-actions"><button type="button" id="custom-preview" class="quiet-button">Преглед на формулата</button><span id="custom-formula-preview"></span></div>
      <p class="settings-note">Променя показвания текст, без преименуване на файловете. Хедърите се четат само за видимата страница, когато са нужни, и се кешират. Липсващо поле или деление на нула се показва като „—“.</p>
      <details><summary>Таблица на формулите</summary><div class="custom-table"><table><thead><tr><th>Формула</th><th>Значение / пример</th></tr></thead><tbody id="custom-formula-help"></tbody></table></div></details>
      <h4>Показвани имена на телескопите</h4><p class="settings-note">Променя имената в интерфейса. Папките, FITS хедърите и архивните пътища запазват имената си.</p><div id="custom-labels"></div><div class="custom-actions"><input id="custom-telescope-key" maxlength="160" placeholder="Оригинално име на телескопа" aria-label="Оригинално име на телескопа"><button type="button" id="custom-telescope-add" class="quiet-button">Добави име</button><button type="button" id="custom-catalog-refresh" class="text-button">Обнови списъка</button></div>

      <h4>Икони</h4><label class="settings-field"><span>Стил</span><select id="custom-icon-style"><option value="outline">Контурни</option><option value="solid">Плътни</option></select></label><div id="custom-icons"></div><button type="button" id="custom-icon-import" class="quiet-button">Добави своя икона…</button><p class="settings-note">PNG, JPEG, BMP или ICO до 5 MB. Запазва се отделно копие 128 × 128 px в библиотеката с икони веднага; изборът му за изгледа се запазва с общия бутон „Запази“.</p>
    </details>
    <details class="custom-block"><summary>Анализ</summary><h4>Показатели за осите на диаграмата</h4><div id="custom-metrics" class="custom-check-grid"></div><h4>Норми за следващия анализ</h4><p class="settings-note">Отметката включва критерия в автоматичния подбор. Стартирай анализа отново за преоценка по новите норми. Ненадеждните измервания продължават да се обозначават.</p><div id="custom-thresholds"></div><h4>Видими инструменти и раздели</h4><div id="custom-analysis-tools" class="custom-check-grid"></div></details>
    <details class="custom-block"><summary>Подготовка за обработване</summary><h4>Колони в списъците</h4><div id="custom-prep-columns" class="custom-check-grid"></div><h4>Видими настройки и действия</h4><div id="custom-prep-tools" class="custom-check-grid"></div><p class="settings-note">Основните действия „Добави“, „Обработи“, „Готово“ и „Откажи“ остават достъпни. Скриването на помощно действие не прекратява активна задача.</p></details>`;
    const samples=[['{filename}','Име с разширението · M16_0001.fit'],['{basename} / {extension}','Име без разширението / разширение'],['{OBJECT}','Обект от FITS хедъра · M16'],['{TELESCOP} / {telescope}','Оригинален телескоп / показвано име'],['{DATE-OBS:yyyy-MM-dd}','Дата на наблюдението · 2026-10-22'],['{DATE-OBS:HH:mm:ss}','Час · 20:15:00'],['{FILTER}','Филтър · LP'],['{EXPTIME:0.##}','Експозиция от хедъра · 10'],['{NCOMBINE} / {frames}','Хедърен / разпознат брой кадри · 30'],['{totalExposure:0.##}','Разпозната обща експозиция в секунди · 300'],['{=EXPTIME*NCOMBINE:0.##}','Аритметика: +, −, *, / и скоби · 300'],['{KEYWORD}','Друго FITS поле: главни букви, до 8 знака'],['{OBJECT} · {frames} × {EXPTIME:0.##} s','Комбиниран текст · M16 · 30 × 10 s']];
    for(const [formula,text]of samples){const row=make('tr'),code=make('code',formula),cell=make('td');cell.append(code);row.append(cell,make('td',text));$('custom-formula-help').append(row);}
    for(const[key,check,label,min,max,step]of [['fwhmRatio','checkFwhm','FWHM спрямо медианата ×',1.01,5,.05],['roundness','checkRoundness','Минимална кръглост',.1,.95,.01],['starsPercent','checkStars','Минимален брой и сигнал на звездите [%]',.01,100,1],['backgroundRatio','checkBackground','Повишен фон спрямо медианата ×',1.01,5,.05],['absoluteFwhm','checkAbsolute','Абсолютен FWHM [px], 0 = без предел',0,100,.1]]){const row=make('label',null,'custom-threshold'),toggle=make('input'),input=make('input');toggle.type='checkbox';toggle.id='custom-'+check;input.type='number';input.id='custom-'+key;input.min=min;input.max=max;input.step=step;toggle.onchange=()=>{value.analysis[check]=toggle.checked;changed();};input.onchange=()=>{value.analysis[key]=Number(input.value);changed();};row.append(toggle,make('span',label),input);$('custom-thresholds').append(row);}
    $('custom-formula').onchange=()=>{value.archive.formula=$('custom-formula').value;changed();};
    $('custom-preview').onclick=()=>work(async()=>{const result=await api.call('customization.formula.preview',{formula:$('custom-formula').value});$('custom-formula-preview').textContent=result.text;message('Преглед с примерен хедър: OBJECT=M16, EXPTIME=10, NCOMBINE=30.');});
    $('custom-icon-style').onchange=()=>{value.archive.iconStyle=$('custom-icon-style').value;changed();fillIcons();};
    $('custom-icon-import').onclick=()=>work(async()=>{const chosen=await api.call('ui.icon.choose');if(chosen){icons.push(chosen);window.AstroArchivePreferences.addIcon(chosen);fillIcons();message('Иконата е добавена. Избери я за съответната роля и запази изгледа.');}});
    $('custom-telescope-add').onclick=()=>{const key=$('custom-telescope-key').value.trim();if(key){value.archive.telescopeLabels[key]=key;fillLabels();$('custom-telescope-key').value='';changed();}};
    $('custom-catalog-refresh').onclick=()=>loadCatalog(true);
    $('custom-archive-add').onclick=()=>openEditor({onSaved:saved=>{if(saved)message(tr('manage.saved',{name:shownName(saved)}));}});
    $('custom-locations-save').onclick=()=>work(async()=>{if(!catalog)return;const submitted=clone(catalog.archives),result=await api.call('customization.locations.save',{archives:await fullList(submitted)});locationsSaved(result.archives,submitted);message(locationsDirty?'Архивните места са запазени. Има и по-нови незапазени промени.':'Архивните места са запазени.');});
  }
  // Beta 1.3 UI: a save from elsewhere (the create screen) is merged against the last server list, so unsaved edits stay.
  function locationsSaved(archives,submitted=null){if(!Array.isArray(archives))return;let pending=false;submitted ||= baseline;if(catalog){if(submitted){const local=new Map(catalog.archives.map(a=>[a.id,a])),sent=new Map(submitted.map(a=>[a.id,a])),merged=[];for(const saved of archives){const current=local.get(saved.id),previous=sent.get(saved.id);if(previous&&!current){pending=true;continue;}const next=clone(saved);if(current&&previous)for(const key of Object.keys(current))if(JSON.stringify(current[key])!==JSON.stringify(previous[key])){next[key]=clone(current[key]);pending=true;}merged.push(next);}for(const current of catalog.archives)if(!sent.has(current.id)&&!merged.some(a=>a.id===current.id)){merged.push(clone(current));pending=true;}catalog.archives=merged;}else catalog.archives=clone(archives);baseline=clone(archives);fillLocations();}locationsDirty=pending;window.dispatchEvent(new CustomEvent('astroarchive-locations-saved',{detail:{archives}}));}
  build();
  // Beta 1.3 UI: buttons of Settings → Архиви (markup in index.html).
  if($('archive-manager-new'))$('archive-manager-new').onclick=()=>openEditor({onSaved:saved=>{if(saved)managerStatus(tr('manage.saved',{name:shownName(saved)}));}});
  if($('database-change'))$('database-change').onclick=()=>managerWork(async()=>{const result=await api.call('data.location.choose');if(result?.cancelled)return;managerStatus(tr('database.requested'));await loadDatabase();});
  if($('database-default'))$('database-default').onclick=()=>managerWork(async()=>{const result=await api.call('data.location.default');managerStatus(tr(result?.restartRequired?'database.requested':'database.cleared'));await loadDatabase();});
  for(const[section,anchor]of [['archive','custom-icons'],['analysis','custom-analysis-tools'],['preparation','custom-prep-tools']]){const host=make('div');host.id='custom-'+section+'-variants';$(anchor).closest('.custom-block').append(host);}
  window.AstroArchiveCustomization={defaults,connect(bindings){api=bindings;},snapshot:()=>clone(value),
    accept(saved,assets=[]){const baseline=defaults(),next=clone(saved||baseline);for(const key of ['archive','analysis','preparation'])next[key]={...baseline[key],...next[key],variants:next[key]?.variants||[]};next.archive.columns=[...new Set(next.archive.columns.map(c=>c==='modified'?'date':c))];const nextStamp=JSON.stringify(next)+JSON.stringify(assets.map(a=>a.fileName));if(stamp===nextStamp)return;stamp=nextStamp;value=next;icons=assets.slice();fill();apply();},
    loadCatalog,resetCatalog(){catalog=null;baseline=null;locationsDirty=false;},pendingLocations:async()=>locationsDirty&&catalog?fullList(clone(catalog.archives)):null,locationsSaved,loadDatabase,languageChanged:()=>fillManager(),effective,preparationTools,
    archiveUpdated(archive){if(!catalog||!archive?.id)return;const row=catalog.archives.find(a=>a.id===archive.id);if(row){row.path=archive.path;row.identity=archive.identity;}else catalog.archives.push(clone(archive));fillLocations();},
    archiveVariant:context=>value.archive.variants?.some(v=>window.AstroArchiveLayoutEditor.matches(v,context)),
    archiveColumns:context=>effective('archive',context).columns.map(key=>({key,title:columns.find(c=>c[0]===key)?.[1]||key})),
    tableColumns(container,list){
      if(['p-available','p-queue','w-files'].includes(container.id)){const order=effective('preparation',window.AstroArchivePreparation?.context()||{}).columns,keys={'Кадри':'frames','Експозиция':'exposure','Файлове':'files','Състояние':'state','Режим':'mode','Наблюдение / стак':'observation','Обект / наблюдение':'observation','Обект / задача':'observation'};return list.map(c=>({...c,key:c.key||keys[c.title]})).filter(c=>!c.key||order.includes(c.key)).sort((a,b)=>(a.key?order.indexOf(a.key):-1)-(b.key?order.indexOf(b.key):-1));}
      if(['a-frames-table','q-table'].includes(container.id)){const order=effective('analysis',window.AstroArchiveAnalysis?.context()||{}).metrics;const fixed=list.filter(c=>!c.metric),metric=list.filter(c=>c.metric&&order.includes(c.metric)).sort((a,b)=>order.indexOf(a.metric)-order.indexOf(b.metric));return [...fixed.slice(0,3),...metric,...fixed.slice(3)];}return list;},
    telescope(name){return value.archive.telescopeLabels[name]||Object.entries(value.archive.telescopeLabels).find(([key])=>key.toLowerCase()===String(name).toLowerCase())?.[1]||name;},
    icon(role){const selected=value.archive.icons[role]||(role?.startsWith('builtin:')||icons.some(i=>i.fileName===role)?role:null);return {role:selected?.startsWith('builtin:')?selected.slice(8):role,data:icons.find(i=>i.fileName===selected)?.dataUrl,style:value.archive.iconStyle};},
    get analysis(){return clone(value.analysis);},get preparation(){return clone(value.preparation);}
  };
})();

"""Astro Archive Beta 2: the program core. The Qt interface calls it directly (no server, no browser)."""
from __future__ import annotations
from Backend.Foundation.branding import marker as archive_marker
import copy, csv, hashlib, io, json, os, shutil, threading, time, uuid
from pathlib import Path
from Backend.Foundation.runtime import ROOT,Store,Settings,Events,Jobs,read_json,atomic_json,within
from Backend.Archive import archives as archive_model
from Backend.Archive.foreign import is_foreign
from Backend.Archive.catalog import Catalog
from Backend.Archive.editing import ArchiveEditor
from Backend.Archive.structure import schema,validate,FIELDS
from Backend.Archive import calibration, formats, templates
from Backend.Fits.images import FITS
from Backend.Analysis.quality import Quality
from Backend.Imaging.viewer import Viewer
from Backend.Preparation.workflow import Workflow
from Backend.Preparation.exchange import Exchange
from Core.protocol import Router
from Core.commands import CORE_COMMANDS, CORE_ROUTES
from Core.appearance import themes as appearance_themes, validate as validate_appearance, save as save_appearance, FIELDS as APPEARANCE_FIELDS
from Core.session import SharedSession
from Core.viewer_state import ViewerState
from Core.plugins.manager import PluginManager
from Core.plugins.host_services import HostServices
from Core.plugins.shared_sources import SharedSources
from Core.desktop import clipboard

class App:
    def __init__(self,store=None,plugin_folder=None,desktop_actions=None,confirm_restore=None):
        self.store=store or Store();self.settings=Settings(self.store,confirm_restore);self.events=Events(self.settings.core);self.jobs=Jobs(self.events,self.settings,self.store)
        self.catalog=Catalog(self.store,self.settings,self.events);self.quality=Quality(self.catalog,self.jobs)
        self.archive_editor=ArchiveEditor(self.catalog)
        self.viewer_state=ViewerState(self.store);self.viewer_epoch=0;self.viewer_loading_epoch=None;self.viewer_guard=threading.RLock()
        self.viewer=Viewer(self.catalog,self.events,self.viewer_state.display);self.workflow=Workflow(self.catalog,self.jobs);self.exchange=Exchange(self)
        self.bridge=Router();self.plugins=PluginManager(self,plugin_folder);self.host_services=HostServices(self);self.desktop_actions=desktop_actions or {};self._dialogs=None
        self.shared_sources=SharedSources(self);self.catalog.shared_sources=self.shared_sources
        self.index_started=set();self.index_tasks={};self.index_guard=threading.RLock();self.audit=read_json(self.store.folder/'archive-check.json',None)
        from Backend.Foundation.resources import Sampler
        self.sampler=Sampler()
        self.session=SharedSession(self)
        from Core.plugins.downloads import Downloads
        self.downloads=Downloads(self.plugins)
        from Backend.Archive.sources.detect import Watcher
        from Backend.Archive.sources.importer import Plans
        self.source_watcher=Watcher(self.catalog,self.events,self.jobs);self.source_plans=Plans()
        from Backend.Plans.plans import Plans as ObservationPlans
        self.plans=ObservationPlans(self.catalog,self.workflow)
        from Backend.Tools.history import History as ToolHistory
        self.tool_history=ToolHistory(self.store)
        from Backend.Tools.programs import Programs as ToolPrograms
        from Backend.Tools.gif import Gif
        self.tool_gif=Gif(self.catalog,self.plans)
        from Backend.Tools.solver import Solver
        self.tool_solver=Solver(self.catalog,self.viewer)
        self.tool_programs=ToolPrograms(self.settings,self.catalog,lambda:self.dialogs.choose('file',title='Избери програма',filetypes=[('Програми','*.exe')]))
        from Backend.Plans.automation import Automation
        service=self
        class Capabilities:
            def has(self,ident):return any(c['id']==ident for c in service.plugins.capabilities())
            def call(self,ident,parameters):return service.plugins.invoke_capability(ident,parameters)
            # Beta 1.3 UI: automation blocks come from the capabilities of the switched-on plugins.
            def blocks(self):return [dict(c['block'],id=c['id'],pluginName=c['pluginName']) for c in service.plugins.capabilities() if c.get('block')]
        self.automation=Automation(self.plans,Capabilities(),self.events,self.source_watcher,editor=lambda:self.archive_editor,run_program=lambda ident,ids:self.tool_programs.run(ident,ids))
        from Backend.Foundation.backup import Daily
        self.backup = Daily(self.store, self.events)
        from Backend.Foundation.protection_manager import Manager
        self.protection = self.catalog.protection = Manager(self.catalog, self.events)
        self._closed = False
        try:
            self._register_bridge()
            self.plugin_update_problems = self.downloads.apply_pending() if desktop_actions and not self.settings.restored else []
            self.plugins.scan()
            if desktop_actions:
                self.backup.start()
            if desktop_actions and not self.settings.restored and not self.desktop_actions.get('recoveryPause'):
                self.protection.start()
                self.automation.start()
                self.source_watcher.start()
                # Imports a stopped process left half done (Backend/Archive/journal.py).
                threading.Thread(target=self._recover_imports,name='import-recovery',daemon=True).start()
        except BaseException:
            self.close()
            raise

    def load_imaging(self):
        """Imaging.dll with its threads, and numpy, which takes as long to load as the rest of the core: called once the window is shown."""
        from Core import imaging_native
        imaging_native.set_workers(self.settings.value['workers'])

    def close(self):
        """Извиква се след изход от Qt или при неуспешен старт."""
        if self._closed:
            return
        self.jobs.stop_accepting()
        self.protection.close()
        self.backup.stop()
        self.source_watcher.stop()
        self.automation.shutdown()
        for thread in (self.source_watcher.thread, self.automation.thread):
            if thread and thread.is_alive():
                thread.join()
        with self.jobs.idle:
            self.jobs.idle.wait_for(lambda: not self.jobs.has_running_work())
        self.jobs.pool.shutdown(wait=True)
        self.session.wait_for_analysis()
        self.plugins.shutdown()
        if self._dialogs is not None:
            self._dialogs.shutdown()
        self.viewer.shutdown()
        self.store.close()
        self._closed = True

    def _register_bridge(self):
        self._core_handlers = {
            command: getattr(self, handler)
            for handler, commands in CORE_ROUTES.items()
            for command in commands
        }
        external={**{name:'archive.read' for name in ('python.archive.query','python.archive.facets','python.archive.info','archive.summary')},
                  'python.analysis.result':'analysis.read',
                  'bridge.capabilities':'capabilities.invoke','bridge.capability.call':'capabilities.invoke'}
        overrides={
            'ui.session.get':lambda p:self.session.snapshot(p),
            'ui.session.publish':lambda p:self.session.publish(p),
            'ui.session.resource':lambda p:self.session.resource(p),
            'ui.session.export':lambda p:self.session.export(p),
            'ui.appearance.get':lambda p:self.configuration(),
            'ui.appearance.save':lambda p:save_appearance(self,p),
            'viewer.compare':self.compare_viewer,
            'archive.filtered':lambda p:self.catalog.filtered(p.get('filters',{}),p.get('offset',0),p.get('search',''),p.get('sort')),
            'archive.shared.choices':lambda p:self.shared_sources.choices(p['archiveId']),
            'archive.shared.bind':lambda p:self.shared_sources.bind(p['archiveId'],p['sourceId']),
            'archive.structure.sample':lambda p:self.archive_editor.sample(p['archiveId']),
            'archive.structure.preview':lambda p:self.structure_preview(p),
            'archive.remove':lambda p:self.remove_archive(p),
            'archive.templates.list':lambda p:templates.list_templates(self.settings),
            'archive.templates.save':lambda p:templates.save_user_template(self.settings,p.get('name'),p.get('archive')),
            'archive.templates.delete':lambda p:templates.delete_user_template(self.settings,p.get('id')),
            'archive.structure.example':lambda p:self.structure_example(p),
            'archive.formats.list':lambda p:[dict(id=key,label=group['label']) for key,group in formats.GROUPS.items()],
            'archive.structure.values':lambda p:self.catalog.level_values(str(p.get('archiveId') or ''),p.get('level')),
            'archive.structure.support':lambda p:{f:[dict(id=g,label=formats.GROUPS[g]['label']) for g in ids] for f,ids in formats.unsupported(p.get('accepts'),p.get('fields') or []).items()},
            'archive.metadata.describe':lambda p:self.archive_editor.describe(p['archiveId'],p.get('relativePath','')),
            'archive.metadata.preview':lambda p:self.archive_editor.preview(p['archiveId'],p.get('relativePath',''),p.get('values'),p.get('restructure',False)),
            'archive.metadata.commit':lambda p:self.commit_archive_edit(p),
            'archive.edit.undo':lambda p:self.undo_archive_edit(p),
            'archive.entries.renamePreview':lambda p:self.preview_archive_entries(p,move=False),
            'archive.entries.movePreview':lambda p:self.preview_archive_entries(p,move=True),
            'archive.folder.create':lambda p:self.archive_editor.create_folder(p['archiveId'],p.get('relativePath',''),p.get('name')),
            'archive.paste.setting':lambda p:self.preference('pasteAsk',p.get('ask'),True),
            'clipboard.files.put':lambda p:self.put_clipboard_files(p),
            'clipboard.files.get':lambda p:dict(clipboard.read_files()),
            'archive.entries.delete':lambda p:self.task('archive','Преместване в кошчето',
                lambda cancel,progress:self.archive_editor.delete_selection(p['archiveId'],p['relativePath'],cancel,progress,p.get('confirmed') is True),'important'),
            'archive.source.nights':lambda p:self.source_nights(p['id']),
            'archive.search':lambda p:self.catalog.search.search(p.get('filters',{}),p.get('sort'),p.get('limit',200),p.get('offset',0),p.get('group')),
            'archive.search.facets':lambda p:self.catalog.search.facets(p.get('archiveId')),
            'archive.views.list':lambda p:self.catalog.search.views(),
            'archive.views.save':lambda p:self.catalog.search.save_view(p.get('view')),
            'archive.views.delete':lambda p:self.catalog.search.delete_view(p.get('id')),
            'archive.profiles.get':lambda p:self.astronomer_profiles(),
            'archive.profiles.save':lambda p:self.astronomer_profiles(p.get('active')),
            'archive.sources.list':lambda p:self.source_watcher.list(),
            'archive.sources.dismiss':lambda p:self.source_watcher.dismiss(str(p.get('path',''))),
            'archive.sources.open':lambda p:self.open_source(p),
            'archive.sources.import':lambda p:self.import_source(p),
            'archive.sources.settings':lambda p:self.source_settings(p),
            'archive.sources.watch.answer':lambda p:self.source_watcher.answer(str(p.get('id','')),p.get('accept') is True),
            'archive.import.history':lambda p:self.import_history(),
            'plans.list':lambda p:self.plans.list(),
            'plans.get':lambda p:self.plans.get(p.get('id')),
            'plans.statistics':lambda p:self.plans.statistics(p.get('id'),p.get('split','filter'),p.get('offset',0),p.get('groupId')),
            'plans.save':lambda p:self.plans.save(p.get('plan')),
            'plans.delete':lambda p:self.delete_plan(p),
            'plans.automation.get':lambda p:self.automation.get(p.get('id')),
            'plans.automation.save':lambda p:self.automation.save(p.get('id'),p.get('settings')),
            'plans.automation.run':lambda p:self.automation.run_now(p.get('id'),p.get('confirmed') is True),
            'plans.automation.retry':lambda p:self.automation.retry(p.get('id'),p.get('confirmed') is True,p.get('markDone') is True),
            'plans.automation.stop':lambda p:self.automation.stop(p.get('id')),
            'plans.automation.answer':lambda p:self.automation.answer(p.get('id'),p.get('accept') is True),
            'plans.automation.seen':lambda p:self.automation.seen(p.get('id')),
            'plans.automation.states':lambda p:self.automation.states(),
            'plans.template':lambda p:self.plan_from_template(p),
            'plans.group.save':lambda p:self.plans.save_group(p.get('id'),p.get('group')),
            'plans.group.delete':lambda p:self.plans.delete_group(p.get('id'),p.get('groupId')),
            'plans.items.add':lambda p:self.plans.add_items(p.get('id'),p.get('items'),p.get('groupId','')),
            'plans.items.remove':lambda p:self.plans.remove_items(p.get('id'),p.get('items'),p.get('groupId','')),
            'plans.items.exclusions':lambda p:self.plans.exclusions(p.get('id'),p.get('groupId')),
            'plans.items.exclude':lambda p:self.plans.set_excluded(p.get('id'),p.get('items'),p.get('groupId'),p.get('excluded',True)),
            'plans.files':lambda p:self.plans.files(p.get('id'),p.get('groupId'),p.get('filters'),p.get('sort'),p.get('limit',200),p.get('offset',0)),
            'plans.import':lambda p:self.plan_import(p),
            'plans.paste':lambda p:self.plans.paste(p.get('id'),p.get('groupId',''),p.get('archiveId'),p.get('relativePaths')),
            'plans.paste.files':lambda p:self.plan_paste_files(p),
            'plans.export':lambda p:self.plan_export(p),
            'tools.history.list':lambda p:self.tool_history.list(),
            'tools.history.save':lambda p:self.tool_history.save(p.get('tool'),p.get('files') or [],p.get('state') or {},p.get('name',''),p.get('saved') is True),
            'tools.history.open':lambda p:self.tool_history.get(p.get('id')),
            'tools.history.delete':lambda p:self.tool_history.delete(p.get('id')),
            'tools.programs.list':lambda p:self.tool_programs.list(),
            'tools.programs.add':lambda p:self.tool_programs.add(),
            'tools.programs.update':lambda p:self.tool_programs.update(p.get('id'),p.get('name'),p.get('stacksOnly')),
            'tools.programs.remove':lambda p:self.tool_programs.remove(p.get('id')),
            'tools.programs.run':lambda p:self.tool_programs.run(p.get('id'),p.get('ids') or []),
            'tools.gif.preview':lambda p:self.task('tools','Създаване на GIF',lambda c,r:self.tool_gif.preview(p.get('ids') or [],p.get('align') is not False,p.get('same') is not False,c,r)),
            'tools.gif.save':self.save_gif,
            'tools.solver.solve':lambda p:self.task('tools','Plate solver',lambda c,r:self.tool_solver.solve(str(p.get('id','')),p.get('useHeader') is not False,p.get('write') is True,c,r)),
            'dialog.focus':lambda p:self.dialogs.focus(),
            'diagnostics.database':lambda p:self.database_diagnostics.summary(),
            'diagnostics.database.find':lambda p:self.database_diagnostics.find(p.get('name'),p.get('limit',20)),
            'diagnostics.database.check':lambda p:self.database_diagnostics.check(),
            'diagnostics.database.compact':lambda p:self.compact_database(p),
            'archive.folders.quick':lambda p:dict(recent=[f for f in self.settings.value.get('recentFolders',[]) if Path(f).is_dir()],detected=[d for d in self.source_watcher.list()['detected'] if Path(d['path']).is_dir()]),
            'dialog.cancel':lambda p:self.dialogs.cancel(),
            'archive.sources.choose':lambda p:dict(path=self.dialogs.choose('folder',title=str(p.get('title') or 'Избери папка')) or None),
            'archive.provenance':lambda p:self.provenance(p['id']),
            'bridge.describe':lambda p:self.bridge.describe(),
            'bridge.invoke':lambda p:self.bridge.invoke(p['command'],p.get('parameters',{})),
            'bridge.capabilities':lambda p:dict(capabilities=self.plugins.capabilities()),
            'bridge.capability.call':lambda p:self.plugins.invoke_capability(p['id'],p.get('parameters',{}),p.get('pluginId')),
            'ui.plugins.scan':lambda p:self.scan_plugins(),
            'ui.plugins.toggle':lambda p:self.toggle_plugin(p),
            'ui.plugins.permission':lambda p:self.permission_plugin(p),
            'ui.plugins.install':lambda p:self.install_plugin(),
            'ui.plugins.catalog':lambda p:self.plugin_catalog(),
            'ui.plugins.download':lambda p:self.download_plugin(p['id']),
            'ui.plugins.remove':lambda p:self.remove_plugin(p),
            'ui.plugins.archive':lambda p:self.plugin_archive(p),
            'plugin.call':lambda p:self.plugins.invoke(p['pluginId'],p.get('command',p.get('method')),p.get('parameters',p.get('params',p.get('payload',{})))),
            'plugin.input':lambda p:self.plugins.input(p['pluginId'],p['contributionId'],p['element'],p.get('values',{}),p.get('row'),p.get('context')),
            'plugin.ui.input':lambda p:self.plugins.input(p['pluginId'],p['contributionId'],p['element'],p.get('values',{}),p.get('row'),p.get('context'),p.get('itemId')),
            'plugin.ui.activate':lambda p:self.plugins.activate(p['pluginId'],p['contributionId'],p.get('context',{})),
            'plugin.ui.state':lambda p:dict(plugins=self.plugins.list()),
        }
        for name in ('python.analysis.run','python.analysis.coverage'):
            overrides[name]=lambda p,name=name:self.session.track(name,p,lambda:self._core_call(name,p))
        for name in ('function.image','image.open','viewer.render','viewer.neighbor','viewer.close'):
            overrides[name]=lambda p,name=name:self.shared_viewer(name,p)
        overrides['python.archive.decide']=self.shared_decision
        for name in sorted(set(CORE_COMMANDS)|set(overrides)):
            callback=overrides.get(name) or (lambda p,name=name:self._core_call(name,p))
            self.bridge.register(name,callback,section=name.split('.')[1] if name.startswith('python.') else name.split('.')[0],permission=external.get(name))
    def call(self,method,p=None):
        self.jobs.enter_call()
        try:return self.bridge.invoke(method,p or {})
        finally:self.jobs.leave_call()
    def shared_decision(self,p):
        result=self._core_call('python.archive.decide',p);self.session.decisions(p.get('ids'))
        self.events.emit('decisions.changed',ids=list(p.get('ids') or []),decision=p.get('decision'));return result
    def shared_viewer(self,method,p):
        p=dict(p);snapshot=p.pop('viewState',None)
        with self.viewer_guard:
            current=self.session.channels.get('viewer',{}).get('value',{}).get('document',{})
            if snapshot is not None:
                if not isinstance(snapshot,dict):raise ValueError('Невалиден запазен преглед.')
                self.viewer_state.accept(snapshot,current)
            if method in ('function.image','image.open','viewer.neighbor') or method=='viewer.close' and (not current or current.get('id')==p.get('id') or self.viewer_loading_epoch is not None):
                self.viewer_epoch+=1
            epoch=self.viewer_epoch
            if method in ('function.image','image.open','viewer.neighbor'):self.viewer_loading_epoch=epoch
            elif method=='viewer.close':self.viewer_loading_epoch=None
            if method=='viewer.render':
                if self.viewer_loading_epoch==epoch:raise ValueError('Зарежда се следващият кадър.')
                if current and current.get('id')!=p.get('id'):raise ValueError('Прегледът вече е сменен.')
                patch={k:p[k] for k in ('options','edge','debayer','pattern') if k in p}
                self.viewer_state.update(dict(display=patch),can_debayer=bool(current.get('canDebayer')))
                display=self.viewer_state.display();p.update(display)
                if not current.get('canDebayer'):p.update(debayer=False,pattern='auto')
        try:result=self._core_call(method,p)
        except BaseException:
            with self.viewer_guard:
                if self.viewer_loading_epoch==epoch:self.viewer_loading_epoch=None
            raise
        with self.viewer_guard:
            if epoch!=self.viewer_epoch:return result
            if self.viewer_loading_epoch==epoch:self.viewer_loading_epoch=None
            if method=='viewer.render' and self.session.channels.get('viewer',{}).get('value',{}).get('document',{}).get('id') not in (None,p.get('id')):return result
            if method=='viewer.close':
                with self.session.lock:
                    if self.session.channels.get('viewer',{}).get('value',{}).get('document',{}).get('id')==p['id']:self.session.viewer(closed=True)
            else:
                document=result.get('viewerDocument') or (result if method=='viewer.render' else None)
                if document:self.session.viewer(document)
        return result
    def dispatch(self,request):
        self.jobs.enter_call()
        try:return self.bridge.dispatch(request)
        finally:self.jobs.leave_call()
    def invoke_capability(self,ident,parameters=None,plugin=None):return self.plugins.invoke_capability(ident,parameters or {},plugin)
    def open_program(self,ident):
        program=next((p for p in self.settings.value['programs'] if p['id']==ident),None)
        if not program:raise ValueError('Избери запазена програма от настройките.')
        executable=Path(program['executable'])
        if not executable.is_file() or executable.suffix.lower()!='.exe':raise ValueError('Не е намерен изпълнимият файл на програмата.')
        import subprocess
        subprocess.Popen([str(executable)],cwd=executable.parent)
        return dict(opened=True)
    def scan_plugins(self):self.plugins.scan();return self.configuration()
    def plugin_catalog(self):self.downloads.refresh();return self.configuration()
    def download_plugin(self,ident):self.downloads.install(ident);return self.configuration()
    def toggle_plugin(self,p):
        if type(p.get('enabled')) is not bool:raise ValueError('Невалидно състояние на плъгин.')
        if p['enabled'] and p.get('revision')!=self.plugins.records[p['id']]['uiRevision']:raise ValueError('Прегледай текущата версия на плъгина.')
        self.plugins.toggle(p['id'],p['enabled'],p.get('confirmed',False));return self.configuration()
    def permission_plugin(self,p):self.plugins.allow_ui(p['id'],p['revision'],p['allowed']);return self.configuration()
    def remove_plugin(self,p):self.plugins.remove(p['id'],p.get('confirmed',False));return self.configuration()
    def install_plugin(self):
        folder=self.choose_folder('Избери папка на плъгин с plugin.json');self.plugins.install(folder);return self.configuration()
    def plugin_archive(self,p):
        self.plugins.active(p['id'])
        if not self.plugins.state(p['id']).get('uiAllowed'):raise PermissionError('Първо разреши интерфейса на добавката.')
        contribution=next((c for c in self.plugins.records[p['id']]['contributions'] if c['id']==p['contributionId'] and c['slot']=='archive' and c.get('archiveRoot')),None)
        if not contribution:raise ValueError('Добавката не е заявила отделен архив.')
        ident='plugin-'+p['id']+'-'+contribution['id'];folder=str(self.choose_folder('Избери папка за '+contribution['title']))
        archives=copy.deepcopy(self.settings.value['archives']);entry=next((a for a in archives if a['id']==ident),None)
        if entry:entry['path']=folder
        else:archives.append(dict(id=ident,name=contribution['title'],path=folder,ownerPlugin=p['id']))
        self.save_settings(dict(archives=archives));self.events.emit('plugins.changed');return self.configuration()
    @property
    def dialogs(self):
        if self._dialogs is None:
            from Core.desktop.dialogs import Dialogs
            from Core.desktop.identity import installation_id
            from Backend.Foundation.runtime import ROOT
            # The application window title ends with " · <installation id>"; the dialog opens over it.
            self._dialogs=Dialogs(self.events,' · '+installation_id(ROOT)[:8])
        return self._dialogs
    def configuration(self):
        preferences=copy.deepcopy(self.settings.value['preferences'])
        return dict(preferences=preferences,themes=appearance_themes(),
            languages=[dict(id='bg',locale='bg',name='Български',messages={}),dict(id='en',locale='en',name='English',messages={})],
            plugins=self.plugins.list(),pluginCatalog=self.downloads.list(),catalogProblem=self.downloads.problem,problems=[*self.plugin_update_problems,*self.plugins.problems],pluginUpdateProblems=self.plugin_update_problems,pluginUpdateNotices=self.downloads.update_notices,backgroundDataUrl=self.settings.value.get('backgroundDataUrl'),pluginsFolder=str(self.plugins.folder),icons=self.settings.value.get('icons',[]))
    def bootstrap(self):
        return dict(protocol=1,archives=[dict(a,structure=schema(self.settings,a['id'])) for a in self.settings.value['archives'] if not a.get('hidden') and (not a.get('ownerPlugin') or a['ownerPlugin'] in self.plugins.live)],ui=self.configuration(),activity=self.jobs.snapshot(),problem=None,
            firstArchive=archive_model.needs_first_archive(self.settings.value['archives']))
    def preview_archive_entries(self,p,move,cancel=None,progress=None):
        with self.catalog.operation_lock:
            if move:return self.archive_editor.move_preview(p['archiveId'],p.get('relativePaths') or p['relativePath'],p['targetArchiveId'],p['targetRelativePath'],p.get('copy') is True,p.get('keep') is True,p.get('choices'),cancel,progress)
            return self.archive_editor.rename_preview(p['archiveId'],p['relativePath'],p['formulas'],p['fileFormula'])
    def read_again(self,archives):
        """The files are already moved: neither "Спри" nor an error here may hide that, or its undo step would be lost."""
        for ident in dict.fromkeys(archives):
            try:self.catalog.scan(ident,threading.Event(),lambda *a:None,wait=True)
            except Exception as error:self.events.emit('action.problem',section='archive',message=str(error))
    def commit_archive_edit(self,p):
        def work(cancel,progress):
            plan=self.archive_editor.plans.get(p['token'])
            if not plan:raise ValueError('Направи нов предварителен преглед.')
            archive,target=plan['archive'],plan['targetArchive']
            result=self.archive_editor.commit(p['token'],cancel,progress,p.get('confirmed') is True)
            self.read_again((archive,target))
            return result
        return self.task('archive','Записване на информацията и подреждане на архива',work,'important')
    def undo_archive_edit(self,p):
        """Undo a finished move, rename or paste as copy (ArchiveEditor.undo); a move's result token redoes it."""
        archive,token=str(p.get('archiveId') or ''),str(p.get('token') or '')
        def work(cancel,progress):
            result=self.archive_editor.undo(archive,token,cancel,progress)
            self.read_again((result['archiveId'],result['targetArchiveId']))
            return result
        return self.task('archive','Отмяна на операция в архива',work,'important')
    def archive_state(self,ident):
        """A short index state for the Settings list: unavailable, needsReview, unproven or ok."""
        state=self.catalog.index_status(ident)
        if state.get('state') in ('unavailable','needsReview'):return state['state']
        return 'unproven' if state.get('unproven') else 'ok'
    def take_frames(self,p):
        """Files of another computer's archive are copied into an own archive."""
        return self.task('archive','Изтегляне от другия компютър',lambda cancel,progress:self.catalog.foreign.take(p['archiveId'],set(p['relativePaths']),p['targetArchiveId'],cancel,progress),'important')
    def remove_archive(self,p,owner=None):
        """Explicit removal: forgets the archive and its records. Files on disk are never touched.
        ``owner``: the plugin that added a foreign archive removes it itself."""
        ident=p.get('archiveId')
        if not isinstance(ident,str) or not any(a.get('id')==ident for a in self.settings.value['archives']):raise ValueError('Непознат архив.')
        archive=next(a for a in self.settings.value['archives'] if a['id']==ident)
        if (ident.startswith(('shared-','plugin-')) or archive.get('ownerPlugin') or archive.get('sharedSource')) and not (owner and archive.get('ownerPlugin')==owner and is_foreign(ident)):raise ValueError('Управлява се от плъгина.')
        if p.get('confirmed') is not True:raise ValueError('Потвърди премахването на архива.')
        if is_foreign(ident):self.catalog.foreign.forget(ident)
        with self.catalog.operation_lock,self.catalog.scan_locks.setdefault(ident,threading.Lock()),self.store.db() as db:
            # Its trash entries need the archive to be restored or deleted: never orphan them.
            waiting=db.execute("SELECT COUNT(*) FROM trash WHERE json_extract(manifest,'$.file.archive')=?",(ident,)).fetchone()[0]
            if waiting:raise ValueError(f'В кошчето има {waiting} кадъра от този архив. Възстанови ги или ги изтрий окончателно, преди да премахнеш архива.')
            ids=[r[0] for t in ('files','assets') for r in db.execute(f'SELECT id FROM {t} WHERE archive=?',(ident,))]
            for start in range(0,len(ids),500):
                chunk=ids[start:start+500];marks=','.join('?'*len(chunk))
                for table,column in (('file_fields','file'),('decisions','file'),('prefixes','file'),('measurements','file')):
                    db.execute(f'DELETE FROM {table} WHERE {column} IN ({marks})',chunk)
            removed=db.execute('SELECT (SELECT COUNT(*) FROM files WHERE archive=?)+(SELECT COUNT(*) FROM assets WHERE archive=?)',(ident,ident)).fetchone()[0]
            db.execute('DELETE FROM files WHERE archive=?',(ident,));db.execute('DELETE FROM assets WHERE archive=?',(ident,))
            db.execute('DELETE FROM archive_index WHERE archive=?',(ident,));db.execute('DELETE FROM archive_revision WHERE archive=?',(ident,))
        self.settings.value['archives']=[a for a in self.settings.value['archives'] if a['id']!=ident]
        self.settings.save();self.catalog.browse.cache.pop(ident,None)
        self.events.emit('archive.changed');self.events.emit('archive.summary.changed',archiveId=ident)
        return dict(removed=removed)
    def structure_example(self,p):
        from Backend.Archive.structure import example
        result=example(p.get('structure'),p.get('accepts'))
        result['unsupported']={f:[dict(id=g,label=formats.GROUPS[g]['label']) for g in ids] for f,ids in result['unsupported'].items()}
        return result
    def structure_preview(self,p):
        from Backend.Archive.structure import render
        sample=self.archive_editor.sample(p['archiveId']);layout=validate(p['structure'])
        return dict(names=[render(x['formula'],sample['sample'],sample['sampleName']) for x in layout['levels']]+[render(layout['fileFormula'],sample['sample'],sample['sampleName'])])
    def provenance(self,ident):
        seen=set()
        def visit(ident,depth=0):
            if ident in seen or depth>6:return dict(id=ident,reference=True)
            seen.add(ident)
            if len(seen)>500:return dict(id=ident,truncated=True)
            try:row=self.catalog.record(ident)
            except FileNotFoundError:return dict(id=ident,missing=True,name='Вече не е в активния архив')
            m=row['meta'];parents=m.get('sourceStacks') or m.get('sourceFiles',[])
            return dict(id=ident,name=Path(row['relative']).name,archiveId=row['archive'],relativePath=row['relative'],kind=m.get('kind'),combination=m.get('combination'),nights=m.get('sourceNights') or [m.get('night')],frames=m.get('frames'),exposure=m.get('totalExposure'),sources=[visit(i,depth+1) for i in parents])
        return visit(ident)
    def source_nights(self,ident):
        source=self.catalog.record(ident)['meta'];nights=set(source.get('sourceNights') or [source.get('night')]);ids=set(source.get('sourceFiles',[]));result={}
        for row in self.catalog.browse.get('frames')['rows']:
            m=row['meta']
            if row['id'] in ids or m.get('night') in nights and m.get('object')==source.get('object') and m.get('telescope') in (source.get('telescopes') or [source.get('telescope')]):
                relative=str(Path(row['relative']).parent).replace('\\','/');result[relative]=dict(archiveId='frames',relativePath=relative,name=relative)
        return list(result.values())
    def astronomer_profiles(self,active=None):
        from Backend.Archive import profiles
        if active is not None:
            with self.settings.lock:self.settings.value['astronomerProfiles']=profiles.validate(active);self.settings.save()
        return profiles.describe(self.settings)
    @staticmethod
    def known_folder(path):
        folder=Path(str(path))
        if not folder.is_absolute() or not folder.is_dir():raise ValueError('Папката не е достъпна: '+str(path))
        return folder
    def foreign_archive(self,ident):
        """Shared, plugin or shared-source archives: they keep their own rules (no move, no manual placement)."""
        row=next((a for a in self.settings.value['archives'] if a.get('id')==ident),None)
        if row is None or row.get('sharedSource') or row.get('ownerPlugin') or str(ident).startswith(('shared-','plugin-')):return True
        return bool(self.catalog.shared_sources and self.catalog.shared_sources.get(ident))
    def import_route(self,forced,kind,cache,gather=False):
        """(archiveId, layout) for one previewed file, routed like the import; None when it cannot be
        routed (the import reports that error). Foreign archives get no layout, so nothing is missing."""
        if kind not in cache:
            archives=self.settings.value['archives'];library=calibration.home(archives) if kind in calibration.CALIBRATION else None
            try:ident=library if library and (not forced or gather and forced in {a['id'] for a in calibration.own(archives)}) else forced or archive_model.archive_for(archives,kind)
            except ValueError:ident=None
            known=ident and any(a.get('id')==ident for a in self.settings.value['archives'])
            cache[kind]=(ident,schema(self.settings,ident) if known and not self.foreign_archive(ident) else None) if ident else None
        return cache[kind]
    def create_calibration(self,folder,name='Калибрация'):
        """The archive „Калибрация“: in the folder itself when it is empty, else in a new one inside it."""
        place=self.known_folder(folder)
        if any(place.iterdir()):place=place/name
        made=not place.exists();place.mkdir(exist_ok=True)
        record=archive_model.normalize(dict(id='a-'+uuid.uuid4().hex[:10],name=name,type='frames',path=str(place),template='calibration',
                                            structure=copy.deepcopy(templates.TEMPLATES['calibration']['structure'])))
        try:self.save_settings(dict(archives=[*copy.deepcopy(self.settings.value['archives']),record]))
        except Exception:
            if made:
                try:place.rmdir()  # only while it is empty
                except OSError:pass
            raise
        return record['id']
    @staticmethod
    def image_files(folder,cancel):
        """Images in a folder and its subfolders, without hidden folders and links."""
        from Backend.Fits.images import IMAGES
        found=[]
        for parent,dirs,files in os.walk(folder,followlinks=False):
            if cancel.is_set():raise InterruptedError()
            dirs[:]=[d for d in dirs if not d.startswith('.') and not (Path(parent)/d).is_symlink() and not getattr(Path(parent)/d,'is_junction',lambda:False)()]
            found.extend(str(within(folder,(Path(parent)/n).relative_to(folder).as_posix())) for n in files if Path(n).suffix.lower() in IMAGES and not (Path(parent)/n).is_symlink() and not n.endswith('.coverage.fits'))
        return found
    def paste_mismatches(self,archive,target,found):
        """Files whose own information would sort them outside ``target`` and what would
        change if they stay there. A file that already belongs under it is not listed."""
        from Backend.Archive.editing import route_to_prefix,ROUTING_FIELDS
        from Backend.Archive.structure import destination
        from Backend.Fits.images import metadata
        if self.catalog.is_reference(archive) or self.foreign_archive(archive):return []
        prefix=tuple(target.split('/'))
        neighbors=[r['meta'] for r in self.catalog.query(dict(archive=archive,relative=target))][:200]
        result=[]
        for path in found:
            name=Path(path).name
            try:meta=metadata(Path(path))
            except (OSError,ValueError):continue
            routed=destination(self.settings,archive,meta,name).parts
            if tuple(x.casefold() for x in routed[:len(prefix)])==tuple(x.casefold() for x in prefix):continue
            try:changed=route_to_prefix(self.settings,archive,meta,name,prefix,neighbors)
            except ValueError as error:result.append(dict(name=name,problem=str(error),fields=[]));continue
            result.append(dict(name=name,fields=[dict(name=FIELDS[k],before=meta.get(k),after=changed.get(k)) for k in ROUTING_FIELDS if changed.get(k)!=meta.get(k)]))
        return result
    def clear_drops(self,paths):
        """Files dropped onto the archive wait in Drop/<session>; their import is over, so they go."""
        drops=(Path(self.store.folder)/'Drop').resolve()
        for session in {Path(p).resolve().relative_to(drops).parts[0] for p in paths if Path(p).resolve().is_relative_to(drops)}:
            shutil.rmtree(drops/session,ignore_errors=True)
    def place_imported(self,archive,target,ids,cancel,progress):
        """Move freshly imported files into the folder they were pasted into."""
        with self.catalog.store.db() as db:
            relatives=[r[0] for r in db.execute(f'SELECT relative FROM files WHERE archive=? AND deleted=0 AND id IN ({",".join("?"*len(ids))})',(archive,*ids))]
        try:
            with self.catalog.operation_lock:plan=self.archive_editor.move_preview(archive,relatives,archive,target)
        except ValueError as error:
            if 'вече са на това място' in str(error):return 0
            raise
        result=self.archive_editor.commit(plan['token'],cancel,progress,True)
        self.catalog.scan(archive,cancel,progress,wait=True)
        return result['updated']
    def preference(self,key,value,default):
        """A simple on/off choice kept in the profile; ``value`` None only reads it."""
        with self.settings.lock:
            if value is not None:self.settings.value[key]=value is True;self.settings.save()
            return dict(ask=self.settings.value.get(key,default))
    def put_clipboard_files(self,p):
        """Archive files/folders onto the Windows clipboard. A cut takes the companion files along,
        so nothing of the file stays behind when another program moves it."""
        from Backend.Foundation.branding import companion as companion_path
        paths=[]
        for relative in p.get('relativePaths') or []:
            path=self.catalog.resolve(p['archiveId'],relative)
            if not path.exists():raise FileNotFoundError('Липсва: '+str(relative))
            paths.append(path)
            if p.get('cut') and path.is_file() and companion_path(path).exists():paths.append(companion_path(path))
        if not paths:raise ValueError('Избери файлове или папки.')
        return dict(clipboard.write_files(paths,p.get('cut') is True),paths=[str(x) for x in paths])
    def remember_folder(self,folder,kind='folder'):
        """The last six folders used for an import, newest first, for the quick choice, and the
        import history (Beta 1.3 UI): each folder with the program or telescope it came from."""
        with self.settings.lock:
            recent=[str(folder)]+[f for f in self.settings.value.get('recentFolders',[]) if f.casefold()!=str(folder).casefold()]
            self.settings.value['recentFolders']=recent[:6]
            history=[dict(path=str(folder),kind=str(kind or 'folder')[:20],time=time.time())]
            history+=[h for h in self.settings.value.get('importHistory',[]) if isinstance(h,dict) and str(h.get('path','')).casefold()!=str(folder).casefold()]
            self.settings.value['importHistory']=history[:6];self.settings.save()
    def _recover_imports(self):
        try:
            done=self.catalog.recover_imports()
        except Exception as error:
            self.events.emit('action.problem',id='import-recovery',message=f'Възстановяването на прекъснат внос не успя: {error}');return
        if done['recorded']:
            self.events.emit('plans.notify',id='import-recovery',text=f"Прекъснатият внос е довършен: записани са {done['recorded']} вече копирани файла.",kind='notice')
        for problem in done['problems'][:5]:
            self.events.emit('action.problem',id='import-recovery',message=f"Прекъснат внос, {problem['path']}: {problem['problem']}")
        self.catalog.verify_later()  # copies recorded before a stop and not yet read back from the disk

    def import_history(self):
        """The import history for "Внеси файлове ▾ → История"; folders that are gone are left out."""
        return [h for h in self.settings.value.get('importHistory',[]) if isinstance(h,dict) and Path(str(h.get('path',''))).is_dir()]
    def open_source(self,p):
        """Detect a source folder (chosen now, given, or announced) and keep its plan for import."""
        from Backend.Archive.sources import layouts,importer
        path=p.get('path') or self.dialogs.choose('folder',title={'seestar':'Папка на Seestar (MyWorks)','dwarf':'Папка на Dwarf','asiair':'Папка на ASIAIR','nina':'Папка с кадри от N.I.N.A.','siril':'Работна папка на Siril','vaonis':'Папка на Vespera / Stellina'}.get(p.get('kind'),'Папка за внасяне'))
        if not path:return dict(cancelled=True)
        kind=p.get('kind') or 'auto'
        path=self.known_folder(path);self.remember_folder(path,kind)
        def work(cancel,progress):
            progress(0,1,'Разпознаване на източника')
            plan=layouts.detect(path,kind)
            if plan.get('kind') and plan['kind']!=kind:self.remember_folder(path,plan['kind'])
            if not plan['groups']:raise ValueError('В папката няма файлове за внасяне.')
            return importer.summary(plan,self.source_plans.add(plan))
        return self.task('archive','Преглед на източника',work,'important')
    def import_source(self,p):
        from Backend.Archive.sources import importer
        plan=self.source_plans.get(p.get('token'));options=p.get('options') or {}
        importer.options_of(options)
        if options.get('clean') or (importer.PRESETS.get(options.get('preset')) or {}).get('clean'):
            if p.get('confirmed') is not True:raise ValueError('Почистването на източника изисква потвърждение.')
        def work(cancel,progress):
            result=importer.run(self.catalog,plan,options,cancel,progress);self.source_plans.drop(p.get('token'));return result
        return self.task('archive','Внасяне от '+plan['label'],work,'important')
    @property
    def database_diagnostics(self):
        from Backend.Archive.diagnostics import DatabaseDiagnostics
        return self.__dict__.setdefault('_database_diagnostics',DatabaseDiagnostics(self.catalog))
    def compact_database(self,p):
        if p.get('confirmed') is not True:raise ValueError('Свиването на базата изисква потвърждение.')
        return self.task('archive','Свиване на базата данни',lambda c,r:self.database_diagnostics.compact(c,r),'important')
    def delete_plan(self,p):
        result=self.plans.delete(p.get('id'),p.get('confirmed'));self.automation.remove(p.get('id'));return result
    def plan_import(self,p):
        paths=self.dialogs.choose('files',title='Добави файлове към плана')
        if not paths:return dict(cancelled=True)
        return self.task('archive','Внасяне в плана',lambda c,r:self.plans.import_files(p.get('id'),list(paths),p.get('target'),c,r,p.get('groupId','')),'important')
    def plan_paste_files(self,p):
        """Beta 1.3 UI: files from Explorer pasted into a project. Files already in an archive only join the
        project; the others are imported into the archive first (as with "Добави файлове")."""
        paths=[str(x) for x in (p.get('paths') or []) if isinstance(x,str)]
        if not paths:raise ValueError('Няма нищо за поставяне.')
        plan,group=p.get('id'),p.get('groupId','')
        inside,outside=self.plans.archived(paths)
        def work(cancel,progress):
            report=dict(imported=0,duplicates=0,errors=[],skipped=[],linked=0)
            by_archive={}
            for archive,relative in inside:by_archive.setdefault(archive,[]).append(relative)
            for archive,relatives in by_archive.items():report['linked']+=self.plans.paste(plan,group,archive,relatives)['pasted']
            if outside:
                found=self.plans.import_files(plan,outside,p.get('target'),cancel,progress,group)
                report.update(imported=found['imported'],duplicates=found['duplicates'],errors=found['errors'],skipped=found['skipped'])
            return report
        return self.task('archive','Поставяне в проекта',work,'important')
    def plan_from_template(self,p):
        """Beta 1.3 UI: a new automated project from a ready scheme (stacking with checks)."""
        from Backend.Plans import flow
        scheme=flow.template(p.get('template'))
        plan=self.plans.save(dict(type='auto',name=p.get('name'),description=p.get('description','')))
        group=self.plans.save_group(plan['id'],dict(name=p.get('materials') or 'Материали',kind='manual'))
        for block in scheme['blocks']:
            if block['type']=='use' and not block['settings']['group']:block['settings']['group']=group['id']
        self.plans.save(dict(id=plan['id'],materials=group['id']))
        self.automation.save(plan['id'],dict(enabled=False,askStart=True,flow=scheme))
        return self.plans.get(plan['id'])
    def plan_export(self,p):
        """Copy plan files to a chosen folder, or to a saved program's folder and open it."""
        program=None
        if p.get('programId'):
            program=next((x for x in self.settings.value['programs'] if x['id']==p['programId']),None)
            if not program:raise ValueError('Избери запазена програма от настройките.')
            folder=self.plans.program_folder(p.get('id'),program)
        else:
            folder=p.get('folder') or self.dialogs.choose('folder',title='Избери папка за пренасяне')
            if not folder:return dict(cancelled=True)
        def work(cancel,progress):
            result=self.plans.export(p.get('id'),folder,cancel,progress,p.get('items'),p.get('groupId'),p.get('format','original'))
            if program:self.open_program(program['id']);result['program']=program['name']
            return result
        return self.task('archive','Пренасяне от плана',work,'important')
    def source_settings(self,p):
        from Backend.Archive.sources.detect import validate_watch,validate_network
        with self.settings.lock:
            if 'watchFolders' in p:
                folders = validate_watch(p['watchFolders'])
                for folder in folders:
                    if folder.get('path'):
                        self.protection.check_separate(folder['path'])
                self.settings.value['watchFolders'] = folders
            if 'telescopeShares' in p:self.settings.value['telescopeShares']=validate_network(p['telescopeShares'])
            self.settings.save()
        return self.source_watcher.list()
    def task(self,section,title,work,tier='normal',*,on_update_cancel=None,on_skip=None):
        return self.jobs.submit(section,title,work,tier,on_update_cancel=on_update_cancel,on_skip=on_skip)
    def wait_task(self,started):
        while True:
            with self.jobs.lock:task=dict(self.jobs.tasks[started['taskId']])
            if task['state']=='completed':return task['result']
            if task['state']=='blocked':raise ValueError(task['problem'])
            if task['state']=='cancelled':raise InterruptedError('Задачата е спряна.')
            time.sleep(.1)
    def _source(self, archive):
        entry = self.settings.archive(archive)
        if self.catalog.is_reference(archive) or self.shared_sources.get(archive):
            raise ValueError('Провери външния архив ръчно.')
        root = Path(entry['path']).resolve(strict=True)
        stat = root.stat()
        if not root.is_dir() or not stat.st_ino:
            raise ValueError('Липсва идентификатор на папката.')
        return hashlib.sha256(json.dumps([archive,str(root),stat.st_dev,stat.st_ino]).encode()).hexdigest()

    def _frame_source(self, ids):
        if not ids or any(i.startswith('shared-') for i in ids):
            return None
        # Една заявка за цялата селекция. При повторно измерване Quality проверява
        # размера и времето на всеки файл преди да използва стария резултат.
        with self.store.db() as db:
            rows = db.execute('''SELECT f.archive, count(*) FROM json_each(?) j
                LEFT JOIN files f ON f.id=j.value AND f.deleted=0
                GROUP BY f.archive ORDER BY f.archive''',(json.dumps(ids),)).fetchall()
        if any(not archive for archive,_ in rows):
            return None
        sources = [(self._source(archive),n) for archive,n in rows]
        return hashlib.sha256(json.dumps(sources).encode()).hexdigest()

    def start_analysis(self, p, retry=None):
        from Backend.Analysis.psf import detection_settings
        ids = list(p['ids'])
        force, kind, detector = p.get('force',False), p.get('kind','frames'), p.get('detector')
        recovery = None
        if not force and kind == 'frames':
            detection_settings(detector)
            try:
                source = self._frame_source(ids)
            except (ValueError,OSError):
                source = None
            if source:
                recovery = dict(version=1,kind='frames',ids=ids,source=source,detector=detector)
        if retry is not None and (not recovery or source != p['source']):
            raise ValueError('Провери дали са достъпни същите архиви и кадри.')
        def work(cancel,progress):
            if retry is not None and self._frame_source(ids) != p['source']:
                raise ValueError('Източникът на кадрите е променен по време на изчакването.')
            return self.quality.run(ids,cancel,progress,force,kind,detector)
        return self.jobs.submit('analysis','Отчет за качество',work,recovery=recovery,retry=retry)

    def recover_task(self, ident):
        with self.jobs.lock:
            _, kind, data = self.jobs.pending.get(ident,('',0,{}))
        if kind in (1,2):
            return self.start_index(data['archive'],kind==2,retry=ident,expected=data['source'])
        if kind == 3:
            return self.start_analysis(dict(ids=data['ids'],detector=data.get('detector'),
                                            source=data['source']),retry=ident)
        raise ValueError('Тази операция изисква ръчна проверка.')

    def ensure_index(self,archive):
        with self.jobs.lock:
            if any(k in (1,2) and d['archive']==archive for _,k,d in self.jobs.pending.values()):
                return
        key=(archive,self.settings.archive(archive)['path'])
        if key in self.index_started:return
        self.index_started.add(key)
        if not self.catalog.index_status(archive)['building']:self.start_index(archive)
    def start_index(self,archive,verify=False,*,retry=None,expected=None):
        with self.index_guard:
            existing=self.index_tasks.get(archive)
            if existing and not existing.get('done'):
                if retry is not None:
                    raise ValueError('Архивът вече се проверява.')
                if verify and not existing['verify']:
                    with self.jobs.lock:
                        if existing['record']:
                            existing['record']['verify']=True
                            ident=existing['taskId']
                            self.jobs._record(ident,self.jobs.tasks[ident]['title'],existing['record'])
                        existing['verify']=True
                return dict(taskId=existing['taskId'])
            try:
                record=dict(version=1,kind='index',archive=archive,verify=bool(verify),source=self._source(archive))
            except (ValueError,OSError):
                if retry is not None:raise
                record=None
            if retry is not None and record['source'] != expected:
                raise ValueError('Папката на архива е променена. Провери я ръчно.')
            control=dict(verify=bool(verify),done=False,record=record);self.index_tasks[archive]=control
            def check_source():
                if self._source(archive) != expected:
                    raise ValueError('Папката на архива е променена по време на изчакването.')
            def work(cancel,progress):
                try:
                    while True:
                        full=control['verify']
                        options = dict(check_source=check_source) if retry is not None else {}
                        result=self.catalog.scan(archive,cancel,progress,verify=full,wait=True,**options)
                        with self.index_guard:
                            if not full and control['verify']:continue
                            control['done']=True;return result
                finally:
                    with self.index_guard:control['done']=True
            try:
                started=self.jobs.submit('archive','Проверка и допълване на архивната информация',work,'ambient',
                                  on_skip=lambda:control.update(done=True),recovery=record,retry=retry)
            except Exception:
                control['done']=True
                raise
            control['taskId']=started['taskId'];return started
    def choose_folder(self,title):
        path=self.dialogs.choose('folder',title=title)
        if not path:raise InterruptedError('Изборът е отменен.')
        return Path(path)
    def save_islands(self,value):
        """Patch only layout preferences; never change archive paths or indices."""
        import math,re
        if not isinstance(value,dict) or value.get('version')!=1 or not isinstance(value.get('sections'),dict):raise ValueError('Невалидна подредба.')
        if set(value['sections'])-{'archive','analysis','preparation'}:raise ValueError('Непознат основен изглед.')
        layout=dict(version=1,sections={})
        for key,section in value['sections'].items():
            if not isinstance(section,dict) or not isinstance(section.get('order'),list) or not isinstance(section.get('panels'),dict) or len(section['order'])>32:raise ValueError('Невалидни панели.')
            order=section['order']
            if any(not isinstance(i,str) or not re.fullmatch(r'[a-z0-9_-]{1,64}',i) for i in order) or len(order)!=len(set(order)):raise ValueError('Невалидни имена на панели.')
            panels={}
            for ident in order:
                p=section['panels'].get(ident,{})
                if not isinstance(p,dict):raise ValueError('Невалиден размер.')
                span=p.get('span',24);height=p.get('height')
                if isinstance(span,bool) or not isinstance(span,(int,float)) or not math.isfinite(span):raise ValueError('Невалидна ширина.')
                panels[ident]=dict(span=max(3,min(24,round(span))))
                if height is not None:
                    if isinstance(height,bool) or not isinstance(height,(int,float)) or not math.isfinite(height):raise ValueError('Невалидна височина.')
                    panels[ident]['height']=max(140,min(2400,round(height)))
            if order:layout['sections'][key]=dict(order=order,panels=panels)
        with self.settings.lock:
            self.settings.value['preferences']['islands']=layout;self.settings.save()
        return dict(layout=layout)
    def set_ui_preferences(self,preferences):
        with self.settings.lock:
            next_value=copy.deepcopy(preferences)
            next_value.update(validate_appearance({k:v for k,v in next_value.items() if k in APPEARANCE_FIELDS}))
            next_value.setdefault('islands',copy.deepcopy(self.settings.value['preferences'].get('islands',dict(version=1,sections={}))))
            self.settings.value['preferences']=next_value
    def _core_call(self, method, p):
        handler = self._core_handlers.get(method)
        if handler is not None:
            return handler(method, p)
        if method.startswith(('ui.plugins.','plugin.open')):raise ValueError('Старите плъгини не се зареждат в Python версията. Подготвен е само новият вход/изход.')
        raise ValueError('Неподдържана команда в новата версия: '+method)

    def _application_command(self, method, p):
        if method=='app.bootstrap':
            for a in self.settings.value['archives']:
                if a.get('path') and not a.get('hidden'):self.ensure_index(a['id'])
            return self.bootstrap()
        if method in ('plugin.archives',):return dict(archives=self.bootstrap()['archives'])
        if method=='ui.plugins.folder':
            if not self.plugins.folder.is_dir():raise ValueError('Папката ще се създаде при първото инсталиране на плъгин.')
            os.startfile(self.plugins.folder);return dict(opened=True)
        if method=='resources.read':return self.resources()
        if method=='debug.logs.folder':os.startfile(self.store.folder);return dict(opened=True)
        raise ValueError('Неподдържана команда: '+method)

    def _settings_command(self, method, p):
        if method=='ui.layout.save':return self.save_islands(p.get('layout'))
        if method in ('ui.load','ui.cancelPreview','ui.plugins.scan'):return self.configuration()
        if method=='ui.save':
            if 'archives' in p:self.save_settings(p)
            else:self.set_ui_preferences(p['preferences']);self.settings.save()
            self.events.emit('ui.appearance.changed')
            return dict(self.configuration(),archives=copy.deepcopy(self.settings.value['archives']))
        if method=='ui.background.choose':
            from PIL import Image
            import base64
            path=self.dialogs.choose('file',title='Избери фон',filetypes=[('Изображения','*.png *.jpg *.jpeg')])
            if not path:return None
            with Image.open(path) as image:
                image=image.convert('RGB');image.thumbnail((3840,2160));output=io.BytesIO();image.save(output,'JPEG',quality=88)
            url='data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode();self.settings.value['backgroundDataUrl']=url;self.settings.save()
            return dict(fileName=Path(path).name,dataUrl=url)
        if method=='python.settings.get':return self.settings.value
        if method=='data.location.get':
            from Backend.Foundation import datalocation
            return dict(folder=str(self.store.folder),pending=datalocation.pending(),lastError=datalocation.last_error())
        if method=='data.location.choose':
            from Backend.Foundation import datalocation
            try:path=self.choose_folder('Избери папка за базата данни')
            except InterruptedError:return dict(cancelled=True)
            if not path:return dict(cancelled=True)
            self.protection.check_separate(path)
            return datalocation.request_move(path,self.settings.value['archives'])
        if method=='data.location.default':
            from Backend.Foundation import datalocation
            return datalocation.request_default(self.settings.value['archives'])
        if method=='python.settings.choose':
            kind=p['kind'];value=str(self.choose_folder('Избери папка')) if kind!='executable' else self.dialogs.choose('file',title='Избери програма',filetypes=[('Програма','*.exe')])
            return dict(path=value)
        if method=='python.settings.save':return self.save_settings(p)
        if method=='python.settings.import':return self.import_settings()
        if method in ('ui.storage','debug.open'):return dict(openSettings=True,archives=self.bootstrap()['archives'])
        if method=='customization.catalog':return dict(archives=self.bootstrap()['archives'],telescopes=sorted({r['meta']['telescope'] for a in self.settings.value['archives'] for r in self.catalog.browse.get(a['id'])['rows']}),states={a['id']:self.archive_state(a['id']) for a in self.settings.value['archives']},problem=None)
        if method=='customization.folder.choose':return dict(path=str(self.choose_folder('Избери архив')))
        if method=='customization.locations.save':self.save_settings(dict(archives=p['archives']));return dict(archives=self.bootstrap()['archives'])
        if method=='customization.formula.preview':
            from Backend.Archive.formulas import display
            return dict(text=display(p['formula'],'M16_0001.fit',dict(headers={'OBJECT':'M16','EXPTIME':10,'NCOMBINE':30,'DATE-OBS':'2026-10-22T20:15:00'},telescope='S50',frames=30,totalExposure=300)))
        if method=='ui.icon.choose':return self.choose_icon()
        raise ValueError('Неподдържана команда: '+method)

    def _archive_command(self, method, p):
        if method=='archive.list':
            if self.shared_sources.get(p['archiveId']):return self.shared_sources.listing(p['archiveId'],p)
            if not self.catalog.is_reference(p['archiveId']):self.catalog.root(p['archiveId'])
            self.ensure_index(p['archiveId'])
            return self.catalog.listing(p['archiveId'],p.get('relativePath',''),int(p.get('offset',0)),p.get('search',''),max(1,int(p.get('limit',100))))
        if method=='archive.navigation':
            if self.shared_sources.get(p['archiveId']):
                page=self.shared_sources.listing(p['archiveId'],dict(p, search='', offset=0))
                return dict(relativePath=page['relativePath'],totalFolders=page['directFolders'],offset=0,entries=[entry for entry in page['entries'] if entry['kind']=='folder'],problem=None)
            entries=self.catalog.listing_menu(p['archiveId'],p.get('relativePath',''))
            return dict(relativePath=p.get('relativePath',''),totalFolders=len(entries),offset=0,entries=entries,problem=None)
        if method=='archive.rows':
            result=[]
            for item in p.get('requests',p.get('rows',[])):
                try:
                    archive, relative = item['archiveId'], item['relativePath']
                    if self.shared_sources.get(archive):
                        entry = self.shared_sources.entry_metadata(archive, relative)
                    else:
                        path = None if is_foreign(archive) else self.catalog.resolve(archive, relative)
                        entry = self.catalog.entry(archive, relative.replace('\\','/'), path)
                    result.append(dict(item, **{k:entry[k] for k in ('bytes','modified','info','details')}))
                except (OSError,ValueError) as error:result.append(dict(**item,bytes=None,modified=None,info={},details=dict(kind='folder',frames=None,totalExposure=None,problem=str(error),building=False,stale=True)))
            return result
        if method=='archive.summary':
            if self.shared_sources.get(p['archiveId']):return self.shared_sources.summary(p['archiveId'],p)
            return self.catalog.summary(p['archiveId'],p.get('relativePath',''))
        if method in ('archive.summary.refresh','python.archive.scan'):
            archive=p.get('archiveId','frames')
            if self.shared_sources.get(archive):
                def refresh_shared(cancel, progress):
                    if cancel.is_set():raise InterruptedError('Задачата е спряна.')
                    progress(0,1,'Обновяване на запазения каталог от хоста')
                    self.shared_sources.refresh(archive)
                    if cancel.is_set():raise InterruptedError('Задачата е спряна.')
                    return dict(self.shared_sources.summary(archive,p),shared=True)
                started=self.task('archive','Обновяване на споделения архив',refresh_shared,'ambient')
                return self.wait_task(started) if method=='archive.summary.refresh' else started
            started=self.start_index(archive)  # a refresh looks for new files; headers are read only for those
            if method=='archive.summary.refresh':self.wait_task(started);return self.catalog.summary(archive,p.get('relativePath',''))
            return started
        if method=='archive.audit':
            def audit(c,r):
                errors=[];files=verified=skipped=0
                for a in self.settings.value['archives']:
                    if a.get('hidden') or is_foreign(a['id']):skipped+=1;continue  # the files of another computer are checked there
                    checked=self.catalog.scan(a['id'],c,r,verify=True);files+=checked['files'];errors.extend(checked['errors'])
                    verified+=checked.get('verified',0)
                    if checked.get('unavailable') or checked.get('needsReview'):
                        errors.append(dict(path=a.get('name') or a['id'],problem='Архивът е недостъпен или липсват файлове.'))
                import datetime as dt
                rows=self.catalog.query();result=dict(fits=sum(Path(row['relative']).suffix.lower() in FITS for row in rows),photos=sum(Path(row['relative']).suffix.lower() not in FITS for row in rows),files=files,verified=verified,skipped=skipped,issues=len(errors),examples=[dict(path=e['path'],reason=e['problem']) for e in errors],problems=[],savedUtc=dt.datetime.now(dt.timezone.utc).isoformat(),reportPath=str(self.store.folder/'archive-check.json'))
                atomic_json(self.store.folder/'archive-check.json',result);self.audit=result;return result
            return self.wait_task(self.task('archive','Внимателна проверка на целия архив',audit,'important'))
        if method=='archive.audit.status':return self.audit
        if method=='archive.audit.open':os.startfile(self.store.folder/'archive-check.json');return dict(opened=True)
        if method in ('archive.summary.stop','archive.read.stop'):return dict(requested=True)
        if method=='archive.tag.set':
            # Beta 1.3 UI: tag by file ids or by folder paths (all files below them).
            if p.get('ids') is not None and not isinstance(p.get('ids'),list):raise ValueError('Невалиден списък с файлове.')
            if p.get('ids'):ids=[str(i) for i in p['ids']]
            else:
                paths=[str(x) for x in (p.get('relativePaths') or [])]
                if not paths or not p.get('archiveId'):raise ValueError('Избери папка или файлове за етикета.')
                ids=self.catalog.tag_ids(str(p['archiveId']),paths)
            if len(ids)<=200:return self.catalog.set_tag(ids,p.get('tag'))
            return self.task('archive','Етикет за данните',lambda c,r:self.catalog.set_tag(ids,p.get('tag'),progress=r,cancel=c),'important')
        if method in ('archive.import','archive.import.preview'):
            # Beta 1.3 UI: preview -> "what are you importing" dialog -> import with a tag per file.
            from Backend.Archive import tags as tag_model
            previews=self.__dict__.setdefault('import_previews',tag_model.ImportPreviews())
            if method=='archive.import' and p.get('token') is not None:
                import re
                raw=p.get('tags') or {}
                if not isinstance(raw,dict):raise ValueError('Невалидни етикети за внасяне.')
                raw_places=p.get('placements') or {}
                if not isinstance(raw_places,dict):raise ValueError('Невалидни ръчни стойности.')
                entry=previews.take(p['token']);paths=entry['paths']
                chosen={paths[int(i)]:t for i,t in raw.items() if re.fullmatch(r'\d+',str(i)) and int(i)<len(paths) and t}
                # "Къде да отиде?": placements come by file index, like the tags; values are checked per file.
                places={paths[int(i)]:v for i,v in raw_places.items() if re.fullmatch(r'\d+',str(i)) and int(i)<len(paths) and v}
                # Resolve tags and placements against the original indices before filtering.
                if 'indices' in p:
                    try:paths=previews.selected_paths(entry,p['indices'])
                    except ValueError:
                        previews.put_back(p['token'],entry)
                        raise
                def run(c,r):
                    try:result=self.catalog.import_files(paths,c,r,forced_archive=entry['archiveId'],context=entry.get('context') or None,tags=chosen,mode=p.get('mode'),placements=places,gather=not entry.get('target'))
                    finally:
                        # The native picker uses original files, never delete their enclosing session.
                        if 'indices' not in p:self.clear_drops(paths)
                    # Pasted into a folder and "Остави тук": move the new files there; their headers follow the folder.
                    if p.get('keepHere') is True and entry.get('target') and result['imported']:
                        # The import itself succeeded; a folder that cannot take them is only reported.
                        try:result['placed']=self.place_imported(entry['archiveId'],entry['target'],result['imported'],c,r)
                        except ValueError as error:result['placeProblem']=str(error)
                    # "Какво внасяш?" → Проект: the new files join a project that takes files by hand.
                    if p.get('planId') and result['imported']:
                        self.plans.add_items(str(p['planId']),[dict(source='files',id=i) for i in result['imported'] if isinstance(i,str) and len(i)==32])
                    return result
                try:return self.task('archive','Внасяне в архива',run,'important',
                                     on_skip=lambda:previews.put_back(p['token'],entry))
                except Exception:previews.put_back(p['token'],entry);raise
            if method=='archive.import.preview':
                if 'fromToken' in p:
                    entry=previews.take(p['fromToken'],consume=False)
                    selected=previews.selected_paths(entry,p.get('indices'))
                    collect=lambda cancel,progress:(selected,Path(selected[0]).parent.name)
                elif p.get('paths'):
                    # Files and folders pasted from Explorer or dropped onto the archive.
                    from Backend.Fits.images import IMAGES as IMAGES_
                    given=[Path(str(x)) for x in p['paths'] if str(x)][:10000]
                    if not given or not all(x.is_absolute() and x.exists() for x in given):raise ValueError('Някои от поставените файлове липсват.')
                    def collect(cancel,progress):
                        found=[]
                        for item in given:
                            found.extend(self.image_files(item,cancel) if item.is_dir() else [str(item)] if item.suffix.lower() in IMAGES_ else [])
                            progress(len(found),max(1,len(found)),'Откриване на файловете за внасяне')
                        # A folder and one of its files can arrive together in the same drop.
                        found=list(dict.fromkeys(map(Path,found)))
                        return list(map(str,found)),given[0].parent.name if len(given)>1 else given[0].name
                elif p.get('folder'):
                    from Backend.Fits.images import IMAGES
                    folder=self.known_folder(p.get('path')) if p.get('path') else self.choose_folder('Внеси папка с изображения (включително подпапките)')
                    if not folder:return dict(cancelled=True)
                    self.remember_folder(folder)
                    def collect(cancel,progress):
                        progress(0,1,'Откриване на файловете за внасяне')
                        return self.image_files(Path(folder),cancel),Path(folder).name
                else:
                    chosen_paths=self.dialogs.choose('files',title='Внеси кадри',filetypes=[('Астрономически изображения','*.fit *.fits *.fts *.fz *.png *.jpg *.jpeg *.tif *.tiff')])
                    if not chosen_paths:return dict(cancelled=True)
                    collect=lambda cancel,progress:(list(chosen_paths),Path(chosen_paths[0]).parent.name)
                def preview(cancel,progress):
                    found,source=collect(cancel,progress)
                    if not found:raise ValueError('Няма изображения за внасяне.')
                    context=tag_model.clean_context(p.get('context'))
                    target=str(p.get('targetRelativePath') or '').replace('\\','/').strip('/') if p.get('archiveId') else ''  # a folder chosen by hand
                    progress(0,1,'Преглед на кадрите');routes={}
                    groups=tag_model.preview_groups(found,context=context,route=lambda kind:self.import_route(p.get('archiveId'),kind,routes,not target))
                    # What the UI may offer per reached archive: copy/move. Manual placement follows `missing`
                    # per file, which foreign archives never report.
                    targets={ident:dict(move=self.catalog.import_mode(ident,'move')=='move' and not self.foreign_archive(ident)) for ident in {r[0] for r in routes.values() if r}}
                    mismatches=self.paste_mismatches(p['archiveId'],target,found) if target else []
                    return dict(token=previews.add(found,p.get('archiveId'),context,target or None),source=source,count=len(found),groups=groups,targets=targets,
                                target=target,mismatches=mismatches[:100],mismatchCount=len(mismatches))
                return self.task('archive','Преглед на файловете за внасяне',preview,'important')
            if p.get('folder'):
                from Backend.Fits.images import IMAGES
                folder=self.choose_folder('Внеси папка с изображения (включително подпапките)')
                def import_folder(cancel,progress):
                    paths=[]
                    for parent,dirs,files in os.walk(folder,followlinks=False):
                        if cancel.is_set():raise InterruptedError()
                        dirs[:]=[d for d in dirs if not d.startswith('.') and not (Path(parent)/d).is_symlink() and not getattr(Path(parent)/d,'is_junction',lambda:False)()]
                        paths.extend(str(within(folder,(Path(parent)/n).relative_to(folder).as_posix())) for n in files if Path(n).suffix.lower() in IMAGES and not (Path(parent)/n).is_symlink() and not n.endswith('.coverage.fits'))
                        progress(len(paths),max(1,len(paths)),'Откриване на файловете за внасяне')
                    return self.catalog.import_files(paths,cancel,progress,forced_archive=p.get('archiveId'),mode=p.get('mode'),gather=True)
                return self.task('archive','Внасяне на папка в архива',import_folder,'important')
            paths=self.dialogs.choose('files',title='Внеси кадри',filetypes=[('Астрономически изображения','*.fit *.fits *.fts *.fz *.png *.jpg *.jpeg *.tif *.tiff')])
            if not paths:return dict(cancelled=True)
            return self.task('archive','Внасяне в архива',lambda c,r:self.catalog.import_files(list(paths),c,r,forced_archive=p.get('archiveId'),mode=p.get('mode'),gather=True),'important')
        if method=='python.archive.query':
            rows=self.catalog.query(p.get('filters',{}),slim=True);return dict(rows=[self.row(r) for r in rows],statistics=self.catalog.totals(rows))
        if method=='python.archive.facets':
            archive=p.get('filters',{}).get('archive','frames')
            rows=self.catalog.query(dict(archive=archive),slim=True) if self.shared_sources.get(archive) else self.catalog.browse.get(archive)['rows']
            return {key:sorted({r['meta'].get(key,'') for r in rows if r['meta'].get(key)}) for key in ('telescope','object','night')}
        if method=='python.archive.rename':return self.catalog.rename(p['archiveId'],p['relativePath'],p['name'])
        if method=='python.archive.info':return self.catalog.record(p['id'])
        if method=='python.archive.decide':
            result=self.catalog.decide(p['ids'],p['decision'])
            selected_ids=set(p['ids'])
            for report in self.quality.results.values():
                for frame in report['frames']:
                    if frame['id'] in selected_ids:frame['decision']=p['decision']
            return result
        if method=='python.archive.trash':return self.task('archive','Преместване в кошчето',lambda c,r:self.catalog.trash(p['ids'],p.get('confirmed',False)),'important')
        if method in ('analysis.trash.list','python.trash.list'):return self.catalog.trash_list()
        if method in ('analysis.trash.restore','python.trash.restore'):return self.catalog.restore(p['id'])
        if method=='python.trash.empty':return self.catalog.empty_trash(p.get('confirmed',False))
        if method=='python.trash.preview':
            import zipfile
            entry=next((t for t in self.catalog.trash_list() if t['id']==p['id']),None)
            if not entry:raise ValueError('Непознат кадър в кошчето.')
            if entry.get('kind')=='source':
                stored=self.store.folder/'Trash'/entry['zip'];os.startfile(stored if stored.is_dir() else self.store.folder/'Trash');return dict(opened=True)
            from Backend.Foundation.runtime import digest
            if entry.get('storage')=='folder':  # kept in its archive (Р1 б): shown where it lies, never copied or removed
                if entry['state']=='purging':raise ValueError('Кадърът се изтрива окончателно.')
                stored=self.catalog._trash_image(entry,self.catalog._trash_folder(entry))
                if stored.is_symlink() or stored.is_junction():raise ValueError('Невалиден запис в кошчето.')
                if digest(stored)!=entry['hash']:raise ValueError('Кадърът в кошчето е повреден.')
                return self.viewer.open(stored,can_navigate=False,display_name=entry['originalName'])
            folder=self.store.folder/'TrashPreview';folder.mkdir(exist_ok=True);target=folder/(entry['id']+Path(entry['originalName']).suffix)
            if not target.exists():
                with target.open('xb') as output,zipfile.ZipFile(within(self.store.folder/'Trash',entry['zip'])) as archive,archive.open(archive.namelist()[0]) as source:shutil.copyfileobj(source,output,4*1024*1024)
            if digest(target)!=entry['hash']:target.unlink();raise ValueError('Проблем при разархивирането на прегледа.')
            try:return self.viewer.open(target,can_navigate=False,display_name=entry['originalName'])
            finally:target.unlink(missing_ok=True)
        if method=='archive.pending':
            folder=self.store.folder/'Recovery';items=[p for p in folder.iterdir() if p.suffix!='.json'] if folder.exists() else []
            return dict(count=len(items),bytes=sum(p.stat().st_size for p in items),folder=str(folder),message='Записът не е завършен. Запазени са възстановителни копия в папката на приложението.' if items else None)
        if method=='archive.pending.open':
            folder=self.store.folder/'Recovery';folder.mkdir(exist_ok=True);os.startfile(folder);return dict(opened=True)
        if method=='archive.disk':return self.disk(p.get('archiveId','frames'))
        raise ValueError('Неподдържана команда: '+method)

    def _analysis_command(self, method, p):
        if method=='python.analysis.thumbnail':return self.viewer.thumbnail(p['id'])
        if method=='python.analysis.qualityConfig':
            import math
            defaults=dict(threshold=20,weights=dict(fwhm=1,fwhmY=1,roundness=1,stars=1,background=1))
            if set(p)-{'config'}:raise ValueError('Непозната настройка за качество.')
            if 'config' in p:
                config=p['config']
                if not isinstance(config,dict) or set(config)!={'threshold','weights'}:raise ValueError('Невалидна настройка за качество.')
                threshold=config['threshold'];weights=config['weights']
                if type(threshold) not in (int,float) or not math.isfinite(threshold) or not 0<=threshold<=100:raise ValueError('Прагът трябва да е от 0 до 100%.')
                if not isinstance(weights,dict) or set(weights)!=set(defaults['weights']) or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=10 for v in weights.values()) or not any(weights.values()):raise ValueError('Задай тежести от 0 до 10, като поне една е различна от нула.')
                with self.settings.lock:self.settings.value['analysisQuality']=copy.deepcopy(config);self.settings.save()
                self.events.emit('analysis.quality.changed')
            return dict(config=copy.deepcopy(self.settings.value.get('analysisQuality',defaults)))
        if method=='python.analysis.presets':
            if 'presets' in p:
                presets=p['presets']
                if not isinstance(presets,list) or len(presets)>30 or any(not isinstance(v,dict) or set(v)-{'id','name','x','y','columns'} or not all(isinstance(v.get(k),str) and 0<len(v[k])<=100 for k in ('id','name','x','y')) or not isinstance(v.get('columns'),list) or len(v['columns'])>40 or any(not isinstance(k,str) or len(k)>60 for k in v['columns']) for v in presets):raise ValueError('Невалидни пресети на диаграмата.')
                with self.settings.lock:self.settings.value['analysisPresets']=copy.deepcopy(presets);self.settings.save()
            return dict(presets=self.settings.value.get('analysisPresets',[]))
        if method=='python.analysis.history':return self.quality.history()
        if method=='python.analysis.save':return self.quality.save(p['id'],p['name'])
        if method=='python.analysis.delete':return self.quality.delete(p['id'])
        if method=='python.analysis.run':return self.start_analysis(p)
        if method=='python.analysis.coverage':return self.task('analysis','Маска на покритието',lambda c,r:self.quality.coverage(p['resultId'],c,r,p.get('ids')),'normal')
        if method=='python.analysis.coverage.attach':return self.quality.attach_coverage(p['resultId'],p['stackId'])
        if method=='python.analysis.export':return self.export_report(p)
        if method=='python.analysis.result':return self.quality.load(p['id'],bool(p.get('compact')))
        raise ValueError('Неподдържана команда: '+method)

    def save_gif(self, p):
        # The folder is chosen here, before the task starts, like the other folder choices.
        folder = None
        if p.get('target') == 'folder':
            folder = self.dialogs.choose('folder', title='Къде да се запише GIF-ът')
            if not folder:
                return dict(cancelled=True)
        return self.task('tools', 'Запис на GIF', lambda c, r: self.tool_gif.save(
            p.get('ids') or [], p.get('edge', 640), p.get('fps', 8), p.get('align') is not False, p.get('same') is not False,
            p.get('crop'), p.get('timestamp') is not False, p.get('pingpong') is True, p.get('target', 'frames'),
            str(p.get('plan') or ''), folder, c, r))

    def open_viewer(self, p, comparison=False):
        if p.get('id','').startswith('shared-'):
            row=self.catalog.record(p['id'])
            return self.shared_sources.open(row['archive'],row['relative'],comparison=comparison)
        if not p.get('id') and self.shared_sources.get(p.get('archiveId')):
            return self.shared_sources.open(p['archiveId'],p['relativePath'],comparison=comparison)
        path=self.catalog.path(p['id']) if p.get('id') else self.catalog.resolve(p['archiveId'],p['relativePath'])
        nearby = None
        if not comparison and 'nearby' in p:
            ids = p['nearby']
            if not isinstance(ids, list) or len(ids) > 10 or any(not isinstance(i, str) or not 0 < len(i) <= 128 for i in ids):
                raise ValueError('Невалиден списък със съседни кадри.')
            nearby = []
            for ident in ids:
                if ident.startswith('shared-') or not self.catalog.here(ident):
                    continue
                try:
                    nearby.append(self.catalog.path(ident))
                except (OSError, ValueError):
                    pass
        return self.viewer.open(path,p.get('id'),comparison=comparison,nearby=nearby)

    def compare_viewer(self, p):
        action = p.get('action')
        if action == 'open':
            original_id = p.get('sourceFrameId')
            if original_id:
                source = self.viewer.get(original_id)
                delta = p.get('delta',0)
                if type(delta) is not int or delta not in (-1,0,1):
                    raise ValueError('Невалидна посока за сравнение.')
                if delta:
                    adjacent = self.viewer.adjacent_path(source,delta)
                    return self.viewer.open(adjacent,comparison=True) if adjacent is not None else dict(opened=False)
                return self.viewer.open(source['path'], source['sourceId'], source['canNavigate'], source['name'], comparison=True)
            return self.open_viewer(p, comparison=True)
        if action == 'close':
            return self.viewer.close(p['id'],comparison=True)
        if action not in ('render','pixel','header','neighbor'):
            raise ValueError('Непозната команда за сравнение.')
        if not self.viewer.get(p['id']).get('comparison'):
            raise ValueError('Изображението не е от работното пространство за сравнение.')
        return self._viewer_command('viewer.'+action,p)

    def _viewer_command(self, method, p):
        if method in ('function.image','image.open'):return self.open_viewer(p)
        if method=='viewer.render':return self.viewer.render(p['id'],p.get('options',{}),p.get('edge',1600),p.get('debayer'),p.get('pattern'))
        if method=='viewer.pixel':return self.viewer.pixel(p['id'],p['x'],p['y'])
        if method=='viewer.header':return self.viewer.header(p['id'])
        if method=='viewer.close':return self.viewer.close(p['id'])
        if method=='viewer.neighbor':return self.viewer.neighbor(p['id'],p['delta'])
        if method=='viewer.presented':return dict(accepted=True)
        raise ValueError('Неподдържана команда: '+method)

    def _activity_command(self, method, p):
        if method=='python.task':
            with self.jobs.lock:
                task=self.jobs.tasks.get(p['id'])
                if not task:raise ValueError('Непозната задача.')
                return {k:v for k,v in task.items() if k!='cancel'}
        if method in ('activity.stop','python.task.cancel'):return self.jobs.cancel(p.get('taskId',p.get('id')))
        if method in ('activity.pause','activity.resume'):
            return self.jobs.pause(p.get('taskId',p.get('id')), method == 'activity.pause')
        if method=='activity.state':return self.jobs.snapshot()
        if method=='activity.dismiss':return self.jobs.dismiss()
        raise ValueError('Неподдържана команда: '+method)

    def row(self,r):
        return {**{k:v for k,v in r['meta'].items() if k not in ('headers','sourceFiles')},'id':r['id'],'archiveId':r['archive'],'relativePath':r['relative'],'name':Path(r['relative']).name,'added':r['added'],'size':r['size'],'decision':r.get('decision')}
    def save_settings(self,p,*,window_changes=None):
        archives=copy.deepcopy(p.get('archives',self.settings.value['archives']));programs=copy.deepcopy(p.get('programs',self.settings.value['programs']))
        for archive in archives:
            old=next((a for a in self.settings.value['archives'] if a.get('id')==archive.get('id')),None)
            if old and old.get('ownerPlugin') and old.get('path')!=archive.get('path'):
                runtime=self.plugins.live.get(old['ownerPlugin'],{})
                if any(self.jobs.tasks.get(ident,{}).get('state')=='running' for ident in runtime.get('tasks',())):
                    raise ValueError('Изчакай активната задача на плъгина преди смяна на архивната папка.')
        ids=set();roots=[];markers=[]
        for a in archives:
            if not isinstance(a.get('id'),str) or a['id'] in ids:raise ValueError('Повторен или невалиден архив.')
            ids.add(a['id'])
            archive_model.validate_storage(archive_model.normalize(a,strict=True))
            allowed=a.get('accepts')
            if allowed is not None and (not isinstance(allowed,list) or any(not isinstance(g,str) or g not in formats.GROUPS for g in allowed)):raise ValueError('Непозната група формати.')
            if allowed==[]:raise ValueError('Избери поне един формат.')
            if 'template' in a and not (isinstance(a['template'],str) and (a['template'] in templates.TEMPLATES or a['template'].startswith('user-'))):raise ValueError('Непознат шаблон.')
            if a['type'] not in archive_model.TYPES:raise ValueError('Избери готов тип на архива.')
            a['structure']=validate(a.get('structure'),a['type'])
            previous=next((old for old in self.settings.value['archives'] if old['id']==a['id']),None)
            self.shared_sources.validate(a,previous)
            if a.get('path'):
                root=Path(a['path']).resolve()
                if not root.is_dir():raise ValueError('Папката на архива не съществува: '+str(root))
                program_owned=a['storage']=='program' and root!=Path(archive_model.PROGRAM_ARCHIVES).resolve() and root.is_relative_to(Path(archive_model.PROGRAM_ARCHIVES).resolve())
                if not program_owned and (root.is_relative_to(ROOT) or ROOT.is_relative_to(root) or root==Path(root.anchor)):raise ValueError('Избери архивна папка извън програмата.')
                data=self.store.folder.resolve()
                if root.is_relative_to(data) or data.is_relative_to(root):raise ValueError('Архивът не може да е в папката с базата данни.')
                if any(root.is_relative_to(r) or r.is_relative_to(root) for r in roots):raise ValueError('Архивите трябва да са в отделни папки, които не са вложени една в друга.')
                self.protection.check_separate(root)
                roots.append(root)
                marker=read_json(archive_marker(root,'archive'),{})
                a['identity']=marker.get('id') or a.get('identity') or uuid.uuid4().hex
                markers.append((archive_marker(root,'archive'),dict(id=a['identity'],version=1)))
                a['path']=str(root)
        ids=set()
        for program in programs:
            if not program.get('id'):program['id']=uuid.uuid4().hex
            if program['id'] in ids:raise ValueError('Повторен идентификатор на програма.')
            ids.add(program['id'])
            exe=Path(program.get('executable',''))
            if not exe.is_file() or exe.suffix.lower()!='.exe':raise ValueError('Липсва изпълним .exe файл за '+program.get('name','програмата'))
            if program.get('workingFolder'):self.workflow.validate_folder(program['workingFolder'],archives=archives,create=False)
        aliases=p.get('aliases',self.settings.value['aliases'])
        if not isinstance(aliases,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in aliases.items()):raise ValueError('Имената на телескопите трябва да са текстови двойки.')
        workers=max(1,min(os.cpu_count() or 1,int(p.get('workers',self.settings.value['workers']))));memory=max(128,min(65536,int(p.get('memoryMb',self.settings.value['memoryMb']))))
        with self.catalog.operation_lock, self.settings.lock:
            previous = self.settings.value.copy()
            try:
                if 'preferences' in p:self.set_ui_preferences(p['preferences'])
                if window_changes is not None:
                    self.settings.value.update(window_changes)
                self.settings.value.update(archives=archives,programs=programs,aliases=aliases,
                    workers=workers,memoryMb=memory)
                for path,value in markers:atomic_json(path,value)
                self.settings.save()
            except Exception:
                self.settings.value.clear()
                self.settings.value.update(previous)
                raise
        self.jobs.dispatch();self.load_imaging()
        self.catalog.browse.cache.clear();self.events.emit('archive.changed')
        for a in archives:
            if a.get('path') and not a.get('hidden'):self.start_index(a['id'])
        return self.settings.value
    def import_settings(self):
        path=self.dialogs.choose('file',title='Избери settings.json от старата C# програма · Library',filetypes=[('Настройки','*.json')])
        if not path:return dict(cancelled=True)
        old=read_json(Path(path),{})
        for a,key in zip(self.settings.value['archives'][:3],['FramesArchiveFolder','StacksArchiveFolder','PhotosArchiveFolder']):a['path']=old.get(key,'')
        self.settings.value['aliases']=old.get('TelescopeAliases',{})
        for p in old.get('ProcessingPrograms',[]):
            self.settings.value['programs'].append(dict(id=uuid.uuid4().hex,name=p.get('Name','Програма'),executable=p.get('ExecutablePath',p.get('Executable','')),workingFolder=p.get('WorkingFolder','')))
        ui=read_json(Path(path).parent/'Ui'/'settings.json',{})
        if ui.get('preferences'):self.set_ui_preferences(ui['preferences'])
        self.settings.save();return self.settings.value
    def export_report(self,p):
        result=self.quality.results[p['resultId']];fmt=p.get('format','csv')
        target=self.dialogs.choose('save',title='Запази отчет',defaultextension='.'+fmt,filetypes=[('Отчет','*.'+fmt)])
        if not target:return dict(cancelled=True)
        if fmt=='json':atomic_json(Path(target),result,'frames')
        elif fmt=='csv':
            from Backend.Analysis.saved import write_csv
            write_csv(result,target)
        else:raise ValueError('Поддържани отчети: CSV и JSON.')
        return dict(path=target)
    def choose_icon(self):
        import base64
        from PIL import Image
        path=self.dialogs.choose('file',title='Добави икона',filetypes=[('Икони','*.png *.jpg *.jpeg *.ico *.bmp')])
        if not path:return None
        if Path(path).stat().st_size>5*1024**2:raise ValueError('Иконата трябва да е до 5 MB.')
        with Image.open(path) as image:
            image=image.convert('RGBA');image.thumbnail((128,128));stream=io.BytesIO();image.save(stream,'PNG')
        result=dict(fileName=uuid.uuid4().hex+'.png',dataUrl='data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode(),name=Path(path).name)
        self.settings.value.setdefault('icons',[]).append(result);self.settings.save();return result
    def disk(self,archive):
        if source := self.shared_sources.get(archive):
            disk = self.shared_sources.request("disk", id=source["id"])
            groups = self.shared_sources.folder_groups(archive, source["id"])
            return dict(disk, archiveBytes=groups[""]["bytes"] if groups is not None else None,
                        reading=False, skipped=False, problem=None)
        if self.catalog.is_reference(archive):return None  # its files may lie on many drives
        try:
            root=self.catalog.root(archive);usage=shutil.disk_usage(root)
            return dict(name=root.anchor,volume=root.anchor,totalBytes=usage.total,freeBytes=usage.free,archiveBytes=self.catalog.browse.group(archive)['bytes'],reading=False,skipped=False,problem=None)
        except (ValueError,OSError):return None
    def resources(self):
        return self.sampler.read()

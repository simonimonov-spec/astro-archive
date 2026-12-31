"""Versioned plugin input/output contract. No legacy plugins are loaded."""
from dataclasses import dataclass, field
from typing import Any, Callable
import json, re
from Core.native import contract
from Core.protocol import data_only

ELEMENT_ID=re.compile(r'^[a-zA-Z][a-zA-Z0-9_-]{0,63}$')
UI_TYPES={'button','frames','table','list','text','select','checkbox','number','input','textarea','chart','group','metric','console','image'}
SLOTS={'archive','tool','tool-activity','analysis-tools','viewer-tools','settings','customization','header','anchor'}
# Beta 1.3 UI: "Анализ" and "Подготовка" became the Tools panel. Older manifests keep working.
OLD_SLOTS={'analysis':'tool','preparation':'tool','preparation-activity':'tool-activity'}
# Named points in the core UI where an approved plugin may add or replace a
# declarative block. Without an active plugin the core markup stays unchanged.
INSIDE=('append','prepend','replace');AROUND=INSIDE+('before','after')
# `replace` hides only the core children of the anchor while the plugin block
# has content; the anchor element itself keeps its core visibility rules.
SIBLING=('before','after')
ANCHORS={
    'header.actions':SIBLING,'archive.heading':INSIDE,'archive.actions':AROUND,'archive.layout':SIBLING,
    'archive.sidebar':INSIDE,'archive.navigation':SIBLING,'archive.summary':AROUND,'archive.toolbar':INSIDE,
    'archive.empty':INSIDE,'archive.footer':INSIDE,'archive.location':AROUND,
    'viewer.sidebar':INSIDE,'settings.appearance':INSIDE,
}
PRESENTATIONS=('panel','inline','bare')
THEME_COLORS=('background','surface','surface-raised','surface-hover','border','text','muted','accent','accent-surface','on-accent','success','warning','error','error-surface')
THEME_SIZES={'radius':(0,32),'space':(2,24),'font-size':(10,22)}
SETTINGS_TABS=('appearance','customization','plugins','language','diagnostics')

# The rules themselves are in Core.dll (Rust/Core/src/contracts.rs); the constants above stay for the
# manager and the interface. Plugins are Python objects: data_only turns them into checked JSON first.

def theme_tokens(value,scope='plugin'):
    """Validated design tokens; only CSS custom properties, never selectors or CSS text."""
    data_only(value);return contract('theme',value,scope=scope if isinstance(scope,str) else None)

def ui_actions(actions):
    """Fixed follow-up actions a plugin response may ask the UI to perform."""
    data_only(actions);return contract('actions',actions)

def automation_block(value):
    """Beta 1.3 UI: an automation block a capability offers. The core runs it with the
    operations block-start, block-status and block-cancel and knows nothing else about it."""
    return contract('block',value)   # from the JSON manifest

def contribution_layout(c):
    """Validate the optional anchor placement of a manifest contribution."""
    contract('layout',{k:c[k] for k in ('slot','anchor','mode','presentation','archiveIds') if k in c} if isinstance(c,dict) else c)

def ui_document(elements):
    """Declarative data only: fixed controls, no markup, scripts or arbitrary URLs."""
    data_only(elements,2_000_000)
    contract('document',elements)
    def pictures(items):   # PNG data is decoded here, with Pillow; Core.dll checked everything else
        import base64,io
        from PIL import Image
        for e in items:
            if e['type']=='group':pictures(e.get('children',[]))
            if e['type']=='image' and 'assetId' not in e:
                with Image.open(io.BytesIO(base64.b64decode(e.get('value','').split(',',1)[1],validate=True))) as picture:
                    if picture.format!='PNG' or picture.width*picture.height>4000000:raise ValueError('Прекалено голямо изображение.')
    pictures(elements)
    return json.loads(json.dumps(elements))   # a copy of plain data, several times faster than deepcopy

def ui_values(elements,values):
    if not isinstance(values,dict):raise ValueError('Невалидни стойности от UI.')
    data_only(values,300_000);contract('values',values,elements=elements);return values

@dataclass(frozen=True)
class Request:
    plugin:str
    command:str
    parameters:dict[str,Any]=field(default_factory=dict)
    version:int=1

class PluginGateway:
    VERSION=1
    def __init__(self,settings):
        self.settings=settings
        self.commands={}
    def register(self,plugin:str,command:str,handler:Callable):
        if not plugin or not command.startswith(plugin+'.') or command in self.commands:raise ValueError('Невалидна или повторена команда на плъгин.')
        self.commands[command]=(plugin,handler)
    def call(self,request:Request):
        if request.version!=self.VERSION:raise ValueError('Неподдържана версия на плъгин интерфейса.')
        if not self.settings.value['approvedPluginPermissions'].get(request.plugin):raise PermissionError('Плъгинът няма разрешение от потребителя.')
        record=self.commands.get(request.command)
        if not record or record[0]!=request.plugin:raise ValueError('Непозната команда на плъгин.')
        return record[1](request.parameters)

"""Навигация и операции в двете дървета на групите."""
from PySide6.QtCore import Qt, QMimeData
from PySide6.QtGui import QDrag, QKeySequence
from PySide6.QtWidgets import QTreeWidget, QAbstractItemView, QInputDialog, QMenu, QMessageBox
from Interface.worker import background


class GroupTree(QTreeWidget):
    def __init__(self,owner,local=False):
        super().__init__()
        self.owner = owner
        self.local = local
        self.plans = owner.app.plans
        self.busy = False
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setAutoExpandDelay(650)
        self.hint = 'Влачи за преместване · Ctrl за копие · Ctrl + клик за обединяване'
        self.setToolTip(self.hint)
        if not local:
            self.setContextMenuPolicy(Qt.CustomContextMenu)
            self.customContextMenuRequested.connect(self.menu)

    def ref(self,item):
        if self.local:
            return self.owner.ident, item.data(0,Qt.UserRole)['id'] if item else ''
        if not item:
            return None,''
        plan,group = item.data(0,Qt.UserRole)
        return plan,group or ''

    def selection(self):
        items = self.selectedItems()
        if len(items)==1 and self.currentItem() is not None:
            return [self.ref(self.currentItem())]
        return [self.ref(item) for item in items]

    def remember(self,move):
        sources = self.selection()
        if len(sources)==1:
            self.plans.group_clipboard = (sources[0],move)
            self.setToolTip(('Изрязано' if move else 'Копирано')+' · '+self.selectedItems()[0].text(0)+' · Ctrl+V за поставяне')

    def paste(self,target):
        clip = getattr(self.plans,'group_clipboard',None)
        if clip:
            self.transfer(clip[0],target,clip[1],clip)

    def transfer(self,source,target,move,clip=None):
        if source[1] and not target[0]:
            target = source[0],''
        if not source[1] and target[1]:
            QMessageBox.information(self,'Групи','Постави основна група на основното ниво.')
            return
        if source[1] and source[0]!=target[0]:
            if QMessageBox.question(self,'Между групи',
                    'Условията ще се прилагат към кадрите на новата група. Архивните файлове остават на място. Да продължа?')!=QMessageBox.Yes:
                return
        self.run('move' if move else 'copy',[source],target,clip=clip)

    def combine(self,split,refs=None,source=None):
        sources = [source] if source else self.selection()
        if (split and len(sources)!=1) or (not split and len(sources)<2):
            return
        title = 'Разделяне' if split else 'Обединяване'
        text = 'Име на новата група'
        if split:
            text = 'Общо име за избраните и останалите' if refs is not None else 'Общо име за групите по филтър'
        name,ok = QInputDialog.getText(self,title,text+' · запазват се само връзки към текущите файлове')
        if ok and name.strip():
            self.run('split' if split else 'merge',sources,name=name.strip(),refs=refs)

    def run(self,action,sources,target=None,name='',refs=None,clip=None):
        if self.busy:
            return
        self.busy = True
        def done(result):
            self.busy = False
            if action=='move' and clip and clip is getattr(self.plans,'group_clipboard',None):
                self.plans.group_clipboard = None
                self.setToolTip(self.hint)
            if self.local:
                self.owner.reload()
                self.owner.changed.emit()
                if result.get('created'):
                    self.owner._note(f"Нови групи · {len(result['created'])}")
            else:
                self.owner.selected = result['plan']
                self.owner.refresh()
        def failed(message):
            self.busy = False
            QMessageBox.warning(self,'Групи',message)
        background(lambda:self.plans.organize(action,sources,target,name,refs),done,failed)

    def actions_for(self,menu,item):
        n = len(self.selectedItems())
        target = self.ref(item)
        menu.addAction('Копирай\tCtrl+C',lambda:self.remember(False)).setEnabled(n==1)
        menu.addAction('Изрежи\tCtrl+X',lambda:self.remember(True)).setEnabled(n==1)
        menu.addAction('Постави\tCtrl+V',lambda:self.paste(target)).setEnabled(bool(getattr(self.plans,'group_clipboard',None)))
        menu.addSeparator()
        menu.addAction('Обедини в нова група…',lambda:self.combine(False)).setEnabled(n>=2)
        menu.addAction('Раздели по филтър…',lambda:self.combine(True)).setEnabled(n==1)
        menu.addSeparator()

    def menu(self,point):
        item = self.itemAt(point)
        if item and (not item.isSelected() or len(self.selectedItems())==1):
            self.setCurrentItem(item)
        menu = QMenu(self)
        self.actions_for(menu,item)
        menu.exec(self.viewport().mapToGlobal(point))
        menu.deleteLater()

    def keyPressEvent(self,event):
        if event.matches(QKeySequence.Copy):
            self.remember(False)
        elif event.matches(QKeySequence.Cut):
            self.remember(True)
        elif event.matches(QKeySequence.Paste):
            self.paste(self.ref(self.currentItem()))
        elif event.key()==Qt.Key_Escape:
            self.plans.group_clipboard = None
            self.setToolTip(self.hint)
            self.clearSelection()
        else:
            super().keyPressEvent(event)

    def startDrag(self,actions):
        sources = self.selection()
        if len(sources)!=1:
            return
        self.drag_source = sources[0]
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData('application/x-astro-group',b'group')
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction | Qt.MoveAction,Qt.MoveAction)
        drag.deleteLater()

    def dragEnterEvent(self,event):
        if event.source() is self:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self,event):
        if event.source() is not self:
            event.ignore()
            return
        item = self.itemAt(event.position().toPoint())
        if item:
            self.scrollToItem(item)
        event.setDropAction(Qt.CopyAction if event.modifiers() & Qt.ControlModifier else Qt.MoveAction)
        event.accept()

    def dropEvent(self,event):
        if event.source() is not self:
            event.ignore()
            return
        target = self.ref(self.itemAt(event.position().toPoint()))
        move = not (event.modifiers() & Qt.ControlModifier)
        event.setDropAction(Qt.MoveAction if move else Qt.CopyAction)
        event.accept()
        self.transfer(self.drag_source,target,move)

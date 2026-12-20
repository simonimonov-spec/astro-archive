"""All native dialogs belong to one dedicated GUI thread, never HTTP workers."""
import json, os, queue, subprocess, threading
from concurrent.futures import Future
from Backend.Foundation.runtime import ROOT


def native_dialog(executable, kind, options, started=None):
    """Run the launcher's Windows dialog. ``started`` receives the process so it can be cancelled."""
    process = subprocess.Popen([str(executable), '--native-dialog'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        cwd=executable.parent)
    if started:
        started(process)
    stdout, _ = process.communicate(json.dumps(dict(kind=kind, options=options), ensure_ascii=False))
    if not stdout.strip() and process.returncode:
        return [] if kind == 'files' else ''  # the dialog was cancelled from Astro Archive
    response = json.loads(stdout)
    if process.returncode or 'error' in response:
        raise RuntimeError(response.get('error', 'Native dialog failed'))
    return response['value']

class Dialogs:
    def __init__(self, events=None, owner=''):
        self.events, self.owner = events, owner
        self.current = None  # dict(process, title) while a Windows dialog waits for the user
        self.ready = Future()
        self.queue=queue.Queue();self.thread=threading.Thread(target=self.loop,daemon=True,name='AstroArchive-dialogs');self.thread.start()
    def loop(self):
        executable = ROOT / 'AstroArchive.exe'
        if os.name == 'nt' and executable.is_file():
            self.ready.set_result(None)
            # The portable Python distribution has no Tcl/Tk. The .exe provides
            # Windows dialogs on its own STA thread, using bounded JSON pipes.
            while True:
                kind, options, future = self.queue.get()
                if kind is None:return
                title = options.get('title') or ''
                def started(process, title=title):self.current = dict(process=process, title=title)
                self.emit('dialog.opened', kind=kind, title=title)
                try:future.set_result(native_dialog(executable, kind, dict(options, owner=self.owner), started))
                except BaseException as error:future.set_exception(error)
                finally:
                    self.current = None
                    self.emit('dialog.closed', kind=kind)
            return
        try:
            import tkinter as tk
            from tkinter import filedialog
            root=tk.Tk();root.withdraw()
        except Exception as error:
            self.ready.set_exception(error)
            return
        self.ready.set_result(None)
        def pump():
            try:
                kind,options,future=self.queue.get_nowait()
                if kind is None:
                    root.destroy()
                    return
                try:
                    root.attributes('-topmost',True)
                    value={'folder':filedialog.askdirectory,'files':filedialog.askopenfilenames,'file':filedialog.askopenfilename,'save':filedialog.asksaveasfilename}[kind](parent=root,**options)
                    future.set_result(value)
                except BaseException as error:future.set_exception(error)
            except queue.Empty:pass
            root.after(50,pump)
        pump();root.mainloop()
    def emit(self, name, **payload):
        if self.events is not None:self.events.emit(name, **payload)
    def shutdown(self):
        self.queue.put((None, None, None))
        self.thread.join()

    def choose(self,kind,**options):
        self.ready.result()
        if not self.thread.is_alive():
            raise RuntimeError('Услугата за диалози е спряна.')
        future=Future();self.queue.put((kind,options,future));return future.result()
    def focus(self):
        """Bring the waiting dialog to the front (its window has the requested title)."""
        current = self.current
        if not current or not current['title']:return dict(focused=False)
        from Core.desktop.single_instance import activate
        return dict(focused=bool(activate(current['title'])))
    def cancel(self):
        """Close the waiting dialog as if the user pressed Cancel."""
        current = self.current
        if not current:return dict(cancelled=False)
        current['process'].terminate()
        return dict(cancelled=True)

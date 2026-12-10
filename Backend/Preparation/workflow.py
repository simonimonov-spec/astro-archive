"""Copy-only export of archive files to a folder (used by projects and plugins)."""
from __future__ import annotations
import json, os, shutil
from pathlib import Path
from Backend.Foundation.runtime import ROOT, digest
from Backend.Fits.images import component
from Backend.Preparation.artifacts import Artifacts

class Workflow:
    def __init__(self,catalog,jobs=None):self.catalog=catalog;self.store=catalog.store;self.artifacts=Artifacts(self.store,catalog.events)
    def record(self,ident):return self.artifacts.record(ident) if ident.startswith('data-') else self.catalog.record(ident)
    def path(self,ident):return self.artifacts.path(ident) if ident.startswith('data-') else self.catalog.path(ident)
    def validate_folder(self,folder,archives=None,create=True):
        folder=Path(folder).resolve()
        if folder==Path(folder.anchor) or folder.is_relative_to(ROOT) or ROOT.is_relative_to(folder):raise ValueError('Избери отделна работна папка извън програмата.')
        for a in archives if archives is not None else self.catalog.settings.value['archives']:
            if not a['path']:continue
            root=Path(a['path']).resolve()
            if folder.is_relative_to(root) or root.is_relative_to(folder):raise ValueError('Работната папка не може да съвпада с архив или негов родител.')
        if create:folder.mkdir(parents=True,exist_ok=True)
        return folder
    def export(self,ids,folder,cancel,progress,format='original'):
        import numpy as np
        from astropy.io import fits
        from PIL import Image
        from Backend.Fits.images import pixels
        folder=self.validate_folder(folder);copied=[]
        for n,ident in enumerate(dict.fromkeys(ids),1):
            if cancel.is_set():raise InterruptedError()
            source=self.path(ident);stem=component(self.record(ident).get('name',source.stem));stem=Path(stem).stem
            if ident.startswith('data-') and format!='original':raise ValueError('Отчетите се изнасят в собствения им формат. Избери „Оригинален формат“.')
            extension=source.suffix if format=='original' else '.'+format
            target=folder/(stem+extension)
            if target.exists():target=folder/(stem+'-'+ident[:8]+extension)
            if target.exists():raise FileExistsError('Изходният файл вече съществува.')
            owned=False
            try:
                descriptor=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,'O_BINARY',0));owned=True
                with os.fdopen(descriptor,'wb') as output:
                    if format=='original':
                        with source.open('rb') as src:shutil.copyfileobj(src,output,4*1024*1024)
                    elif format=='fits':
                        data,header,_=pixels(source,dtype=None)
                        if data.ndim==3:data=np.moveaxis(data,-1,0)
                        fits.PrimaryHDU(data,header=fits.Header(header)).writeto(output)
                    elif format in ('tiff','png'):
                        data,_,_=pixels(source,dtype=None)
                        integral=bool(np.all(np.isfinite(data)) and data.min()>=0 and np.all(data==np.floor(data)))
                        if data.ndim==3:
                            if not integral or data.max()>255:raise ValueError('Цветните PNG/TIFF се изнасят без загуба само при стойности 0…255. За научни цветни данни избери FITS/NPZ или оригинал.')
                            image=Image.fromarray(data.astype(np.uint8))
                        elif format=='tiff':
                            converted=data.astype(np.float32)
                            if not np.all((data==converted)|(~np.isfinite(data)&~np.isfinite(converted))):raise ValueError('Този TIFF float32 би загубил точност. Избери оригинал, FITS или NPZ.')
                            image=Image.fromarray(converted)
                        else:
                            if not integral or data.max()>65535:raise ValueError('PNG без загуба изисква целочислени монохромни стойности 0…65535. Използвай FITS за други данни.')
                            image=Image.fromarray(data.astype(np.uint16))
                        image.save(output,format='TIFF' if format=='tiff' else 'PNG')
                    elif format=='npz':
                        data,header,_=pixels(source,dtype=None);np.savez_compressed(output,image=data,header=json.dumps(header,default=str))
                    else:raise ValueError('Неподдържан формат за изображения.')
                if format=='original' and digest(target)!=digest(source):raise OSError('Копието не съвпада.')
                copied.append(str(target))
            except BaseException:
                # Only this export's newly created target can be removed.
                if owned:target.unlink(missing_ok=True)
                raise
            progress(n,len(ids),'Изнасяне на работни копия')
        self.store.history('export',ids=ids,files=copied,format=format);return dict(files=copied)

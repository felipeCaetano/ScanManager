import io, os, sys, tempfile, threading, hashlib, time, xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlparse, urljoin
from PIL import Image
from PySide6.QtCore import Qt, QObject, QThread, Signal, Slot
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLabel,QListWidget,QListWidgetItem,QComboBox,QLineEdit,QFileDialog,QMessageBox,QSplitter,QScrollArea,QGroupBox,QFormLayout,QCheckBox)

@dataclass
class Scanner:
    name: str
    kind: str
    address: str
    uid: str = ''

def discover():
    result=[]
    if sys.platform=='win32':
        import pythoncom, win32com.client
        pythoncom.CoInitialize()
        try:
            manager=win32com.client.Dispatch('WIA.DeviceManager')
            for d in manager.DeviceInfos:
                if int(d.Type)==1:
                    try: name=str(d.Properties('Name').Value)
                    except Exception: name='Scanner WIA'
                    result.append(Scanner(name,'WIA','Windows',str(d.DeviceID)))
        finally: pythoncom.CoUninitialize()
    from zeroconf import Zeroconf, ServiceBrowser, ServiceListener
    import time
    class Listener(ServiceListener):
        def __init__(self): self.found={}
        def add_service(self,zc,typ,name):
            info=zc.get_service_info(typ,name,timeout=1200)
            if not info: return
            ip=next((x for x in info.parsed_addresses() if ':' not in x),None)
            if not ip: return
            props={k.decode(errors='replace').lower():v.decode(errors='replace') for k,v in info.properties.items()}
            scheme='https' if typ.startswith('_uscans') else 'http'
            path=props.get('rs','eSCL').strip('/')
            url=f'{scheme}://{ip}:{info.port}/{path}'
            self.found[url]=Scanner(props.get('ty',name.split('._')[0]),'eSCL',url)
        def update_service(self,zc,typ,name): self.add_service(zc,typ,name)
        def remove_service(self,zc,typ,name): pass
    listener=Listener(); zc=Zeroconf()
    browsers=[ServiceBrowser(zc,t,listener) for t in ('_uscan._tcp.local.','_uscans._tcp.local.')]
    try: time.sleep(4)
    finally:
        for b in browsers: b.cancel()
        zc.close()
    return result+list(listener.found.values())

def check_escl(url):
    import requests
    r=requests.get(url.rstrip('/')+'/ScannerCapabilities',timeout=(4,10),allow_redirects=False)
    r.raise_for_status()
    root=ET.fromstring(r.content)
    if root.tag.split('}')[-1]!='ScannerCapabilities': raise ValueError('Resposta nao e eSCL.')
    return root

def wia_property(obj, property_id):
    """WIA Automation collection Item() uses position, not PropertyID."""
    return next((p for p in obj.Properties if int(p.PropertyID)==property_id), None)


def scan_wia(scanner,dpi,color,source='Platen',max_pages=50,cancel=None,progress=None):
    import pythoncom, win32com.client
    pythoncom.CoInitialize()
    pages=[]
    manager=info=device=item=select_prop=None
    original_source=None
    try:
        manager=win32com.client.Dispatch('WIA.DeviceManager')
        info=next((d for d in manager.DeviceInfos if str(d.DeviceID)==scanner.uid),None)
        if info is None: raise RuntimeError('Scanner WIA indisponivel.')
        device=info.Connect()
        item=device.Items(1)
        select_prop=wia_property(device,3088)
        if source=='Feeder':
            if select_prop is None:
                raise RuntimeError('Propriedade WIA 3088 ausente.')
            original_source=int(select_prop.Value)
            select_prop.Value=1
            if not (int(select_prop.Value)&1):
                raise RuntimeError('Driver WIA nao confirmou a origem ADF.')
        elif select_prop is not None:
            original_source=int(select_prop.Value)
            select_prop.Value=2
        # WIA_DPS_PAGES=1 requests one side per transfer; the loop controls count.
        pages_prop=wia_property(device,3096)
        if pages_prop is not None:
            try: pages_prop.Value=1
            except Exception: pass
        for prop_id,value in [(6147,dpi),(6148,dpi),(6146,1 if color else 2)]:
            prop=wia_property(item,prop_id)
            if prop is not None:
                try: prop.Value=value
                except Exception: pass
        previous_digest=None
        for _ in range(max_pages if source=='Feeder' else 1):
            if cancel is not None and cancel.is_set(): break
            if source=='Feeder':
                status=wia_property(device,3087)
                if status is not None:
                    try:
                        # FEED_READY flag = 1; some drivers report zero while warming up.
                        value=int(status.Value)
                        if value and not (value&1): break
                    except Exception: pass
            try:
                image=None
                for attempt in range(4):
                    if cancel is not None and cancel.is_set(): break
                    try:
                        image=item.Transfer('{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}')
                        break
                    except Exception as transfer_exc:
                        code=getattr(transfer_exc,'hresult',None)
                        details=getattr(transfer_exc,'excepinfo',None)
                        if details and len(details)>5 and isinstance(details[5],int):
                            code=details[5]
                        if code is None and transfer_exc.args and isinstance(transfer_exc.args[0],int):
                            code=transfer_exc.args[0]
                        if code is None or (code&0xffffffff)!=0x80210006 or attempt==3:
                            raise
                        # WIA_ERROR_BUSY: device may still be finishing a prior job.
                        for _ in range(20):
                            if cancel is not None and cancel.is_set(): break
                            time.sleep(0.1)
                if image is None: break
                with tempfile.TemporaryDirectory() as folder:
                    path=os.path.join(folder,'scan.bmp')
                    image.SaveFile(path)
                    with Image.open(path) as im: captured=im.convert('RGB').copy()
                digest=hashlib.sha256(captured.tobytes()).digest()
                if source=='Feeder' and previous_digest==digest:
                    raise RuntimeError('Imagem repetida: interrompido para evitar novas capturas da mesa.')
                previous_digest=digest
                pages.append(captured)
                if progress: progress(len(pages))
                image=None
            except Exception as exc:
                hr=getattr(exc,'hresult',None)
                if hr is None and getattr(exc,'args',None) and isinstance(exc.args[0],int): hr=exc.args[0]
                if source=='Feeder' and hr is not None and (hr&0xffffffff)==0x80210003: break
                if pages: return pages
                raise RuntimeError(f'Falha na primeira captura WIA: {exc}') from exc
        return pages
    finally:
        if select_prop is not None and original_source is not None:
            try: select_prop.Value=original_source
            except Exception: pass
        # Release COM references before uninitializing COM on this thread.
        select_prop=item=device=info=manager=None
        pythoncom.CoUninitialize()

def scan_escl(scanner,dpi,color,source='Platen',max_pages=50,cancel=None,progress=None):
    import requests
    base=scanner.address.rstrip('/')
    root=check_escl(base)
    if source=='Feeder' and not any('adf' in e.tag.split('}')[-1].lower() for e in root.iter()):
        raise RuntimeError('O scanner nao anuncia suporte a alimentador eSCL.')
    mode='RGB24' if color else 'Grayscale8'
    xml=('<?xml version="1.0" encoding="UTF-8"?>'
         '<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" '
         'xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">'
         '<pwg:Version>2.0</pwg:Version><scan:Intent>Document</scan:Intent>'
         f'<scan:InputSource>{source}</scan:InputSource><scan:ColorMode>{mode}</scan:ColorMode>'
         f'<scan:XResolution>{dpi}</scan:XResolution><scan:YResolution>{dpi}</scan:YResolution>'
         '<scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt></scan:ScanSettings>')
    r=requests.post(base+'/ScanJobs',data=xml.encode(),headers={'Content-Type':'text/xml'},timeout=(5,30),allow_redirects=False)
    r.raise_for_status()
    location=r.headers.get('Location')
    if not location: raise RuntimeError('Scanner nao retornou endereco do trabalho.')
    job=urljoin(base+'/',location)
    if urlparse(job).netloc!=urlparse(base).netloc: raise RuntimeError('Endereco do trabalho invalido.')
    pages=[]
    try:
        for _ in range(max_pages if source=='Feeder' else 1):
            if cancel is not None and cancel.is_set(): break
            doc=requests.get(job.rstrip('/')+'/NextDocument',timeout=(4,25),allow_redirects=False)
            if source=='Feeder' and doc.status_code in (404,410,204):
                break
            if source=='Feeder' and doc.status_code==409:
                if pages: break
                raise RuntimeError('ADF sem papel ou indisponivel (HTTP 409).')
            doc.raise_for_status()
            if not doc.headers.get('Content-Type','').lower().startswith(('image/','application/octet-stream')):
                raise RuntimeError('Resposta nao e imagem.')
            with Image.open(io.BytesIO(doc.content)) as im: pages.append(im.convert('RGB').copy())
            if progress: progress(len(pages))
        return pages
    except requests.RequestException as exc:
        if pages: return pages
        raise RuntimeError('Falha de comunicacao com o scanner: '+str(exc)) from exc
    finally:
        # Release an unfinished eSCL job, especially when a page limit is reached.
        try: requests.delete(job,timeout=(3,5),allow_redirects=False)
        except requests.RequestException: pass

class Worker(QObject):
    result=Signal(object); error=Signal(str); finished=Signal()
    def __init__(self,func): super().__init__(); self.func=func
    @Slot()
    def run(self):
        try: self.result.emit(self.func())
        except Exception as e: self.error.emit(str(e))
        finally: self.finished.emit()

class Window(QMainWindow):
    worker_progress=Signal(int)
    def __init__(self):
        super().__init__(); self.setWindowTitle('Scanner Manager | WIA e eSCL'); self.resize(1050,720)
        self.scanners=[]; self.pages=[]; self.thread=None; self.cancel_event=threading.Event()
        root=QWidget(); self.setCentralWidget(root); layout=QHBoxLayout(root)
        left=QWidget(); l=QVBoxLayout(left)
        group=QGroupBox('Scanners'); g=QVBoxLayout(group)
        self.devices=QListWidget(); g.addWidget(self.devices)
        self.find=QPushButton('Detectar scanners'); g.addWidget(self.find)
        row=QHBoxLayout(); self.address=QLineEdit(); self.address.setPlaceholderText('IP ou URL eSCL'); row.addWidget(self.address)
        self.connect=QPushButton('Conectar IP'); row.addWidget(self.connect); g.addLayout(row); l.addWidget(group)
        settings=QGroupBox('Captura'); form=QFormLayout(settings)
        self.dpi=QComboBox(); self.dpi.addItems(['150','300','600']); self.dpi.setCurrentText('300'); form.addRow('DPI',self.dpi)
        self.mode=QComboBox(); self.mode.addItems(['Colorido','Cinza']); form.addRow('Cor',self.mode)
        self.source=QComboBox(); self.source.addItems(['Mesa','Alimentador']); form.addRow('Origem',self.source)
        from PySide6.QtWidgets import QSpinBox
        self.max_pages=QSpinBox(); self.max_pages.setRange(1,200); self.max_pages.setValue(50); form.addRow('Limite (modo legado)',self.max_pages)
        self.duplex=QCheckBox('Frente e verso (ADF nativo HP)'); self.duplex.setChecked(True); form.addRow('Duplex',self.duplex)
        l.addWidget(settings)
        self.capture=QPushButton('Digitalizar / iniciar ADF'); l.addWidget(self.capture)
        self.stop=QPushButton('Cancelar digitalizacao'); self.stop.setEnabled(False); l.addWidget(self.stop)
        self.pdf=QPushButton('Salvar PDF multipagina'); l.addWidget(self.pdf)
        self.images=QPushButton('Salvar PNG/JPEG'); l.addWidget(self.images)
        l.addStretch()
        right=QWidget(); r=QVBoxLayout(right); r.addWidget(QLabel('Paginas (arraste para reordenar)'))
        self.list=QListWidget(); self.list.setMaximumHeight(180)
        from PySide6.QtWidgets import QAbstractItemView
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.model().rowsMoved.connect(lambda *args:self.reorder())
        r.addWidget(self.list)
        row=QHBoxLayout(); self.remove=QPushButton('Excluir pagina'); self.clear=QPushButton('Limpar tudo'); row.addWidget(self.remove); row.addWidget(self.clear); r.addLayout(row)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); self.preview=QLabel('Digitalize uma pagina para visualizar.'); self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter); self.preview.setMinimumSize(300,350); scroll.setWidget(self.preview); r.addWidget(scroll)
        splitter=QSplitter(); splitter.addWidget(left); splitter.addWidget(right); splitter.setSizes([350,700]); layout.addWidget(splitter)
        self.stop.clicked.connect(self.cancel_scan)
        self.find.clicked.connect(self.search); self.connect.clicked.connect(self.manual); self.capture.clicked.connect(self.scan)
        self.pdf.clicked.connect(self.save_pdf); self.images.clicked.connect(self.save_images)
        self.remove.clicked.connect(self.delete); self.clear.clicked.connect(self.clear_all)
        self.list.currentRowChanged.connect(self.show_page)
        self.worker_progress.connect(self.on_progress)
        self.statusBar().showMessage('Pronto'); self.search()
    @Slot(int)
    def on_progress(self, n):
        self.statusBar().showMessage(f'{n} pagina(s) recebida(s).')

    @Slot(object)
    def on_result(self, value):
        # This slot belongs to the main window and always runs on the GUI thread.
        try:
            self._task_callback(value)
        except Exception as exc:
            QMessageBox.critical(self, 'Erro na interface', str(exc))

    @Slot(str)
    def on_error(self, message):
        QMessageBox.warning(self, 'Erro na digitalizacao', message)

    def run_task(self, text, func, callback):
        if self.thread is not None: return
        self._task_callback = callback
        self.statusBar().showMessage(text)
        for button in (self.find, self.connect, self.capture): button.setEnabled(False)
        self.thread = QThread(self)
        self.worker = Worker(func)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.result.connect(self.on_result)
        self.worker.error.connect(self.on_error)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.task_done)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    @Slot()
    def task_done(self):
        self.thread = None
        self.worker = None
        for button in (self.find, self.connect, self.capture): button.setEnabled(True)
        self.stop.setEnabled(False)
        self.statusBar().showMessage('Pronto')

    def closeEvent(self, event):
        if self.thread is not None:
            self.cancel_event.set()
            QMessageBox.information(self, 'Digitalizacao em andamento',
                'Cancelamento solicitado. Aguarde a tarefa terminar antes de fechar.')
            event.ignore()
            return
        super().closeEvent(event)

    def add_scanner(self,s):
        if any(x.kind==s.kind and x.address==s.address and x.uid==s.uid for x in self.scanners): return
        self.scanners.append(s); self.devices.addItem(f'{s.name} [{s.kind}] {s.address}')
        if self.devices.currentRow()<0:self.devices.setCurrentRow(0)
    def search(self): self.run_task('Buscando scanners...',discover,lambda items:[self.add_scanner(s) for s in items])
    def manual(self):
        raw=self.address.text().strip()
        if not raw: QMessageBox.information(self,'IP','Informe o IP ou URL.'); return
        if not raw.startswith(('http://','https://')): raw='http://'+raw
        parsed=urlparse(raw)
        if not parsed.hostname or parsed.username or parsed.password: QMessageBox.warning(self,'IP','Endereco invalido.'); return
        url=raw.rstrip('/')+('/eSCL' if parsed.path in ('','/') else '')
        def verify():
            root=check_escl(url)
            name=next((e.text for e in root.iter() if e.tag.split('}')[-1] in ('MakeAndModel','Model') and e.text),parsed.hostname)
            return Scanner(name,'eSCL',url)
        self.run_task('Conectando...',verify,self.add_scanner)
    def cancel_scan(self):
        self.cancel_event.set()
        self.stop.setEnabled(False)
        self.statusBar().showMessage('Cancelamento solicitado. Aguardando o retorno da leitura atual...')

    def scan(self):
        index=self.devices.currentRow()
        if index<0: QMessageBox.information(self,'Scanner','Selecione um scanner.'); return
        s=self.scanners[index]; dpi=int(self.dpi.currentText()); color=self.mode.currentIndex()==0
        source='Feeder' if self.source.currentIndex() else 'Platen'
        limit=self.max_pages.value()
        duplex_selected=self.duplex.isChecked()
        self.cancel_event.clear()
        self.stop.setEnabled(True)
        def progress(n): self.worker_progress.emit(n)
        def capture():
            # HP 4303 WIA 2.0: caminho nativo comprovado em testes com ADF.
            if (s.kind=='WIA' and source=='Feeder'
                    and 'HP Color LaserJet Pro MFP 4303' in s.name
                    and s.uid.startswith('SWD\\Escl\\')):
                import tempfile, shutil
                from wia_adf_duplex_todas import scan_native_adf
                folder=tempfile.mkdtemp(prefix='scanner_manager_')
                try:
                    paths=scan_native_adf(s.uid, folder, duplex=duplex_selected,
                                          cancel_event=self.cancel_event, progress=progress)
                    images=[]
                    for path in paths:
                        # WIA pode levar um instante para liberar/fechar o stream.
                        # Compartilhamento de leitura esta habilitado no backend.
                        last_error = None
                        for attempt in range(15):
                            try:
                                with Image.open(path) as img:
                                    img.load()
                                    images.append(img.convert('RGB').copy())
                                last_error = None
                                break
                            except (PermissionError, OSError) as exc:
                                last_error = exc
                                if attempt < 14:
                                    time.sleep(0.2)
                        if last_error is not None:
                            raise RuntimeError(f'Nao foi possivel abrir {path}: {last_error}')
                    return images
                finally:
                    # O driver pode manter handles COM por alguns instantes.
                    # Nao falhar a captura se a limpeza temporaria for negada.
                    shutil.rmtree(folder, ignore_errors=True)
            return (scan_wia(s,dpi,color,source,limit,self.cancel_event,progress)
                    if s.kind=='WIA' else
                    scan_escl(s,dpi,color,source,limit,self.cancel_event,progress))
        def done(images):
            if not images:
                QMessageBox.information(self,'Alimentador','Nenhuma pagina recebida. Confira se ha papel no ADF.'); return
            self.pages.extend(images); self.refresh(len(self.pages)-1)
            self.statusBar().showMessage(f'{len(images)} pagina(s) digitalizada(s).',10000)
        self.run_task('Digitalizando...',capture,done)
    def refresh(self,selected=0):
        self.list.clear()
        for i,im in enumerate(self.pages):
            item=QListWidgetItem(f'Pagina {i+1}: {im.width} x {im.height}')
            item.setData(Qt.ItemDataRole.UserRole,id(im)); self.list.addItem(item)
        if self.pages: self.list.setCurrentRow(min(selected,len(self.pages)-1))
        else: self.preview.clear(); self.preview.setText('Nenhuma pagina')
    def reorder(self):
        ids=[self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        mapping={id(im):im for im in self.pages}
        if len(ids)==len(self.pages) and all(x in mapping for x in ids): self.pages=[mapping[x] for x in ids]; self.show_page(self.list.currentRow())
    def show_page(self,i):
        if i<0 or i>=len(self.pages): return
        im=self.pages[i].copy(); im.thumbnail((850,1000)); raw=im.tobytes()
        q=QImage(raw,im.width,im.height,im.width*3,QImage.Format.Format_RGB888).copy()
        self.preview.setPixmap(QPixmap.fromImage(q))
    def delete(self):
        i=self.list.currentRow()
        if i>=0: self.pages.pop(i); self.refresh(max(0,i-1))
    def clear_all(self):
        if self.pages and QMessageBox.question(self,'Confirmar','Excluir todas as paginas?')!=QMessageBox.StandardButton.Yes:return
        self.pages.clear(); self.refresh()
    def save_pdf(self):
        if not self.pages: QMessageBox.information(self,'PDF','Nenhuma pagina.');return
        path,_=QFileDialog.getSaveFileName(self,'Salvar PDF','documento.pdf','PDF (*.pdf)')
        if not path:return
        if not path.lower().endswith('.pdf'):path+='.pdf'
        try:
            rgb_pages=[im.convert('RGB') for im in self.pages]
            rgb_pages[0].save(path,'PDF',save_all=True,append_images=rgb_pages[1:],resolution=int(self.dpi.currentText()))
            self.statusBar().showMessage(f'PDF multipagina salvo: {len(rgb_pages)} pagina(s) - '+path,10000)
        except Exception as e:QMessageBox.critical(self,'Erro',str(e))
    def save_images(self):
        if not self.pages:QMessageBox.information(self,'Imagens','Nenhuma pagina.');return
        folder=QFileDialog.getExistingDirectory(self,'Pasta de destino')
        if not folder:return
        from PySide6.QtWidgets import QInputDialog
        fmt,ok=QInputDialog.getItem(self,'Formato','Formato:',['PNG','JPEG'],0,False)
        if not ok:return
        try:
            for i,im in enumerate(self.pages,1):im.save(os.path.join(folder,f'pagina_{i:03d}.{ "png" if fmt=="PNG" else "jpg"}'),fmt)
            self.statusBar().showMessage('Imagens salvas.',10000)
        except Exception as e:QMessageBox.critical(self,'Erro',str(e))

if __name__=='__main__':
    app=QApplication(sys.argv); app.setStyle('Fusion'); window=Window();window.show();sys.exit(app.exec())

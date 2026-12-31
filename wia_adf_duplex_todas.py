"""Captura WIA 2.0 ADF duplex ate esvaziar o alimentador, em JPEG.
Requer Windows, comtypes, pywin32 e os arquivos auxiliares:
  teste_queryinterface_digitalizar.py
  wia_adf_duplex_jpeg.py
Execute primeiro sem --scan para validar configuracao.
"""
import argparse
import ctypes as C
import sys
from pathlib import Path
if sys.platform != 'win32':
    raise SystemExit('Requer Windows.')

import comtypes
from comtypes import GUID, COMObject
from comtypes.client import CreateObject
from ctypes import POINTER, byref
from teste_queryinterface_digitalizar import (
    IWiaDevMgr2, IWiaTransfer, IWiaTransferCallback, IStream, select_device
)
from wia_adf_duplex_jpeg import IWiaPropertyStorage, read_prop, write_prop, JPEG

# SHCreateStreamOnFileEx retorna um IStream para um arquivo, sem manter
# todas as paginas em memoria. Cada chamada do driver recebe um novo arquivo.
shlwapi = C.OleDLL('shlwapi')
shlwapi.SHCreateStreamOnFileEx.argtypes = [
    C.c_wchar_p, C.c_uint, C.c_uint, C.c_int,
    POINTER(IStream), POINTER(POINTER(IStream))
]
shlwapi.SHCreateStreamOnFileEx.restype = C.c_long
STGM_CREATE = 0x1000
STGM_READWRITE = 0x2
STGM_SHARE_EXCLUSIVE = 0x10
STGM_SHARE_DENY_NONE = 0x40  # permite leitura dos JPEGs pelo Scanner Manager


class AllPagesCallback(COMObject):
    _com_interfaces_ = [IWiaTransferCallback]

    def __init__(self, directory, cancel_event=None, progress=None):
        super().__init__()
        self.directory = directory
        self.cancel_event = cancel_event
        self.progress = progress
        self.directory.mkdir(parents=True, exist_ok=True)
        self.paths = []
        self.streams = []
        self.errors = []

    def TransferCallback(self, this, flags, params):
        if self.cancel_event is not None and self.cancel_event.is_set():
            return -2147467260  # E_ABORT
        if params:
            p = params.contents
            if p.lMessage in (2, 3):
                print('Evento WIA:', p.lMessage, 'progresso:', p.lPercentComplete)
        return 0

    def GetNextStream(self, this, flags, name, full_name, stream):
        if self.cancel_event is not None and self.cancel_event.is_set():
            return -2147467260
        number = len(self.paths) + 1
        path = self.directory / ('pagina_%04d.jpg' % number)
        target = POINTER(IStream)()
        hr = shlwapi.SHCreateStreamOnFileEx(
            str(path), STGM_CREATE | STGM_READWRITE | STGM_SHARE_DENY_NONE,
            0, True, None, byref(target)
        )
        if hr < 0:
            self.errors.append('Falha criando stream %d: 0x%08X' % (number, hr & 0xffffffff))
            return hr
        self.paths.append(path)
        self.streams.append(target)
        stream[0] = target
        target.AddRef()  # referencia passada ao driver WIA
        print('Recebendo pagina', number, 'item:', name)
        if self.progress:
            self.progress(number)
        return 0

    def finish(self):
        # O stream permite leitura compartilhada. Liberar nossas referencias COM
        # antes de carregar as imagens na GUI; o driver pode manter as dele.
        # O nome .jpg e definido desde o inicio, pois 4106 foi validado como JPEG.
        self.streams.clear()
        print('Arquivos criados diretamente como .jpg (sem renomeacao).')
        for path in self.paths:
            print('Arquivo:', path)
        return len(self.paths)


def scan_native_adf(device_id, output_dir, duplex=True, cancel_event=None, progress=None):
    """Captura nativa WIA 2.0, retorna caminhos dos JPEGs criados.

    Deve ser chamada em uma thread de trabalho. Restaura propriedades mesmo
    em caso de erro. Nao conta folhas: WIA_IPS_PAGES=0.
    """
    comtypes.CoInitialize()
    changed = []
    callback = None
    try:
        manager = CreateObject(GUID('{B6C292BC-7C88-41EE-8B54-8EC92617E599}'), interface=IWiaDevMgr2)
        root = manager.CreateDevice(0, device_id)
        iterator = root.EnumChildItems(None)
        feeder = None
        for index in range(2):
            item, fetched = iterator.Next(1)
            if not fetched:
                raise RuntimeError('Item nativo Feeder nao encontrado')
            if index == 1:
                feeder = item
        transfer = feeder.QueryInterface(IWiaTransfer)
        props = feeder.QueryInterface(IWiaPropertyStorage)
        settings = [(3088, ('int', 4 if duplex else 32)),
                    (3096, ('int', 0)), (4106, ('guid', str(JPEG)))]
        for pid, desired in settings:
            old = read_prop(props, pid)
            changed.append((props, pid, old))
            write_prop(props, pid, desired)
        callback = AllPagesCallback(Path(output_dir), cancel_event, progress)
        try:
            transfer.Download(0, callback)
        except comtypes.COMError:
            if cancel_event is None or not cancel_event.is_set():
                raise
        finally:
            callback.finish()
        return list(callback.paths)
    finally:
        for props, pid, old in reversed(changed):
            try:
                write_prop(props, pid, old)
            except Exception as exc:
                print('Nao foi possivel restaurar', pid, exc)
        comtypes.CoUninitialize()


def main():
    parser = argparse.ArgumentParser(description='WIA 2.0 ADF duplex: todas as folhas ate ADF vazio')
    parser.add_argument('--scan', action='store_true', help='Inicia captura real')
    parser.add_argument('--output', default='capturas_adf_todas', help='Diretorio de saida')
    args = parser.parse_args()
    out = Path(args.output).resolve()
    if args.scan and out.exists() and any(out.iterdir()):
        raise SystemExit('A pasta de saida deve estar vazia para evitar sobrescrita: ' + str(out))
    comtypes.CoInitialize()
    changed = []
    try:
        name, device_id = select_device()
        print('Scanner:', name)
        manager = CreateObject(GUID('{B6C292BC-7C88-41EE-8B54-8EC92617E599}'), interface=IWiaDevMgr2)
        root = manager.CreateDevice(0, device_id)
        iterator = root.EnumChildItems(None)
        feeder = None
        for index in range(2):
            child, fetched = iterator.Next(1)
            if not fetched:
                raise RuntimeError('Item ADF (Filho 2) ausente')
            if index == 1:
                feeder = child
        feeder.QueryInterface(IWiaTransfer)
        props = feeder.QueryInterface(IWiaPropertyStorage)
        # WIA_IPS_PAGES=0 pede todas as paginas ate esvaziar o ADF.
        # WIA_IPS_DOCUMENT_HANDLING_SELECT=4 ativa DUPLEX no item FEEDER.
        settings = [(3088, ('int', 4)), (3096, ('int', 0)),
                    (4106, ('guid', str(JPEG)))]
        for pid, desired in settings:
            old = read_prop(props, pid)
            print('Original', pid, old)
            changed.append((props, pid, old))
            actual = write_prop(props, pid, desired)
            print('Configurado', pid, actual)
        if not args.scan:
            print('DRY RUN: nenhuma folha movimentada.')
            return
        print('Iniciando digitalizacao duplex continua; aguardando ADF esvaziar.')
        cb = AllPagesCallback(out)
        completed = False
        try:
            feeder.QueryInterface(IWiaTransfer).Download(0, cb)
            completed = True
        except comtypes.COMError as exc:
            print('Download terminou com erro COM:', repr(exc))
            print('O driver pode sinalizar fim do ADF com erro; confira as imagens.')
        finally:
            valid = cb.finish()
            print('Streams solicitados:', len(cb.paths), '| Arquivos criados:', valid)
            if cb.errors:
                print('Erros de callback:', cb.errors)
            print('Download retornou sucesso:', completed)
    except Exception as exc:
        print('FALHA:', repr(exc))
    finally:
        for props, pid, old in reversed(changed):
            try:
                print('Restaurando', pid, write_prop(props, pid, old))
            except Exception as exc:
                print('FALHA AO RESTAURAR', pid, repr(exc))
        comtypes.CoUninitialize()

if __name__ == '__main__':
    main()

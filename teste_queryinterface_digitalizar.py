"""Teste experimental WIA 2.0 nativo: QueryInterface + Download.
Requer Windows e comtypes. --scan pode movimentar folhas; use papel descartavel.
Nao altera propriedades 3088/3096; captura segue configuracao atual do driver.
"""
import argparse
import ctypes
import os
import sys
from pathlib import Path

if sys.platform != 'win32':
    raise SystemExit('Este programa precisa ser executado no Windows.')

import comtypes
from comtypes import GUID, IUnknown, COMMETHOD, HRESULT, COMObject
from comtypes.client import CreateObject
from comtypes.automation import BSTR
from ctypes import POINTER, byref, c_long, c_ulong, c_void_p

# Ordem dos metodos COM conforme Wia.h; nao alterar a ordem.
class IWiaItem2(IUnknown):
    _iid_ = GUID('{6CBA0075-1287-407D-9B77-CF0E030435CC}')

class IEnumWiaItem2(IUnknown):
    _iid_ = GUID('{A82298E0-FBE7-4EF5-99C5-18FF60538E03}')

class IWiaTransfer(IUnknown):
    _iid_ = GUID('{C39D6942-2F4E-4D04-92FE-4EF4D3A1DE5A}')

class IWiaTransferCallback(IUnknown):
    _iid_ = GUID('{27D4EAAF-28A6-4CA5-9AAB-E678168B9527}')

class IWiaDevMgr2(IUnknown):
    _iid_ = GUID('{79C07CF1-CBDD-41EE-8EC3-F00080CADA7A}')

class IStream(IUnknown):
    _iid_ = GUID('{0000000C-0000-0000-C000-000000000046}')

class WiaTransferParams(ctypes.Structure):
    _fields_ = [('lMessage', c_long), ('lPercentComplete', c_long),
                ('ulTransferredBytes', c_ulong), ('hrErrorStatus', c_long)]

IWiaDevMgr2._methods_ = [
    COMMETHOD([], HRESULT, 'EnumDeviceInfo', (['in'], c_long, 'flags'), (['out'], POINTER(c_void_p), 'enum')),
    COMMETHOD([], HRESULT, 'CreateDevice', (['in'], c_long, 'flags'), (['in'], BSTR, 'device_id'),
              (['out'], POINTER(POINTER(IWiaItem2)), 'root')),
]
IWiaItem2._methods_ = [
    COMMETHOD([], HRESULT, 'CreateChildItem', (['in'], c_long, 'flags'), (['in'], c_long, 'creation'), (['in'], BSTR, 'name'), (['out'], POINTER(c_void_p), 'child')),
    COMMETHOD([], HRESULT, 'DeleteItem', (['in'], c_long, 'flags')),
    COMMETHOD([], HRESULT, 'EnumChildItems', (['in'], POINTER(GUID), 'category'), (['out'], POINTER(POINTER(IEnumWiaItem2)), 'enum')),
    COMMETHOD([], HRESULT, 'FindItemByName', (['in'], c_long, 'flags'), (['in'], BSTR, 'name'), (['out'], POINTER(c_void_p), 'item')),
    COMMETHOD([], HRESULT, 'GetItemType', (['out'], POINTER(c_long), 'item_type')),
    # Metodos seguintes nao sao chamados neste prototipo.
]
IEnumWiaItem2._methods_ = [
    COMMETHOD([], HRESULT, 'Next', (['in'], c_ulong, 'count'),
              (['out'], POINTER(POINTER(IWiaItem2)), 'item'),
              (['out'], POINTER(c_ulong), 'fetched')),
]
IWiaTransfer._methods_ = [
    COMMETHOD([], HRESULT, 'Download', (['in'], c_long, 'flags'),
              (['in'], POINTER(IWiaTransferCallback), 'callback')),
]
IWiaTransferCallback._methods_ = [
    COMMETHOD([], HRESULT, 'TransferCallback', (['in'], c_long, 'flags'),
              (['in'], POINTER(WiaTransferParams), 'params')),
    COMMETHOD([], HRESULT, 'GetNextStream', (['in'], c_long, 'flags'),
              (['in'], BSTR, 'name'), (['in'], BSTR, 'full_name'),
              (['out'], POINTER(POINTER(IStream)), 'stream')),
]

ole32 = ctypes.OleDLL('ole32')
ole32.CreateStreamOnHGlobal.argtypes = [c_void_p, ctypes.c_int, POINTER(POINTER(IStream))]
ole32.CreateStreamOnHGlobal.restype = ctypes.c_long
ole32.GetHGlobalFromStream.argtypes = [POINTER(IStream), POINTER(c_void_p)]
ole32.GetHGlobalFromStream.restype = ctypes.c_long
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.GlobalLock.argtypes = [c_void_p]
kernel32.GlobalLock.restype = c_void_p
kernel32.GlobalUnlock.argtypes = [c_void_p]
kernel32.GlobalUnlock.restype = ctypes.c_int
kernel32.GlobalSize.argtypes = [c_void_p]
kernel32.GlobalSize.restype = ctypes.c_size_t


def property_by_id(properties, pid):
    for prop in properties:
        if int(prop.PropertyID) == pid:
            return prop.Value
    return None


def select_device():
    from win32com.client import Dispatch
    mgr = Dispatch('WIA.DeviceManager')
    matches = []
    for info in mgr.DeviceInfos:
        name = str(property_by_id(info.Properties, 7) or '')
        if 'HP Color LaserJet Pro MFP 4303' in name:
            matches.append((name, str(info.DeviceID)))
    if not matches:
        raise RuntimeError('HP 4303 nao encontrada no WIA Automation.')
    matches.sort(key=lambda x: ('(2)' not in x[0], x[0]))
    for name, did in matches:
        print('Detectado:', name)
    return matches[0]


def walk(item, depth=0):
    """Testa QueryInterface em cada item, sem iniciar captura."""
    prefix = '  ' * depth
    try:
        item.QueryInterface(IWiaTransfer)
        print(prefix + 'IWiaTransfer: SIM')
        yield item
    except comtypes.COMError as exc:
        print(prefix + 'IWiaTransfer: NAO', exc)
    if depth >= 3:
        return
    try:
        enum = item.EnumChildItems(None)
    except comtypes.COMError as exc:
        print(prefix + 'Sem filhos:', exc)
        return
    for n in range(32):
        try:
            child, fetched = enum.Next(1)
            if not fetched:
                break
            print(prefix + 'Filho', n + 1)
            yield from walk(child, depth + 1)
        except comtypes.COMError as exc:
            print(prefix + 'Fim/erro enumeracao:', exc)
            break


class CaptureCallback(COMObject):
    _com_interfaces_ = [IWiaTransferCallback]

    def __init__(self, limit=2):
        super().__init__()
        self.limit = limit
        self.streams = []

    def TransferCallback(self, this, flags, params):
        if params:
            p = params.contents
            print('Progresso:', p.lMessage, p.lPercentComplete, '%')
        return 0

    def GetNextStream(self, this, flags, name, full_name, stream):
        if len(self.streams) >= self.limit:
            print('Limite de streams atingido; cancelando transferencia.')
            return -2147467260  # E_ABORT
        new_stream = POINTER(IStream)()
        hr = ole32.CreateStreamOnHGlobal(None, 1, byref(new_stream))
        if hr < 0:
            return hr
        self.streams.append(new_stream)  # manter referencia viva
        stream[0] = new_stream
        new_stream.AddRef()  # referencia entregue ao WIA
        print('Stream recebido:', len(self.streams), str(name))
        return 0


def save_streams(callback, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    for i, stream in enumerate(callback.streams, 1):
        hglobal = c_void_p()
        hr = ole32.GetHGlobalFromStream(stream, byref(hglobal))
        if hr < 0:
            print('Falha ao obter stream', i, hex(hr & 0xffffffff))
            continue
        size = kernel32.GlobalSize(hglobal)
        ptr = kernel32.GlobalLock(hglobal)
        if not ptr or not size:
            print('Stream vazio:', i)
            continue
        try:
            data = ctypes.string_at(ptr, size)
        finally:
            kernel32.GlobalUnlock(hglobal)
        # Detecta conteudo real: JPEG, TIFF ou BMP. Nao renomeia bytes arbitrarios para JPEG.
        ext = '.jpg' if data.startswith(b'\xff\xd8') else '.tif' if data[:4] in (b'II*\x00', b'MM\x00*') else '.bmp' if data.startswith(b'BM') else '.bin'
        path = outdir / ('pagina_%02d' % i + ext)
        path.write_bytes(data)
        print('Salvo:', path, 'bytes:', size)


def main():
    ap = argparse.ArgumentParser(description='QueryInterface WIA 2.0 e captura nativa experimental')
    ap.add_argument('--scan', action='store_true', help='INICIA captura; use somente papel descartavel')
    ap.add_argument('--output', default='capturas_wia', help='Pasta de saida')
    args = ap.parse_args()
    comtypes.CoInitialize()
    try:
        name, did = select_device()
        print('Selecionado:', name)
        manager = CreateObject(GUID('{B6C292BC-7C88-41EE-8B54-8EC92617E599}'), interface=IWiaDevMgr2)
        root = manager.CreateDevice(0, did)
        print('CreateDevice: OK')
        candidates = list(walk(root))
        print('Itens com IWiaTransfer:', len(candidates))
        if not args.scan:
            print('DIAGNOSTICO: nenhuma folha movimentada. Para capturar: --scan')
            return
        if not candidates:
            print('Captura bloqueada: nenhum item suporta IWiaTransfer.')
            return
        # O ultimo item normalmente e o item Scan. Nao usar raiz se houver filho.
        chosen = candidates[-1]
        print('ATENCAO: configuracoes duplex/JPEG NAO foram impostas nesta sessao.')
        print('Iniciando Download nativo no ultimo item transferivel...')
        callback = CaptureCallback(limit=2)
        try:
            chosen.QueryInterface(IWiaTransfer).Download(0, callback)
            print('Download: concluido')
        except comtypes.COMError as exc:
            print('Download falhou:', exc)
        finally:
            save_streams(callback, Path(args.output))
            print('Streams entregues:', len(callback.streams))
    finally:
        comtypes.CoUninitialize()

if __name__ == '__main__':
    main()

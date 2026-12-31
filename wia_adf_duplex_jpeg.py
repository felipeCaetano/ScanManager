"""WIA 2.0 nativo: ADF duplex, duas faces, JPEG. Experimental Windows.
Sem --scan: configura, le de volta e restaura; sem movimentar folhas.
Com --scan: uma folha descartavel frente/verso, salva streams reais.
"""
import argparse
import ctypes as C
import sys
from pathlib import Path
if sys.platform != 'win32':
    raise SystemExit('Requer Windows')

import comtypes
from comtypes import GUID, IUnknown, COMMETHOD, HRESULT
from comtypes.client import CreateObject
from ctypes import POINTER
from teste_queryinterface_digitalizar import (
    IWiaDevMgr2, IWiaTransfer, CaptureCallback, save_streams, select_device
)

class PROPSPEC(C.Structure):
    _fields_ = [('ulKind', C.c_ulong), ('propid', C.c_ulonglong)]

class VALUE(C.Union):
    _fields_ = [('lVal', C.c_long), ('puuid', POINTER(GUID)), ('raw', C.c_ubyte * 16)]

class PROPVARIANT(C.Structure):
    _fields_ = [('vt', C.c_ushort), ('wReserved1', C.c_ushort),
                ('wReserved2', C.c_ushort), ('wReserved3', C.c_ushort), ('value', VALUE)]

class IWiaPropertyStorage(IUnknown):
    _iid_ = GUID('{98B5E8A0-29CC-491A-AAC0-E6DB4FDCCEB6}')

IWiaPropertyStorage._methods_ = [
    COMMETHOD([], HRESULT, 'ReadMultiple', (['in'], C.c_ulong, 'count'),
              (['in'], POINTER(PROPSPEC), 'specs'), (['in'], POINTER(PROPVARIANT), 'values')),
    COMMETHOD([], HRESULT, 'WriteMultiple', (['in'], C.c_ulong, 'count'),
              (['in'], POINTER(PROPSPEC), 'specs'), (['in'], POINTER(PROPVARIANT), 'values'),
              (['in'], C.c_ulong, 'name_first')),
]

ole32 = C.OleDLL('ole32')
ole32.PropVariantClear.argtypes = [POINTER(PROPVARIANT)]
ole32.PropVariantClear.restype = C.c_long

JPEG = GUID('{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}')


def spec(pid):
    return PROPSPEC(1, pid)  # PRSPEC_PROPID


def read_prop(storage, pid):
    s, v = spec(pid), PROPVARIANT()
    storage.ReadMultiple(1, C.byref(s), C.byref(v))
    try:
        if v.vt == 3:  # VT_I4
            return ('int', int(v.value.lVal))
        if v.vt == 72 and v.value.puuid:  # VT_CLSID
            return ('guid', str(v.value.puuid.contents))
        if v.vt == 0:
            raise ValueError('propriedade nao disponivel: %d' % pid)
        raise ValueError('tipo VT nao suportado para %d: %d' % (pid, v.vt))
    finally:
        ole32.PropVariantClear(C.byref(v))


def write_prop(storage, pid, value):
    kind, val = value
    s, v = spec(pid), PROPVARIANT()
    keepalive = None
    if kind == 'int':
        v.vt = 3
        v.value.lVal = int(val)
    elif kind == 'guid':
        keepalive = GUID(str(val))
        v.vt = 72
        v.value.puuid = C.pointer(keepalive)
    else:
        raise ValueError(kind)
    storage.WriteMultiple(1, C.byref(s), C.byref(v), 0)
    actual = read_prop(storage, pid)
    if str(actual[1]).upper() != str(val).upper():
        raise RuntimeError('Leitura divergente em %d: pedido=%s lido=%s' % (pid, val, actual))
    return actual


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--scan', action='store_true', help='Movimenta o ADF. Use UMA folha descartavel duplex.')
    ap.add_argument('--output', default='capturas_duplex_jpeg')
    args = ap.parse_args()
    comtypes.CoInitialize()
    changes = []
    try:
        name, did = select_device()
        print('Dispositivo:', name)
        mgr = CreateObject(GUID('{B6C292BC-7C88-41EE-8B54-8EC92617E599}'), interface=IWiaDevMgr2)
        root = mgr.CreateDevice(0, did)
        enumerator = root.EnumChildItems(None)
        children = []
        for _ in range(2):
            child, fetched = enumerator.Next(1)
            if not fetched:
                raise RuntimeError('Filho 2 nao encontrado')
            children.append(child)
        feeder = children[1]
        feeder.QueryInterface(IWiaTransfer)
        print('Filho 2 (Feeder): IWiaTransfer OK')
        rootprops = root.QueryInterface(IWiaPropertyStorage)
        feederprops = feeder.QueryInterface(IWiaPropertyStorage)
        # WIA 2.0: no item FEEDER, 3088=4 (DUPLEX); 5 (FEEDER|DUPLEX) e legado.
        # A raiz WIA 2.0 pode nao expor 3088 (apesar de WIA Automation expor).
        print('Consultando propriedades na raiz e no ADF:')
        for label, store in (('ROOT', rootprops), ('FEEDER', feederprops)):
            for pid in (3088, 3096, 4106):
                try:
                    print(label, pid, read_prop(store, pid))
                except Exception as exc:
                    print(label, pid, 'indisponivel:', exc)
        tasks = [(feederprops, 3088, ('int', 4)),
                 (feederprops, 3096, ('int', 2)),
                 (feederprops, 4106, ('guid', str(JPEG)))]
        for store, pid, desired in tasks:
            old = read_prop(store, pid)
            print('Propriedade', pid, 'original:', old)
            changes.append((store, pid, old))
            print('Propriedade', pid, 'configurada:', write_prop(store, pid, desired))
        if not args.scan:
            print('DRY RUN: nenhuma folha digitalizada.')
            return
        print('INICIANDO ADF DUPLEX: maximo 2 streams; uma folha descartavel.')
        cb = CaptureCallback(limit=2)
        try:
            feeder.QueryInterface(IWiaTransfer).Download(0, cb)
            print('Download concluido.')
        except Exception as exc:
            print('ERRO na transferencia:', repr(exc))
        finally:
            save_streams(cb, Path(args.output))
            print('Streams recebidos:', len(cb.streams))
            if len(cb.streams) != 2:
                print('ATENCAO: nao foram recebidas duas faces.')
    except Exception as exc:
        print('FALHA:', repr(exc))
    finally:
        for store, pid, old in reversed(changes):
            try:
                print('Restaurando', pid, write_prop(store, pid, old))
            except Exception as exc:
                print('ATENCAO: nao foi possivel restaurar', pid, repr(exc))
        comtypes.CoUninitialize()

if __name__ == '__main__':
    main()

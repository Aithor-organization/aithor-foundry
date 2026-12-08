"""Capture only the test application window using existing Win32 GDI."""
import ctypes
import struct
from ctypes import wintypes

def capture(root,destination):
    root.update()
    user=ctypes.WinDLL('user32',use_last_error=True);gdi=ctypes.WinDLL('gdi32',use_last_error=True)
    user.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT];user.GetAncestor.restype=wintypes.HWND
    user.GetDC.argtypes=[wintypes.HWND];user.GetDC.restype=wintypes.HDC
    user.GetWindowDC.argtypes=[wintypes.HWND];user.GetWindowDC.restype=wintypes.HDC
    user.ReleaseDC.argtypes=[wintypes.HWND,wintypes.HDC]
    user.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    user.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    user.PrintWindow.argtypes=[wintypes.HWND,wintypes.HDC,wintypes.UINT]
    gdi.CreateCompatibleDC.argtypes=[wintypes.HDC];gdi.CreateCompatibleDC.restype=wintypes.HDC
    gdi.CreateCompatibleBitmap.argtypes=[wintypes.HDC,ctypes.c_int,ctypes.c_int];gdi.CreateCompatibleBitmap.restype=wintypes.HBITMAP
    gdi.SelectObject.argtypes=[wintypes.HDC,wintypes.HGDIOBJ];gdi.SelectObject.restype=wintypes.HGDIOBJ
    gdi.GetDIBits.argtypes=[wintypes.HDC,wintypes.HBITMAP,wintypes.UINT,wintypes.UINT,wintypes.LPVOID,wintypes.LPVOID,wintypes.UINT]
    gdi.DeleteObject.argtypes=[wintypes.HGDIOBJ];gdi.DeleteDC.argtypes=[wintypes.HDC]
    gdi.BitBlt.argtypes=[wintypes.HDC,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.HDC,ctypes.c_int,ctypes.c_int,wintypes.DWORD]
    hwnd=user.GetAncestor(root.winfo_id(),2);rect=wintypes.RECT()
    if not user.GetClientRect(hwnd,ctypes.byref(rect)):raise OSError('client capture denied')
    width,height=rect.right-rect.left,rect.bottom-rect.top
    if not 0<width<=3000 or not 0<height<=3000:raise ValueError('window capture dimensions invalid')
    dc=user.GetDC(hwnd);memory=gdi.CreateCompatibleDC(dc);bitmap=gdi.CreateCompatibleBitmap(dc,width,height);old=gdi.SelectObject(memory,bitmap)
    try:
        if not gdi.BitBlt(memory,0,0,width,height,dc,0,0,0x00CC0020):raise OSError('application window capture unavailable')
        stride=(width*3+3)&~3;size=stride*height
        header=struct.pack('<IiiHHIIiiII',40,width,height,1,24,0,size,0,0,0,0);info=ctypes.create_string_buffer(header);pixels=ctypes.create_string_buffer(size)
        gdi.SelectObject(memory,old)
        if not gdi.GetDIBits(memory,bitmap,0,height,pixels,info,0):raise OSError('bitmap capture unavailable')
        destination.write_bytes(struct.pack('<2sIHHI',b'BM',54+size,0,0,54)+header+pixels.raw)
        return {'path':str(destination),'width':width,'height':height,'scope':'only Foundry native client area; no title/frame/desktop capture'}
    finally:gdi.DeleteObject(bitmap);gdi.DeleteDC(memory);user.ReleaseDC(hwnd,dc)

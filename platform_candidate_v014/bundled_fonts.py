"""Bundled UI fonts (SIL OFL 1.1), registered for this process only.
Nothing is installed on the system, and any failure leaves the system fonts in use — it never stops the app."""
import hashlib
import sys
from pathlib import Path

FOLDER = Path(__file__).with_name('fonts')
PRETENDARD = 'https://github.com/orioncactus/pretendard/releases/download/v1.3.9/Pretendard-1.3.9.zip'
JETBRAINS_MONO = 'https://github.com/JetBrains/JetBrainsMono/releases/download/v2.304/JetBrainsMono-2.304.zip'
# file -> (SHA-256 of the bundled bytes, official release archive, path inside it)
FILES = {
    'Pretendard-Regular.otf': ('3ffbacde6ab8411f1d2db54bb9b1f0b3ee2a738932033722cf0388c06aed1c93', PRETENDARD, 'public/static/Pretendard-Regular.otf'),
    'Pretendard-SemiBold.otf': ('c89bc43027dc7cde5726e96223376f8eec09302b2fc1f8147fd5b57cfc376118', PRETENDARD, 'public/static/Pretendard-SemiBold.otf'),
    'JetBrainsMono-Regular.ttf': ('a0bf60ef0f83c5ed4d7a75d45838548b1f6873372dfac88f71804491898d138f', JETBRAINS_MONO, 'fonts/ttf/JetBrainsMono-Regular.ttf'),
}
LICENSES = {
    'Pretendard-LICENSE.txt': ('b04538c9abec39a3db75108cf0af0fd9c77032fe8aa2cf38345b4d250e98e38e', PRETENDARD, 'LICENSE.txt'),
    'JetBrainsMono-OFL.txt': ('30f0c136e3c88e422d0791acd97238870f9054a9729bc34cf2ff0d4ed8cac4ad', JETBRAINS_MONO, 'OFL.txt'),
}
SANS = 'Pretendard'            # Hangul + Latin; the SemiBold file is this family's heavy face
SANS_HEAVY = 'Pretendard SemiBold'  # the name Windows GDI lists that face under
MONO = 'JetBrains Mono'        # Latin only; Hangul falls back to the system font

_registered = None


def _mac(paths):
    import ctypes
    foundation = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    text = ctypes.CDLL('/System/Library/Frameworks/CoreText.framework/CoreText')
    foundation.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
    foundation.CFURLCreateFromFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
    foundation.CFRelease.argtypes = [ctypes.c_void_p]
    text.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
    text.CTFontManagerRegisterFontsForURL.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    done = []
    for path in paths:
        raw = str(path).encode('utf-8')
        url = foundation.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
        if not url:
            continue
        try:
            if text.CTFontManagerRegisterFontsForURL(url, 1, None):  # 1 = kCTFontManagerScopeProcess
                done.append(path.name)
        finally:
            foundation.CFRelease(url)
    return done


def _windows(paths):
    import ctypes
    add = ctypes.WinDLL('gdi32').AddFontResourceExW
    add.restype = ctypes.c_int
    add.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p]
    return [path.name for path in paths if add(str(path), 0x10, None) > 0]  # 0x10 = FR_PRIVATE


def register():
    """Register the pinned font files once per process and return the file names the OS accepted.
    Call it before any Tk font object names these families. A file whose bytes differ from its pin is skipped."""
    global _registered
    if _registered is None:
        done = []
        try:
            paths = []
            for name, (pin, _, _) in FILES.items():
                path = FOLDER / name
                if path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest() == pin:
                    paths.append(path)
            if sys.platform == 'darwin':
                done = _mac(paths)
            elif sys.platform == 'win32':
                done = _windows(paths)
        except Exception:  # missing framework, odd filesystem, ctypes unavailable: fall back to system fonts
            done = []
        _registered = tuple(done)
    return _registered

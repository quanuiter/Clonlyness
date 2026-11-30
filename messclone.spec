# Build:  pyinstaller messclone.spec   ->  dist/MessClone/MessClone.exe
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [("messclone/web", "messclone/web")], [], ["tkinter", "tkinter.filedialog"]
for pkg in ("notebooklm", "playwright", "onnxruntime", "tokenizers"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(["launcher.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             excludes=["pytest", "IPython", "matplotlib", "numpy", "pandas"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="MessClone", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="MessClone", upx=False)

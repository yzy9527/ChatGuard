# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

# Never collect the project directory or local user files.
models = collect_data_files("rapidocr_onnxruntime", includes=["config.yaml", "models/*.onnx"])
if sum(src.endswith(".onnx") for src, _ in models) < 3:
    raise RuntimeError("RapidOCR model files missing")

a = Analysis(
    ["run.py"],
    datas=models,
    excludes=["uiautomation", "tkinter", "pytest"],
)
for dest, src, kind in a.datas:
    if dest.replace("\\", "/").lower().split("/")[-1] in {"config.json", "chatguard.log", "wecom_inspect_result.txt"}:
        raise RuntimeError("Local user data found in build")
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="ChatGuard",
    icon="assets/chatguard.ico",
    console=False,
    upx=False,
    disable_windowed_traceback=False,
)


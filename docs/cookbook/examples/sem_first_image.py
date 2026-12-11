"""Cookbook 1, SEM: drive the SEM digital twin through the SmartSEM Remote API (EM API), as on a GeminiSEM PC.

Run it with the app's Python (control panel -> Twins & ports -> "Run your own script"), while the app is open:

    "<the app's python>" sem_first_image.py

On a real GeminiSEM PC the only change is the first lines: win32com.client.Dispatch("CZ.EMApiCtrl.1").
It reads the column state, grabs one frame to a TIFF, then steps the working distance (focus) and prints a sharpness
score for each step at 20 kx. Change PORT if you changed the EM API port under Twins & ports.
"""
import os
import tempfile
import numpy as np
from PIL import Image
from sem_twin.client import EmApiCtrl

PORT = 8300

sem = EmApiCtrl("127.0.0.1", PORT)
sem.InitialiseRemoting()
sem.Execute("CMD_UNFREEZE_ALL")                    # a frozen image would be grabbed as it is: scan live first


def get(name):
    code, value = sem.Get(name, 0)
    if code:
        raise RuntimeError(f"Get {name} failed with code {code}")
    return value


print("Magnification:", get("AP_MAG"), "| EHT (V):", get("AP_MANUALKV"), "| WD (m):", get("AP_WD"))

path = os.path.abspath("sem_first_image.tif")
code = sem.Grab(0, 0, 1024, 768, 0, path)          # x, y, width, height, reduction, file
print("Grab:", "ok" if code == 0 else f"code {code}", "->", path)
frame = np.asarray(Image.open(path), dtype=np.float64)
print(f"Frame {frame.shape[1]} x {frame.shape[0]} px, mean {frame.mean():.1f}")


step_path = os.path.join(tempfile.gettempdir(), "sem_focus_step.tif")   # keeps sem_first_image.tif as it is


def sharpness():
    sem.Grab(0, 0, 512, 384, 0, step_path)
    a = np.asarray(Image.open(step_path), dtype=np.float64)
    return float(np.mean(np.abs(np.diff(a, axis=1))))   # mean gradient: larger is sharper


start_mag = get("AP_MAG")
sem.Set("AP_MAG", 20000)                           # 50 um field: focus shows clearly
best_wd = get("AP_WD")
print("\nAt 20 kx:\nWD (mm)  sharpness")
for step_um in (-40, -20, 0, 20, 40):
    sem.Set("AP_WD", best_wd + step_um * 1e-6)
    print(f"{(best_wd + step_um * 1e-6) * 1e3:7.3f}  {sharpness():.2f}")
sem.Set("AP_WD", best_wd)
sem.Set("AP_MAG", start_mag)
print("Working distance and magnification restored.")

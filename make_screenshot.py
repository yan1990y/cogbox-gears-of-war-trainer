# -*- coding: utf-8 -*-
"""重新生成 README 里的两张界面截图（中文 / English）。

用法： pythonw make_screenshot.py   （或 python make_screenshot.py）
注意：不要用 QT_QPA_PLATFORM=offscreen，那样中文会变成方块；这里是真的建窗口再截。
"""
import importlib.util
import os
import sys
import time

spec = importlib.util.spec_from_file_location(
    'gt', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'GearsTrainer.pyw'))
gt = importlib.util.module_from_spec(spec)
sys.modules['gt'] = gt
spec.loader.exec_module(gt)

from PyQt6.QtWidgets import QApplication                    # noqa: E402
from PyQt6.QtGui import QFont, QFontDatabase                # noqa: E402

app = QApplication(sys.argv)
app.setStyle('Fusion')
for fam in ('Microsoft YaHei UI', 'Microsoft YaHei', 'SimHei'):
    if fam in QFontDatabase.families():
        app.setFont(QFont(fam, 10))
        break
app.setStyleSheet(gt.STYLE)

win = gt.MainWindow()
win.resize(820, 640)
win.show()
app.processEvents()

here = os.path.dirname(os.path.abspath(__file__))
for lang, name in (('zh', 'screenshot-zh.png'), ('en', 'screenshot-en.png')):
    gt.LANG = lang
    win.apply_lang()
    for _ in range(6):
        app.processEvents()
        time.sleep(0.05)
    out = os.path.join(here, 'docs', name)
    win.grab().save(out)
    print('saved', out)

win.close()

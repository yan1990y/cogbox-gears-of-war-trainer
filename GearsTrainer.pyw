#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
战争机器 修改器（PyQt6 图形版 / GearsTrainer）

已实现：战争机器 2、战争机器 3、战争机器：审判（COGBox / rexglue 版）
        进程分别是 gow2.exe / gow3.exe / gowj.exe

性能要点：
  * 遍历 GObjects（十几万到二十万对象）一次要 1~8s，所以武器实例列表在连接时扫一次并缓存；
    平时每轮只读十几个对象的几十字节，耗时可忽略。
  * 所有内存读写都在工作线程里跑，主线程只负责画界面，拖动窗口不会被卡住。
"""
import ctypes
import json
import os
import struct
import subprocess
import sys
import threading
import time
from collections import deque

from PyQt6.QtCore import Qt, QThread, QTimer, QEvent, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QFontDatabase, QIcon
from PyQt6.QtWidgets import (
    QApplication, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
PROC_ACCESS = 0x0400 | 0x0010 | 0x0020 | 0x0008

APP_NAME = 'GearsTrainer'
APP_VERSION = '1.0'
AUTHOR = 'yan1990y'
REPO_URL = 'https://github.com/yan1990y/cogbox-gears-of-war-trainer'

BUILD = '2026-12-25 r37'          # 每次发版加一，写在写入留痕的文件头里，用来判断跑的是哪一版

# --------------------------------------------------------------------------- #
#  写入留痕
#  每写一个值就落一行，目的是让「游戏崩了」和「我们上一秒写了什么」能直接对齐。
#  文件只保留最近 5 分钟（每 15 秒剪一次），够定位问题，又不会越滚越大。
#  文件跟着程序走，不进仓库。
# --------------------------------------------------------------------------- #
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'GearsTrainer-writes.log')
LOG_KEEP_SEC = 300          # 文件里只留最近 5 分钟
LOG_TRIM_EVERY = 15.0       # 每 15 秒把过期行从文件里剪掉一次
LOG_CARRY_LINES = 200       # 启动时接管上一轮末尾这么多行，别让重启把刚崩的现场抹掉

_log_fh = None
_log_head = ''              # 本进程的文件头（build + pid），重写时要放回第一行
_log_buf = deque()          # (epoch, 整行)，只保存 5 分钟内的
_log_trim_at = 0.0


def _log_stamp(now):
    return (time.strftime('%H:%M:%S', time.localtime(now))
            + f'.{int(now * 1000) % 1000:03d}')


def _log_open():
    """打开日志，顺手接管上一轮的末尾若干行。

    每次启动都重写文件（只留最近 5 分钟），但上一轮最后的记录先接过来，
    否则重启一次就把「刚崩之前写了什么」抹掉了——那正是最需要看的东西。
    """
    global _log_fh, _log_head, _log_buf, _log_trim_at, LOG_PATH
    carry = []
    try:
        if os.path.exists(LOG_PATH):
            with open(LOG_PATH, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()[-LOG_CARRY_LINES:]
            carry = [ln for ln in lines if ln and not ln.startswith('=====')]
    except Exception:
        carry = []
    _log_head = (f'===== {time.strftime("%Y-%m-%d %H:%M:%S")} '
                 f'build {BUILD} pid {os.getpid()} =====')
    _log_buf = deque((time.time(), ln) for ln in carry)
    try:
        _log_fh = open(LOG_PATH, 'w', encoding='utf-8', buffering=1)
    except OSError:
        # 上一个实例还开着同名文件（Windows 不允许共享写入）。
        # 换一个带 pid 的名字接着记，总比整轮排查没有痕迹强。
        LOG_PATH = os.path.join(os.path.dirname(LOG_PATH),
                                f'GearsTrainer-writes-{os.getpid()}.log')
        _log_fh = open(LOG_PATH, 'w', encoding='utf-8', buffering=1)
    _log_fh.write(_log_head + '\n')
    for ln in carry:
        _log_fh.write(ln + '\n')
    _log_trim_at = time.time() + LOG_TRIM_EVERY


def _log_rewrite():
    """把文件重写成「文件头 + 缓冲里的近 5 分钟」。"""
    global _log_fh
    try:
        if _log_fh:
            _log_fh.close()
    except Exception:
        pass
    tmp = LOG_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(_log_head + '\n')
        for _t, ln in _log_buf:
            f.write(ln + '\n')
    os.replace(tmp, LOG_PATH)           # 原子替换，写一半崩了也不会留下残文件
    _log_fh = open(LOG_PATH, 'a', encoding='utf-8', buffering=1)


def _log(line):
    global _log_fh, _log_trim_at
    try:
        now = time.time()
        if _log_fh is None:
            _log_open()
        text = f'{_log_stamp(now)} {line}'
        _log_fh.write(text + '\n')      # 先落盘：崩溃时这一行必须已经在文件里
        _log_buf.append((now, text))
        cut = now - LOG_KEEP_SEC
        while _log_buf and _log_buf[0][0] < cut:
            _log_buf.popleft()
        if now >= _log_trim_at:
            _log_trim_at = now + LOG_TRIM_EVERY
            _log_rewrite()
    except Exception:
        pass


def log_event(msg):
    _log('EVENT ' + msg)


def log_write(tag, obj, off, val):
    _log(f'WRITE {tag} obj=0x{obj:08X} off=+0x{off:X} val={val}')


LANG = 'zh'          # 'zh' / 'en'，启动时从配置里读


def tr(zh, en):
    """就地双语：界面切换语言时不需要重新构造控件。"""
    return zh if LANG == 'zh' else en


# --------------------------------------------------------------------------- #
#  进程内存
# --------------------------------------------------------------------------- #
class GuestProcess:
    def __init__(self, pid):
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(PROC_ACCESS, False, pid)
        if not h:
            raise OSError(f'OpenProcess 失败（错误码 {ctypes.get_last_error()}）')
        self.handle = ctypes.c_void_p(h)
        self.pid = pid
        self.buf = ctypes.create_string_buffer(8192)
        self.got = ctypes.c_size_t(0)
        self._names = {}

    def close(self):
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = None

    def read(self, addr, size):
        if not self.handle:
            return None
        if size > len(self.buf):
            self.buf = ctypes.create_string_buffer(size)
        if not k32.ReadProcessMemory(self.handle, ctypes.c_void_p(addr), self.buf,
                                     size, ctypes.byref(self.got)):
            return None
        return self.buf.raw[:self.got.value]

    def write(self, addr, data):
        if not self.handle:
            return False
        buf = ctypes.create_string_buffer(data, len(data))
        n = ctypes.c_size_t(0)
        ok = k32.WriteProcessMemory(self.handle, ctypes.c_void_p(addr), buf,
                                    len(data), ctypes.byref(n))
        return bool(ok) and n.value == len(data)

    def is_alive(self):
        """零开销存活检查：直接问句柄，不 spawn tasklist。"""
        if not self.handle:
            return False
        code = ctypes.c_ulong(0)
        if not k32.GetExitCodeProcess(self.handle, ctypes.byref(code)):
            return False
        return code.value == 259        # STILL_ACTIVE


def find_pid(exe_name):
    try:
        out = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {exe_name}', '/FO', 'CSV', '/NH'],
                             capture_output=True, text=True, timeout=8,
                             encoding='gbk', errors='ignore',
                             creationflags=0x08000000).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == exe_name.lower():
            try:
                return int(parts[1])
            except ValueError:
                pass
    return None


# --------------------------------------------------------------------------- #
#  后端
# --------------------------------------------------------------------------- #
class BaseBackend:
    exe = ''
    implemented = False
    has_native = True
    cheat_active = False        # 有作弊开关开着时才做增量补扫，平时不扫
    native_label = ''
    native_label_en = ''
    # 「自动补满」按钮的说明文字，各作按自己能做到的事改
    # 唯一的作弊开关（点一下绿=开、再点红=关）。数值冻结那套已经去掉：
    # 补满本身每 150ms 把「已用发数」清零、备弹推到上限，效果就是一直满，
    # 冻结只是同一件事的一半，留着反而让人以为要开两个。
    refill_label = '无限子弹\n只补玩家手上的枪：已用清零、备弹推到上限，枪管热量/过热也按住'
    refill_label_en = 'Infinite ammo\nPlayer weapons only: zeroes rounds used, tops the reserve up, no barrel heat or overheat'
    # 无敌：只把玩家自己那几个 Pawn 的血量钉回上限，敌人的一个字节都不碰
    has_god = False             # 连接时在属性表里找到 Health / HealthMax 才置 True
    god_label = '无敌\n只护玩家自己：血掉多少补回多少，敌人和队友一个字节都不碰'
    god_label_en = 'God mode\nPlayer pawns only: health is topped back up, enemies untouched'

    def __init__(self):
        self.proc = None
        self.info = {}
        self._snap = {}
        self.fail_note = ('', '')       # (中文, English)，给界面显示连接失败原因

    def fail(self, zh, en=''):
        self.fail_note = (zh, en or zh)

    def fail_text(self):
        return tr(*self.fail_note) if isinstance(self.fail_note, tuple) else str(self.fail_note)

    def native_text(self):
        return tr(self.native_label, self.native_label_en or self.native_label)

    def connect(self):
        self.cancel = False
        self.fail_note = ('', '')
        if self.proc:
            return True
        pid = find_pid(self.exe)
        if pid is None:
            self.fail(f'没找到 {self.exe} 进程，请先把游戏运行起来',
                      f'{self.exe} is not running — start the game first')
            return False
        if self.cancel:
            return False
        try:
            self.proc = GuestProcess(pid)
        except OSError:
            self.proc = None
            self.fail(f'打不开 {self.exe}（PID {pid}）：权限不足或进程刚退出'
                      f'（游戏以管理员运行时，修改器也要同级权限）',
                      f"Can't open {self.exe} (PID {pid}) — not enough privileges, or the "
                      f"process just exited (match the game's elevation if it runs as admin)")
            return False
        try:
            ok = self._after_connect()
        except Exception as exc:
            self.fail(f'读取失败：{exc}', f'Read failed: {exc}')
            ok = False
        if not ok and not any(self.fail_note):
            self.fail(f'{self.exe} 里没找到对象表，版本不匹配或还没进关卡',
                      f'Object tables not found in {self.exe} — wrong build, or the game is still loading')
        if not ok:
            self.disconnect()
        return ok

    def _after_connect(self):
        return True

    def disconnect(self):
        if self.proc:
            self.proc.close()
        self.proc = None
        self.info = {}
        self._snap = {}
        self._reset_cache()

    def _reset_cache(self):
        """断开时把一切缓存清空。

        新进程的堆布局、类指针、名字表全都不一样，旧缓存留着只会误导下一次连接
        （尤其是类指针：新进程可能把别的对象正好放在同一个地址上）。
        """
        pass

    def alive(self):
        return bool(self.proc) and self.proc.is_alive()

    def rows(self):
        return []

    def freeze_snapshot(self):
        return 0

    def freeze_apply(self):
        return 0

    def refill(self):
        return 0

    def set_native_flag(self, on):
        return 0

    def invalidate(self):
        pass

    def hint(self):
        return ''


class Gow3Backend(BaseBackend):
    """战争机器 3（TU6 / COGBox rexglue 移植版）"""

    exe = 'gow3.exe'
    implemented = True
    native_label = '游戏原生无限备弹标志\n切 0x2C4 的 bit23，可选'
    native_label_en = 'Native infinite reserve flag\nSets bit23 of 0x2C4 (optional)'

    GUEST = 0x100000000
    GNAMES = 0x8344D918
    GOBJECTS = 0x8344D958

    NAME_OFF = 44
    CLS_OFF = 52
    SUPER_OFF = 64
    NAME_TEXT = 8
    OUTER_OFF = 40            # UObject / UProperty 的 Outer
    PROP_OFF = 0x54           # UProperty 里「属性在对象上的偏移」字段
    PROP_CLS = ('IntProperty', 'ByteProperty', 'UInt32Property', 'BoolProperty',
                'FloatProperty', 'ObjectProperty')

    USED_OFF = 0x454          # AmmoUsedCount (int)
    MAG_OFF = 0x458           # CriticalAmmoCount (int) = 每匣容量
    SPARE_OFF = 0x45C         # SpareAmmoCount (int) = 备弹
    MAGSIZE_OFF = 0x3BC       # WeaponMagSize (float)：每匣容量，设计值
    CAP_OFF = 0x3C0           # WeaponMaxSpareAmmo (float)：备弹上限，每把枪不同
    FLAG_OFF = 0x2C4
    INF_SPARE_BIT = 0x00800000

    # 计时式过热的枪（布鲁马克侧炮 / 特洛伊卡 / 转管炮）：把这个阈值抬到 1 小时，
    # 连射永远到不了，也就永远不会置 bOverheated。关开关/断开时写回原值。
    HEAT_MAX_FIRE = 3600.0

    def __init__(self):
        super().__init__()
        self.gw_cls = None
        self._cls_cache = {}
        self._last = {}
        self._auto_rescan = False
        self.held = None
        self._inst = []
        self._inst_ts = 0.0
        self._scan_try = 0.0        # 上次尝试扫描的时刻（失败也要记，防止每 150ms 重扫一遍）
        self._objcount = 0          # 上一次看到的 UObject 总数
        self._objcount_ts = 0.0
        self._quiet_until = 0.0     # 对象数突变后的静默期：这期间只读不写
        self._cap = {}              # 类名 -> 见过的最大备弹（= 补满的目标值）
        self._inst_set = set()      # 已收进 _inst 的对象地址，增量补扫时用来去重
        self._sweep_i = 0           # 增量补扫的游标（对象表下标）
        self._sweep_ts = 0.0
        self._ptrs = None           # 缓存的对象指针表（补扫用，项数变了才重读）
        self._ptrs_n = 0
        self._ptrs_ts = 0.0
        # 归属判定：只动玩家自己手上的武器（敌人、队友一概不碰）
        self.inst_off = None        # GearWeapon.Instigator（指向持有者 Pawn）
        self.ctrl_off = None        # Pawn.Controller（玩家的是 PlayerController，AI 的是 AIController）
        self.owner_ok = False       # 两个偏移都解析出来了才按归属过滤
        self._own = {}              # 武器对象 -> (是不是玩家的, 持有者 Pawn, 判定时刻)
        self.OWN_FAIL_TTL = 2.0     # 「不是玩家的」这个结论多久后重新问一次（秒）
        self.OWN_POS_TTL = 3.0      # 「是玩家的」也要过期：重生/读档后地址可能被别人占用
        self._pc_cache = {}         # Pawn -> 是不是玩家操控
        self._owner_checked = False  # 归属偏移是否已经用真实的 Pawn 验过一次
        self._sanity_bad = 0        # 归属自检连续对不上的次数（3 次才关过滤）
        self.pawn_cls = None        # Pawn 类指针（校验归属用）
        self._owner_told = False    # 归属不明只记一次日志，别刷屏
        self._usable_sig = None      # 「接管了哪几把」一变就记一行日志（也用来排查漏补）
        self._meta = None           # 连接时那一次对象表遍历的结果（属性表 + 类名表）
        # 「现在手上拿的是哪把」——直接读 PlayerController.Pawn.Weapon，
        # 不用等游标扫过整个对象表，捡枪后一拍（150ms）就能补
        self.weapon_off = None      # Pawn.Weapon
        self.pawn_off = None        # Controller.Pawn
        self._my_ctrl = None        # 玩家自己的 Controller
        self._my_pawn = None        # 玩家自己的 Pawn
        self._learn_ts = 0.0        # 上次「从缓存武器反推玩家 controller」的时刻
        self._want_rescan = False   # 对象表跳变后，等静默期过去就整表重扫一次
        self._rescan_req_ts = 0.0   # 上次主动排重扫的时刻（限速用）
        # 无敌：血量字段 + 玩家自己的 Pawn 名单（整表重扫时顺手收集 Pawn 实例）
        self.health_off = None      # Pawn.Health（int）
        self.health_max_off = None  # Pawn.HealthMax（int）
        self.owner_link_off = None  # Actor.Owner：串玩家本体 / 载具用
        self.heat_off = None        # CurrentBarrelHeat（float）：枪管过热
        self.heat_goal_off = None   # GoalBarrelHeat（float）
        # 「计时式过热」：布鲁马克侧炮 / 特洛伊卡 / 转管炮这类不走热量插值，
        # 而是「连续开火超过 MaxFiringTimeBeforeOverheat 秒就置 bOverheated」。
        # 这几个字段每个类族偏移都不一样，按属性名逐类解析并缓存。
        self._heat_cache = {}       # 类指针 -> {'heat','goal','over','maxfire'}
        self._heatprops = None      # 只按名字建一次的四类属性索引
        self._heat_saved = {}       # (对象, 偏移) -> 原始 MaxFiringTimeBeforeOverheat
        self._mask_off = None       # BoolProperty 的掩码字段偏移（自动探测）
        self._pawns = []            # [(obj, 类名, 类指针)]
        self._vweaps = []           # 载具炮（GearVWeap_*）：不补弹，只清过热
        self._god_list = []         # 上一次算出来的玩家 Pawn 地址（1 秒有效）
        self._god_ts = 0.0
        self._pcls_cache = {}       # 类指针 -> 是不是 Pawn 子类
        self._cd_cache = {}         # 类指针 -> 类名（Pawn 显示用）

    def _rd(self, addr, n):
        return self.proc.read(self.GUEST + addr, n)

    def _w32(self, obj, off, val, tag):
        """所有写入都走这里：写成功就落一行痕，崩溃时能直接对上时间。"""
        if self.proc.write(self.GUEST + obj + off, val.to_bytes(4, 'big')):
            log_write(tag, obj, off, val)
            return True
        return False

    def _u32(self, addr):
        b = self._rd(addr, 4)
        return None if not b or len(b) < 4 else int.from_bytes(b, 'big')

    def _churn_gate(self):
        """换关卡 / 读档 / 回主菜单时，UObject 总数会一次性大幅跳变。

        这种时刻武器对象正在被销毁或重建：类指针还在（所以验类挡不住），
        数值也还像模像样，但对象其实已经半废了。往这种对象里写东西，
        游戏往往几毫秒后才在某条清理路径上崩掉。
        所以一发现总数跳变，就静默 2.5 秒——只读不写。返回 False 表示现在不许写。
        """
        now = time.time()
        if now < self._quiet_until:
            return False
        if now - self._objcount_ts >= 1.0:
            self._objcount_ts = now
            count = self._u32(self.GOBJECTS + 4) or 0
            prev = self._objcount
            self._objcount = count
            if prev and count and abs(count - prev) > 2000:
                self._quiet_until = now + 2.5
                # 整表跳变 = 换关卡 / 回主菜单 / 读档：所有武器对象都换地址了。
                # 静默期过后做一次整表重扫（约 5 秒），不要指望每 10 秒 1200 项的
                # 游标扫——那要二十多分钟才转一圈，玩家会以为“补子弹失效了”。
                self._want_rescan = True
                log_event(f'object churn {prev} -> {count}, writes paused 2.5s, rescan queued')
                return False
        return True

    def _name(self, idx):
        if not idx:
            return '?'
        cache = self.proc._names
        if idx in cache:
            return cache[idx]
        out = '?'
        nd = self._u32(self.GNAMES)
        if nd:
            e = self._u32(nd + idx * 4)
            if e:
                raw = self._rd(e + self.NAME_TEXT, 96)
                if raw:
                    out = raw.split(b'\x00')[0].decode('latin1', 'replace')
        cache[idx] = out
        return out

    def _find_class(self, cls_name):
        data = self._u32(self.GOBJECTS)
        count = self._u32(self.GOBJECTS + 4) or 0
        if not data or not (0 < count < 800000):
            return None
        for i in range(count):
            obj = self._u32(data + i * 4)
            if not obj:
                continue
            if self._name(self._u32(obj + self.NAME_OFF)) != cls_name:
                continue
            c = self._u32(obj + self.CLS_OFF)
            if c and self._name(self._u32(c + self.NAME_OFF)) == 'Class':
                return obj
        return None

    def _after_connect(self):
        meta = self._meta_scan()
        if not meta:
            return False
        self.gw_cls = meta['classes'].get('GearWeapon')
        if not self.gw_cls:
            return False
        self._resolve_owner_fields()
        count = self._u32(self.GOBJECTS + 4) or 0
        self.info = dict(objects=count, gearweapon=self.gw_cls)
        self.invalidate()
        self._meta = None
        return 0 < count < 800000

    # ---------------- 属性表：一次遍历，类名表和属性一起收 ----------------
    def _meta_scan(self):
        """遍历一遍对象表，只留下「类对象」和「属性对象」。

        连接时只跑一次，供两件事共用：① 找 GearWeapon / Pawn / Controller 类指针；
        ② 解析属性的偏移（审判的弹药字段、各作的 Instigator/Controller 归属字段）。
        全表 20 万项的原始指针不保留，筛完只剩几万个，内存和重读都省。
        """
        if self._meta is not None:
            return self._meta
        ptrs, _count = self._obj_table()
        if not ptrs:
            return None
        clsname, classes, objs = {}, {}, []
        for obj in ptrs:
            if self.cancel:
                return None
            if not obj:
                continue
            head = self._rd(obj + self.NAME_OFF, 12)
            if not head or len(head) != 12:
                continue
            nidx = int.from_bytes(head[0:4], 'big')
            cls = int.from_bytes(head[8:12], 'big')
            if not cls:
                continue
            cn = clsname.get(cls)
            if cn is None:
                cn = self._name(self._u32(cls + self.NAME_OFF) or 0)
                clsname[cls] = cn
            if cn == 'Class':
                classes.setdefault(self._name(nidx), obj)
            elif cn in self.PROP_CLS:
                objs.append((obj, nidx, cls, cn))
        self._meta = dict(classes=classes, objs=objs)
        return self._meta

    def _hier(self, cls):
        """类指针 -> 它的整条继承链（含自己）。"""
        out = {}
        c, i = cls, 0
        while c and c not in out and i < 16:
            out[c] = i
            c = self._u32(c + self.SUPER_OFF)
            i += 1
        return out

    def _resolve_owner_fields(self):
        """解析「这把枪在谁手上」需要两个属性偏移：

        1. `GearWeapon.Instigator`（UE3 的 Actor 字段）→ 持有者 Pawn；
        2. `Pawn.Controller` → 控制器。玩家的是 PlayerController，队友/敌人是 AIController。

        偏移不写死：从属性表里按名字找，Outer 必须落在对应类的继承链上。
        找不到就 owner_ok=False，退回「按类名黑名单」的老行为，并在日志里留一条。
        """
        meta = self._meta_scan()
        self.inst_off = self.ctrl_off = None
        self.owner_ok = False
        if not meta or not self.gw_cls:
            return False
        wh = self._hier(self.gw_cls)
        pawn_cls = meta['classes'].get('Pawn')
        ctrl_cls = meta['classes'].get('Controller')
        ph = self._hier(pawn_cls) if pawn_cls else {}
        ch = self._hier(ctrl_cls) if ctrl_cls else {}
        inst, ctrl, idepth, cdepth = None, None, -1, -1
        wpn, wdepth, pwn, pdepth = None, -1, None, -1
        for obj, nidx, _cls, _cn in meta['objs']:
            nm = self._name(nidx)
            if nm not in ('Instigator', 'Controller', 'Weapon', 'Pawn'):
                continue
            outer = self._u32(obj + self.OUTER_OFF)
            if not outer:
                continue
            off = self._u32(obj + self.PROP_OFF)
            if not off:
                continue
            if nm == 'Instigator' and outer in wh:
                # 同一名字若在多级父类里都声明，取最靠下的那份（实际生效的是它）
                if wh[outer] > idepth:
                    inst, idepth = off, wh[outer]
            elif nm == 'Controller' and (outer in ph or outer in ch):
                depth = ph.get(outer, ch.get(outer, -1))
                if depth > cdepth:
                    ctrl, cdepth = off, depth
            elif nm == 'Weapon' and outer in ph:
                # Pawn.Weapon：现在手上拿的那把（比 Instigator 更准，捡枪会立刻跟着变）
                if ph[outer] > wdepth:
                    wpn, wdepth = off, ph[outer]
            elif nm == 'Pawn' and outer in ch:
                # Controller.Pawn：玩家的 Controller → 玩家的 Pawn
                if ch[outer] > pdepth:
                    pwn, pdepth = off, ch[outer]
        self.inst_off, self.ctrl_off = inst, ctrl
        self.weapon_off, self.pawn_off = wpn, pwn
        self.pawn_cls = pawn_cls          # 校验归属时用：持有者得真是 Pawn 的子类
        self.owner_ok = bool(inst and ctrl)

        # 无敌要用的血量字段：同样的办法按名字在属性表里找，Outer 必须在 Pawn 谱系上。
        # 2 代实测 Health +0x2B4 / HealthMax +0x2B8（IntProperty），但绝不写死。
        hp = hm = None
        hdepth = mdepth = -1
        for obj, nidx, _cls, _cn in meta['objs']:
            nm = self._name(nidx)
            if nm not in ('Health', 'HealthMax'):
                continue
            outer = self._u32(obj + self.OUTER_OFF)
            if outer not in ph:
                continue
            off = self._u32(obj + self.PROP_OFF)
            if not off:
                continue
            depth = ph[outer]
            if nm == 'Health' and depth > hdepth:
                hp, hdepth = off, depth
            elif nm == 'HealthMax' and depth > mdepth:
                hm, mdepth = off, depth
        self.health_off, self.health_max_off = hp, hm
        self.has_god = bool(hp and hm)
        if self.has_god:
            log_event(f'god: Health +0x{hp:X}, HealthMax +0x{hm:X} '
                      f'(player pawns only; enemies untouched)')

        # Actor.Owner：骑载具时它是「谁生成的我」——玩家座位 Pawn 的 Owner 是玩家控制器，
        # 玩家本体（Marcus）的 Owner 又是那个座位 Pawn。无敌靠这条链把本体和载具串起来。
        act_cls = meta['classes'].get('Actor')
        ah = self._hier(act_cls) if act_cls else {}
        own_off, odepth = None, -1
        if ah:
            for obj, nidx, _cls, _cn in meta['objs']:
                if self._name(nidx) != 'Owner':
                    continue
                outer = self._u32(obj + self.OUTER_OFF)
                if outer not in ah:
                    continue
                off = self._u32(obj + self.PROP_OFF)
                if off and ah[outer] > odepth:
                    own_off, odepth = off, ah[outer]
        self.owner_link_off = own_off
        if own_off:
            log_event(f'god: Actor.Owner +0x{own_off:X} (骑载具时用来串玩家本体/载具)')

        # 枪管过热：所有能过热的枪共用 GearWeapon 上的 CurrentBarrelHeat（float）。
        # 热到上限才会置 bOverheated、进惩罚冷却；每拍把热量清零，就永远不会到上限。
        # 不写 MaxBarrelHeat / BarrelHeatPerShot 这些设计值，只清运行时的当前值。
        heat = goal = None
        hdepth = gdepth = -1
        for obj, nidx, _cls, _cn in meta['objs']:
            nm = self._name(nidx)
            if nm not in ('CurrentBarrelHeat', 'GoalBarrelHeat'):
                continue
            outer = self._u32(obj + self.OUTER_OFF)
            if outer not in wh:
                continue
            off = self._u32(obj + self.PROP_OFF)
            if not off:
                continue
            if nm == 'CurrentBarrelHeat' and wh[outer] > hdepth:
                heat, hdepth = off, wh[outer]
            elif nm == 'GoalBarrelHeat' and wh[outer] > gdepth:
                goal, gdepth = off, wh[outer]
        self.heat_off, self.heat_goal_off = heat, goal
        if heat:
            log_event(f'heat: CurrentBarrelHeat +0x{heat:X}'
                      + (f', GoalBarrelHeat +0x{goal:X}' if goal else '')
                      + ' (zeroed every tick while refilling)')
        if self.owner_ok:
            held = (f', Pawn.Weapon +0x{wpn:X} / Controller.Pawn +0x{pwn:X}'
                    if (wpn and pwn) else ', Pawn.Weapon unresolved (sweep only)')
            log_event(f'owner: Instigator +0x{inst:X}, Controller +0x{ctrl:X}{held} '
                      f'(want only the player; enemies and teammates are left alone)')
        else:
            log_event(f'owner: unresolved (Instigator={inst}, Controller={ctrl}) '
                      f'- falling back to weapon class names')
        return self.owner_ok

    def _ctrl_is_player(self, ctrl):
        """这个 Controller 指针是不是玩家控制器（按类名判：GearPC_xxx / *PlayerController）。"""
        if not ctrl:
            return False
        ccls = self._u32(ctrl + self.CLS_OFF)
        cn = self._name(self._u32(ccls + self.NAME_OFF) or 0) if ccls else ''
        low = cn.split('_')[0].lower()
        return bool(cn) and (low.endswith('pc') or 'playercontroller' in low)

    def _pawn_is_player(self, pawn):
        """这个 Pawn 是不是玩家操控的：看它的 Controller 的类名。

        缓存里连 Controller 指针一起存：Pawn 换人、或地址被新的 Pawn 复用时，
        指针一变就重新判，不会拿旧结论。
        """
        if not pawn:
            return False
        ctrl = self._u32(pawn + self.ctrl_off) if self.ctrl_off else 0
        rec = self._pc_cache.get(pawn)
        if rec is not None and rec[0] == ctrl:
            return rec[1]
        v = self._ctrl_is_player(ctrl)
        if v:
            self._my_ctrl, self._my_pawn = ctrl, pawn
            log_event(f'pawn 0x{pawn:08X}: controller -> player')
        self._pc_cache[pawn] = (ctrl, v)
        return v

    def _owner_sanity(self, pawn):
        """第一次拿到持有者 Pawn 时验一下：它得真是 Pawn 的子类。

        2 代的 UProperty 布局和 3 代不同（偏移字段 +0x64 对 +0x54），万一读到的是
        别的字段，Instigator 就会变成垃圾指针。所以这里要验一下。
        判据走类谱系（super 链能不能走到 Pawn），不看类名：炮塔、载具这些持有者
        的类名里根本没有 "Pawn" 字样，靠名字会误判。

        返回值：True = 归属过滤还能用；False = 偏移不可信，退回「按类名排除敌人」。

        **连续 3 次对不上才判定偏移不可信**：回主菜单再进关卡的那一刻，Instigator
        里常常先挂着一个半废对象（类指针刚被清、或已被复用），一次瞬时脏读就永久
        关掉归属过滤的话，玩家 Pawn 再也认不出来，`_fast_hold()` 跟着失灵、
        只剩每 10 秒 1200 项的慢扫兜底——表现就是“换局后补子弹失效”。
        """
        if self._owner_checked:
            return True
        if not self.pawn_cls:             # 没找到 Pawn 类，无从校验，按可信处理
            self._owner_checked = True
            return True
        cls = self._u32(pawn + self.CLS_OFF) if pawn else 0
        c = cls
        for _ in range(16):
            if not c:
                break
            if c == self.pawn_cls:
                self._sanity_bad = 0
                self._owner_checked = True
                return True
            c = self._u32(c + self.SUPER_OFF)
        self._sanity_bad += 1
        if self._sanity_bad < 3:
            return True                  # 先按可信处理：这一把暂时算“不是玩家的”，下一把再验
        cn = self._name(self._u32(cls + self.NAME_OFF) or 0) if cls else ''
        self._owner_checked = True
        self.owner_ok = False
        self._own.clear()              # 之前按错偏移判过的结论一并作废
        self._pc_cache.clear()
        log_event(f'owner sanity failed 3x: last Instigator 0x{pawn:08X} -> class "{cn}", '
                  f'player-only filter disabled')
        return False

    def _player_weapon(self, obj):
        """这把枪现在是不是在玩家手上。

        缓存里连持有者 Pawn 一起存：捡枪时对象本身可能没换，只是 Instigator 从
        敌人变成了玩家（Boomshot 这类重武器就是从敌人手里捡的），指针一变就重判。
        只多读 4 个字节，换来「换手立刻生效」。
        """
        if not self.owner_ok:
            return True                   # 归属字段没解析出来：退回老行为
        pawn = self._u32(obj + self.inst_off)
        rec = self._own.get(obj)
        now = time.time()
        if rec is not None and rec[1] == pawn:
            # 肯定结论可以贴着这地址用一小会儿，但**不能永久**：死亡重生 / 读档之后，
            # 同一个地址可能已经被别的武器对象占用，而它的 Instigator 也会重新指到
            # 玩家身上——旧结论留着，就会拿“是玩家的”去写一把其实不是的枪。
            # 反正这一拍本来就要读 4 字节 Instigator，重新判一次的代价可以忽略。
            if rec[0] and now - rec[2] < self.OWN_POS_TTL:
                return True
            if not rec[0] and now - rec[2] < self.OWN_FAIL_TTL:
                return False
        if pawn:
            pcls = self._u32(pawn + self.CLS_OFF)
            if not pcls:
                # 持有者的类指针已经读不出来了 = 换关卡时的半废对象。
                # 这一把先当“不是玩家的”（不写它），但**不据此否定归属偏移**，
                # 否则一次瞬时脏读就会把整个玩家专属过滤关掉。2 秒后自动重判。
                self._own[obj] = (False, pawn, now)
                return False
        if pawn and not self._owner_sanity(pawn):
            v = True                      # 归属偏移连续不可信：退回老行为
        else:
            v = self._pawn_is_player(pawn)
        self._own[obj] = (v, pawn, now)
        if not v and not self._owner_told:
            self._owner_told = True
            log_event(f'skip obj=0x{obj:08X}: not held by the player')
        return v

    def _usable(self):
        """真正要动的那几把。

        归属能解析时**只认归属**：玩家手上的枪一律照补，不管它叫什么名字
        （迫击炮、榴弹枪这些玩家也能捡到的重武器，类名里带 Mortar/Boomer 之类的词，
        以前会被类名黑名单误伤，所以归属一可靠就不再拿类名当判据）。
        归属解析失败时才退回「按类名排除敌人」的老办法。
        """
        out = []
        live = self._live()
        for obj, cname in live:
            if self.owner_ok:
                if not self._player_weapon(obj):
                    continue
            elif self._is_npc_weapon(cname):
                continue
            out.append((obj, cname))
        sig = (len(out), len(live), tuple(o for o, _c in out))
        if sig != self._usable_sig:
            self._usable_sig = sig
            names = ', '.join(c.replace('GearWeap_', '').replace('GearWeapon_', '')
                              for _o, c in out[:4]) or '-'
            log_event(f'usable: {len(out)} player weapon(s) of {len(live)} tracked '
                      f'(owner filter {"on" if self.owner_ok else "off"}): {names}')
        if not out and live and getattr(self, 'cheat_active', False):
            # 缓存里明明有一堆武器对象，却一把都不归玩家：多半是上一个关卡的残骸
            # （DLC 章节、读档后的新关卡）。排一次整表重扫，别拿着旧地址空转。
            self._request_rescan('weapons cached but none belongs to the player')
        return out

    def invalidate(self):
        """作废整份对象缓存。换关卡 / 换局之后，旧地址一律不再使用。"""
        self._inst = []
        self._inst_set = set()
        self._sweep_i = 0
        self._ptrs = None
        self._inst_ts = 0.0
        self._scan_try = 0.0        # 允许下一轮立刻重扫，别被重扫冷却挡住
        self._learn_ts = 0.0        # 允许下一轮立刻从缓存反推玩家控制器
        self.cancel = False
        self._snap = {}
        # 归属结论是按「具体地址 + 持有者」算的，地址整批换掉之后必须一起作废
        self._own = {}
        self._pc_cache = {}
        self._owner_checked = False
        self._sanity_bad = 0
        self._usable_sig = None
        # 玩家 controller / pawn 也是「这一局」的地址：回主菜单再进关卡后旧的已经废了。
        # 不清掉的话 _fast_hold() 会拿着旧 controller 读到垃圾，然后一直返回 0，
        # 手上那把永远进不了名单（换局后补子弹失效的直接原因之一）。
        self._my_ctrl = None
        self._my_pawn = None
        self._learn_ts = 0.0
        self._pawns = []            # Pawn 名单同样是「这一局」的地址，一起作废
        self._vweaps = []
        self._heat_cache = {}       # 类指针 -> 过热字段布局（新进程要重解析）
        self._heatprops = None
        self._heat_saved = {}       # 对象地址已作废，旧的原值也没法写回去了
        self._mask_off = None
        self._god_list, self._god_ts = [], 0.0
        if hasattr(self, '_spare_max'):
            self._spare_max = {}

    def _reset_cache(self):
        """断开连接用：类指针缓存和名字缓存是绑在具体进程上的，也必须一起作废。"""
        self.invalidate()
        self._cls_cache = {}
        self._last = {}
        self.held = None
        self._cap = {}
        self._own = {}
        self._pc_cache = {}
        self._owner_checked = False
        self._owner_told = False
        self._usable_sig = None
        self._meta = None
        self._my_ctrl = None
        self._my_pawn = None
        self.inst_off = self.ctrl_off = None
        self.pawn_cls = None
        self.owner_ok = False
        self.has_god = False
        self.health_off = self.health_max_off = None
        self.owner_link_off = None
        self.heat_off = self.heat_goal_off = None
        self._pawns = []
        self._vweaps = []
        self._god_list, self._god_ts = [], 0.0

    def _forget(self, obj):
        """只丢掉失效的那一个对象，其余继续用。玩家扔枪走这条路，不需要重扫。"""
        self._inst = [it for it in self._inst if it[0] != obj]
        self._inst_set.discard(obj)
        self._snap.pop(obj, None)
        self._last.pop(obj, None)
        self._own.pop(obj, None)
        if hasattr(self, '_spare_max'):
            self._spare_max.pop(obj, None)

    def _verify(self, obj, cls):
        """写入前的闸门：这个地址现在还是不是当初那个类的对象。

        换关卡后旧 GearWeapon 被销毁，堆块会被下一个 UObject 复用 —— 地址照样可读可写，
        但 +CLS_OFF 已经是别的类了。拿弹药的偏移往上面写，就是往别人的字段里写垃圾
        （实测能把一个指针写成 7，游戏解引用后去写 guest 0x7，当场访问冲突）。
        """
        if not self.proc:
            return False
        cur = self._u32(obj + self.CLS_OFF)
        return cur is not None and cur == cls

    def _live(self):
        """返回当前仍确认属于武器类的实例，顺手把失效的从缓存里剔掉。

        有了这个，就不再需要另设一套「读失败的次数超过阈值才判定失效」的轮询启发式：
        每次要用之前都验一次类，验不过就是失效，确定性的。
        逐个剔除：扔一把枪只丢一条。整批失效（换关卡）：作废缓存，下一轮自动重扫。
        新捡的枪靠 _sweep() 增量收进来；手上那把更直接，靠 _fast_hold() 读 Pawn.Weapon。
        """
        if getattr(self, 'cheat_active', False):
            self._fast_hold()          # 每拍：两个指针，拿到手上那把
            self._sweep()              # 内部限速，10 秒才兜底扫一小段
        if self._want_rescan and time.time() >= self._quiet_until:
            # 对象表刚整批换过（换关卡 / 回主菜单）：立刻整表重扫一次。
            # 不做这一步就只能等游标慢慢转，二十多分钟才覆盖完一圈。
            self._want_rescan = False
            self.invalidate()
            self._auto_rescan = True
            log_event('level changed: weapon cache cleared, rescanning now')
            return []
        inst = self._instances()
        if not inst:
            return []
        good, bad = [], []
        for obj, cname, cls in inst:
            (good if self._verify(obj, cls) else bad).append((obj, cname))
        if bad:
            for obj, _cname in bad:
                log_event(f'drop obj=0x{obj:08X} (class changed or object gone)')
                self._forget(obj)
            if len(bad) >= 3 and len(bad) * 2 >= len(inst):
                log_event(f'rescan: {len(bad)}/{len(inst)} weapon objects gone')
                self.invalidate()
                self._auto_rescan = True
                return []
            if inst and not good:
                # 一把都不剩：别等游标了，整表重扫
                log_event(f'rescan: no weapon object survived ({len(bad)}/{len(inst)} gone)')
                self.invalidate()
                self._auto_rescan = True
                return []
        return good

    def _obj_table(self):
        """一次性把 GObjects 的指针数组整块读进来（20 万 × 4 字节 ≈ 800KB，1 次系统调用）。"""
        data = self._u32(self.GOBJECTS)
        count = self._u32(self.GOBJECTS + 4) or 0
        if not data or not (0 < count < 800000):
            return None, 0
        raw = self.proc.read(self.GUEST + data, count * 4)
        if not raw or len(raw) != count * 4:
            return None, 0
        return [int.from_bytes(raw[i:i + 4], 'big') for i in range(0, len(raw), 4)], count

    def _cls_is_weapon(self, cls):
        """这个 UClass 指针是不是武器类（子类也算）。3 代：super 链能走到 GearWeapon。"""
        c = cls
        for _ in range(10):
            if c == self.gw_cls:
                return True
            if not c:
                return False
            c = self._u32(c + self.SUPER_OFF)
        return False

    def _weapon_cls(self, cls):
        """类指针 -> 武器类名；不是武器类返回 ''。结果按类缓存，类复用率极高。"""
        cache = self._cls_cache
        v = cache.get(cls)
        if v is not None:
            return v
        v = ''
        cn = self._name(self._u32(cls + self.NAME_OFF) or 0)
        if (cn.startswith('GearWeap') or cn.startswith('GearVWeap')) \
                and cn not in ('GearWeapon', 'GearWeaponPawn', 'GearVehicleWeapon') \
                and 'PickupFactory' not in cn and self._cls_is_weapon(cls):
            v = cn
        cache[cls] = v
        return v

    def _scan_obj(self, obj):
        """单个 UObject 指针 -> (obj, 类名, 类指针)；不是武器实例返回 None。

        每个对象只发 1 次读（一次取回名字索引 + 类指针），全量扫和增量扫共用。
        """
        if not obj:
            return None
        head = self._rd(obj + self.NAME_OFF, 12)
        if not head or len(head) != 12:
            return None
        cls = int.from_bytes(head[8:12], 'big')
        if not cls:
            return None
        cname = self._weapon_cls(cls)
        if not cname:
            return None
        if self._name(int.from_bytes(head[0:4], 'big')).startswith('Default__'):
            return None
        return obj, cname, cls

    def _cls_is_pawn(self, cls):
        """类指针是不是 Pawn 的子类（super 链能走到 Pawn）。按类缓存，类复用率极高。"""
        if not self.pawn_cls:
            return False
        cache = self._pcls_cache
        v = cache.get(cls)
        if v is not None:
            return v
        c, v = cls, False
        for _ in range(14):
            if not c:
                break
            if c == self.pawn_cls:
                v = True
                break
            c = self._u32(c + self.SUPER_OFF)
        cache[cls] = v
        return v

    def _cls_display(self, cls):
        """类指针 -> 类名（Pawn 名单显示用）。"""
        cache = self._cd_cache
        v = cache.get(cls)
        if v is None:
            v = self._name(self._u32(cls + self.NAME_OFF) or 0)
            cache[cls] = v
        return v

    def _scan_obj2(self, obj):
        """一次读，同时判「武器实例」和「Pawn 实例」。

        无敌需要知道场上有哪些 Pawn 实例（骑载具时 Controller.Pawn 是 0，
        玩家的 Pawn 挂不上玩家控制器，只能反过来枚举 Pawn 再验它的 Controller）。
        既然全量扫已经把每个对象的名字/类都读进手里了，两件事就别各扫一遍。
        """
        if not obj:
            return None, None
        head = self._rd(obj + self.NAME_OFF, 12)
        if not head or len(head) != 12:
            return None, None
        cls = int.from_bytes(head[8:12], 'big')
        if not cls:
            return None, None
        if self._name(int.from_bytes(head[0:4], 'big')).startswith('Default__'):
            return None, None
        w = None
        cname = self._weapon_cls(cls)
        if cname:
            w = (obj, cname, cls)
        p = None
        if self._cls_is_pawn(cls):
            p = (obj, self._cls_display(cls), cls)
        return w, p

    def _instances(self, force=False):
        """连接时全量扫一次，之后一直复用；只有连接失效/整批失效才重新遍历。"""
        if self._inst and not force:
            return self._inst
        now = time.time()
        if not force and now - self._scan_try < 4.0:
            return self._inst          # 刚扫过还没结果（比如关卡还在加载），先别再来一遍
        self._scan_try = now
        ptrs, _count = self._obj_table()
        if not ptrs:
            return self._inst
        out, pawns, vweaps = [], [], []
        for obj in ptrs:
            if self.cancel:      # 取消连接 / 关窗口：放弃这次扫描
                return self._inst
            w, p = self._scan_obj2(obj)
            if w:
                # 载具炮（GearVWeap_*）单独放：它们不参与补弹（弹链是游戏管理的），
                # 但玩家自己那台上的枪一样会过热，refill 里要顺手把热量清零。
                if w[1].startswith('GearVWeap'):
                    vweaps.append(w)
                else:
                    out.append(w)
            if p:
                pawns.append(p)
        self._pawns = pawns
        self._vweaps = vweaps
        if pawns:
            log_event(f'scan: {len(out)} weapon object(s), {len(pawns)} pawn object(s), '
                      f'{len(vweaps)} vehicle weapon(s)')
        if out:
            self._inst = out
            self._inst_set = {it[0] for it in out}
            self._inst_ts = time.time()
        return out or self._inst

    SWEEP_STEP = 4000            # 每轮沿游标扫多少个对象
    SWEEP_TAIL = 600             # 每轮顺便看表尾多少项（新生成的对象通常追加在末尾）
    SWEEP_EVERY = 10.0           # 平时根本不扫：手上那把走 Pawn.Weapon，这里 10 秒兜底一次

    def _sweep(self):
        """增量发现「新出现的」武器实例——现在只是兜底，不再是主路径。

        手上那把由 _fast_hold() 直接读 PlayerController.Pawn.Weapon 拿到（两个指针），
        所以捡枪不再需要等游标扫过来。这里留着是为了兜住那些「没经过手」就出现在
        世界里的武器对象，10 秒才扫一小段（约 30ms），CPU 基本看不见。
        """
        if not self._inst or not self.proc:
            return 0
        now = time.time()
        if now - self._sweep_ts < self.SWEEP_EVERY:
            return 0
        self._sweep_ts = now
        # 对象表本身不便宜（十几万项 ≈ 800KB），项数没变就一分钟内不重读
        count = self._u32(self.GOBJECTS + 4) or 0
        if self._ptrs is None or count != self._ptrs_n or now - self._ptrs_ts > 60.0:
            ptrs, _count = self._obj_table()
            if not ptrs:
                return 0
            self._ptrs, self._ptrs_n, self._ptrs_ts = ptrs, len(ptrs), now
        else:
            ptrs = self._ptrs
        n = len(ptrs)
        start = self._sweep_i % n
        seg = ptrs[max(0, n - self.SWEEP_TAIL):]
        seg = seg + ptrs[start:start + self.SWEEP_STEP]
        added = 0
        for obj in seg:
            if not obj or obj in self._inst_set:
                continue
            it = self._scan_obj(obj)
            if it:
                self._inst.append(it)
                self._inst_set.add(obj)
                added += 1
        self._sweep_i = (start + self.SWEEP_STEP) % n
        if added:
            log_event(f'sweep: +{added} weapon object(s)')
        return added

    def _learn_my_ctrl(self, force=False):
        """没认出玩家 controller 时，从缓存的武器反推一次。

        回主菜单再进关卡之后 `_my_ctrl` 要么被 invalidate() 清掉、要么指向已释放的
        旧 controller。这时候不能干等整表重扫：缓存里那几把玩家武器上的 Instigator
        就是玩家 Pawn，挨个问一遍 `_pawn_is_player()` 就能把 controller 找回来
        （几把枪 × 几个读，代价可以忽略）。找到了顺手把 _my_ctrl/_my_pawn 填上。
        """
        if not (self.inst_off and self.ctrl_off):
            return False
        now = time.time()
        if not force and now - self._learn_ts < 2.0:
            return False
        self._learn_ts = now
        for obj, _cname, _cls in self._inst:
            pawn = self._u32(obj + self.inst_off)
            if pawn and self._pawn_is_player(pawn):
                return True
        return False

    def _request_rescan(self, reason):
        """排一次整表重扫（限速，别每拍都排）。

        什么情况下必须重扫：整份缓存已经和当前关卡对不上了（换关卡、读档、
        回主菜单再进、玩 DLC 章节）。对象总数跳变那条路只在跳变 >2000 时才触发，
        两个关卡对象数相近时它就哑了——2026-12-25 玩 DLC 就是这么失效的。
        这里给一个更“语义化”的触发点：连玩家控制器都反推不出来，说明缓存里的
        枪一把都不是这个关卡的，重扫立刻排上。
        """
        now = time.time()
        if now - self._rescan_req_ts < 6.0:
            return False
        self._rescan_req_ts = now
        self._want_rescan = True
        self._quiet_until = min(self._quiet_until, now)     # 立刻生效，不用等静默期
        log_event(f'rescan requested: {reason}')
        return True

    def _fast_hold(self):
        """把「玩家现在手上拿的那把」直接塞进缓存。

        捡枪时游戏会新建一个武器对象，它落在对象表的哪个格子是随机的：
        逐项扫一圈要十几万次读，落在游标后面就得等很久才被 _sweep() 发现——
        这就是「刚捡起来要等一会儿才补」的原因。
        这里换个更直接的问法：读 PlayerController.Pawn.Weapon，一次两个指针，
        捡枪后一拍（150ms）就知道手上是谁，顺便把它标成「玩家的」——
        这把枪是玩家 Pawn 的 Weapon 字段，已经是铁证，不用再靠 Instigator 猜。
        """
        if not (self.weapon_off and self.pawn_off):
            return 0
        if not self._my_ctrl:
            if not self._learn_my_ctrl():
                return 0
        pawn = self._u32(self._my_ctrl + self.pawn_off) if self._my_ctrl else 0
        if not pawn or not self._pawn_is_player(pawn):
            # 换关卡/回主菜单/复活后，旧 controller 地址作废，读出来的 Pawn 不成立。
            # 扔掉旧指针，改从缓存武器反推；推不出来就等下一拍，绝不拿垃圾地址去写。
            if self._my_ctrl:
                log_event('player controller stale (level change?) -> re-learning')
            self._my_ctrl = None
            self._my_pawn = None
            if not self._learn_my_ctrl(force=True):
                # 反推也失败 = 缓存里那些枪全是旧关卡的残骸，怎么问都问不出玩家。
                # 不在这里排重扫的话，就会一直拿着旧对象空转（2026-12-25 玩 DLC 时
                # 就是这个状态：日志里 0 player weapon(s) of 2 tracked，一直不重扫）。
                self._request_rescan('no player controller after level change')
                return 0
            pawn = self._u32(self._my_ctrl + self.pawn_off) if self._my_ctrl else 0
            if not pawn:
                return 0
        if pawn and self._my_pawn and pawn != self._my_pawn:
            # 玩家 Pawn 换人了：死亡重生 / 读档 / 上下载具。旧归属结论一律作废，
            # 否则「这把枪是玩家的」会粘在旧地址上——重生后同一地址可能已经是敌人的枪，
            # 拿着旧结论去写就是往敌人枪里塞子弹（也可能写到半废对象上）。
            self._own.clear()
            self._pc_cache.clear()
            self._owner_told = False
            self._god_list, self._god_ts = [], 0.0     # 死了的那个 Pawn 别再抬血
            log_event(f'player pawn changed 0x{(self._my_pawn or 0):08X} -> 0x{pawn:08X} '
                      f'(respawn/reload) -> ownership cache cleared')
        self._my_pawn = pawn
        obj = self._u32(pawn + self.weapon_off)
        if not obj:
            return 0
        # 「这把枪是玩家 Pawn 的 Weapon 字段」是铁证：不管它先前在缓存里被怎么判过，
        # 这里都按玩家记一次。以前对“已在缓存”的对象直接 return，于是某次在换关卡
        # 窗口里判出的“不是玩家的”会永久粘在这把枪上（火焰喷射器补不到就是这原因）。
        self._own[obj] = (True, pawn, time.time())
        if obj in self._inst_set:
            return 0
        it = self._scan_obj(obj)
        if not it:
            return 0
        self._inst.append(it)
        self._inst_set.add(obj)
        log_event(f'held weapon 0x{obj:08X} {it[1]} -> tracked (Pawn.Weapon)')
        return 1

    # ---------------- 无敌 ----------------
    def _god_pawns(self):
        """玩家自己那几个 Pawn 的地址（1 秒算一次，别每拍全表问一遍）。

        两条来路：
        ① Pawn.Weapon 链上认出来的 _my_pawn —— 步行时这就是玩家本体；
        ② 整表扫时收集的 Pawn 名单里，Controller 是玩家控制器的那些 —— 骑载具时
           Controller.Pawn 读出来是 0，玩家本体挂不上控制器，但「这个人的 Pawn」
           身上带着玩家控制器，反着查就能找到（实测骑 Reaver 时是 GearWeaponPawn）。
        队友的控制器是 AI，第 ② 条不会命中，所以不会顺手把 Dom 做成无敌。
        """
        now = time.time()
        if self._god_list and now - self._god_ts < 1.0:
            return self._god_list
        out, seen = [], set()
        p = self._my_pawn
        if p:
            out.append(p)
            seen.add(p)
        for obj, _cn, _cls in list(self._pawns):
            if obj in seen:
                continue
            hit = self._pawn_is_player(obj)
            # 座位 Pawn 的 Controller 有时读不出来，但它的 Owner 本身就是玩家控制器
            if not hit and self.owner_link_off:
                hit = self._ctrl_is_player(self._u32(obj + self.owner_link_off))
            if hit:
                out.append(obj)
                seen.add(obj)
        # 沿着 Owner / Instigator 链补两圈：骑载具时玩家本体挂在座位 Pawn 名下
        # （Marcus.Owner = 玩家座位 Pawn），玩家骑的那台车又反过来以本体为 Instigator。
        if self.owner_link_off or self.inst_off:
            for _ in range(2):
                more = []
                for obj, _cn, _cls in list(self._pawns):
                    if obj in seen:
                        continue
                    if self.owner_link_off and self._u32(obj + self.owner_link_off) in seen:
                        more.append(obj)
                    elif self.inst_off and self._u32(obj + self.inst_off) in seen:
                        more.append(obj)
                if not more:
                    break
                for obj in more:
                    out.append(obj)
                    seen.add(obj)
        self._god_list, self._god_ts = out, now
        return out

    def god_apply(self):
        """把玩家 Pawn 的血量钉回上限：只抬不降，已经死了的不复活。

        为什么是「抬到上限」而不是「写个很大的数」：血量条、受击红屏、脚本判定
        全都是拿 Health / HealthMax 算的，改上限会让 HUD 和剧情判断一起乱；
        每拍抬回上限则等价于「这一下打空了」，肉眼就是血条不动。
        也不是写 bCanBeDamaged=False：那会把「必须受伤」的脚本段（处决、剧情杀）
        一并挡掉，容易卡关。死了（Health<=0）就一个字节都不写，交给游戏正常流程。
        """
        if not (self.health_off and self.health_max_off):
            return 0
        if not self._churn_gate():
            return 0
        n = 0
        for pawn in self._god_pawns():
            hp = self._u32(pawn + self.health_off)
            hm = self._u32(pawn + self.health_max_off)
            if hp is None or hm is None:
                continue
            if hp <= 0 or hm <= 0 or hm > 100000 or hp >= hm:
                continue
            if self._w32(pawn, self.health_off, hm, 'god'):
                n += 1
        return n

    def _read_ammo(self, obj):
        raw = self._rd(obj + self.USED_OFF, 12)
        flg = self._rd(obj + self.FLAG_OFF, 4)
        if not raw or len(raw) != 12 or not flg or len(flg) != 4:
            return None
        used = int.from_bytes(raw[0:4], 'big')
        mag = int.from_bytes(raw[4:8], 'big')
        spare = int.from_bytes(raw[8:12], 'big')
        if used > 1000000 or mag > 1000000 or spare > 1000000:
            return None         # 数值离谱 = 这块内存已经不属于武器了，别读、更别写
        return used, mag, spare, int.from_bytes(flg, 'big')

    def rows(self):
        res = []
        for obj, cname in self._usable():
            v = self._read_ammo(obj)
            if v is None:
                continue
            used, mag, spare, flag = v
            last = self._last.get(obj)
            # 弹药数值刚刚变过的，就是玩家手上这把
            if last is not None and (last[0] != used or last[1] != spare):
                self.held = obj
            self._last[obj] = (used, spare)
            # 手雷的“每匣”字段不可信：审判里 CriticalAmmoCount 读出来是 3
            # （其实是它的备弹上限），游戏内实际是「备弹 + 手上 1 颗」。
            # 这里只为显示改一下，不参与任何写入。
            if 'Grenade' in cname and mag > 1:
                mag = 1
            res.append((f'0x{obj:08X}', cname, used, mag, mag - used, spare,
                        bool(flag & self.INF_SPARE_BIT), obj))
        # 失效判定已经在 _live() 里按「类是否还对得上」做掉了，这里不再靠读失败次数猜
        # 还没识别出手上这把时，先把弹药最多的实弹武器当默认显示
        if res and self.held not in {r[7] for r in res}:
            real = [r for r in res if r[3] > 0]
            self.held = max(real or res, key=lambda r: r[4] + r[5])[7]
        res.sort(key=lambda r: (r[7] != self.held, -r[2]))
        return [r[:7] for r in res]

    def freeze_snapshot(self):
        """（界面已经没有「数值冻结」这个开关了，freeze_* 只留作回归测试与备用）"""
        self._snap = {}
        for obj, _cname in self._usable():
            v = self._read_ammo(obj)
            if v is None:
                continue
            self._snap[obj] = (v[0], v[2])
        return len(self._snap)

    def freeze_apply(self):
        """只把「已用发数」按开启那一刻的值冻住，永远不写备弹。

        22:26:24 那次崩溃的现场：换关卡后 78 毫秒，我们把 300 写回备弹
        （SPARE_OFF +0x4AC），3 毫秒后游戏在 sub_8234F700 里拿着空指针往 +7 写，
        崩溃转储里 r12 正好等于 obj+0x4AC，那片内存就是我们写进去的 0x12C。
        备弹是「弹匣数 × 每匣容量」的派生值，被外部塞进一个旧值时，
        游戏算下标就会越界。无限子弹只需要已用数不涨，不需要动备弹。
        """
        if not self._churn_gate():
            return 0
        n = 0
        for obj, _cname in self._usable():
            v = self._read_ammo(obj)
            if v is None:
                continue
            used, _mag, spare, _flag = v
            if obj not in self._snap:
                self._snap[obj] = (used, spare)
                continue
            used0 = self._snap[obj][0]
            if used != used0 and self._w32(obj, self.USED_OFF, used0, 'freeze'):
                n += 1
        return n

    def _f32(self, obj, off):
        """读一个 float 属性（UE3 里 guest 是大端，直接 unpack）。"""
        if not off:
            return None
        raw = self._rd(obj + off, 4)
        if not raw or len(raw) != 4:
            return None
        v = struct.unpack('>f', raw)[0]
        if v != v or abs(v) > 1e6:
            return None
        return v

    def _caps(self, obj):
        """(每匣容量, 备弹上限)：直接读游戏自己的设计字段。

        偏移来自属性表（UProperty 的偏移字段 +0x54）：
          3 代   WeaponMagSize +0x3BC / WeaponMaxSpareAmmo +0x3C0（float）
          2 代   WeaponMagSize +0x418 / WeaponMaxSpareAmmo +0x41C（float，
                 布局不同，偏移字段在 +0x64，靠 AmmoUsedCount=+0x4A4 反推）
        读不到就返回 (None, None)，由调用方退回「学到的最大值」。
        """
        return self._f32(obj, self.MAGSIZE_OFF), self._f32(obj, self.CAP_OFF)

    def _pair(self, obj):
        """(已用, 备弹)。3 代/审判的 _read_ammo 是 (used, mag, spare, flag)，
        2 代是 (used, spare, mags)，所以单独抽一层。"""
        v = self._read_ammo(obj)
        return None if v is None else (v[0], v[2])

    # 敌人/场景武器绝不动（它们的弹药是 AI 自己算的，被外部塞进一个满值后，
    # AI 重装时的下标计算会崩：2026-12-22 01:16 那次就是一个 Locust AR 被写成
    # 306 之后，游戏拿着 obj+0x4AC 往 guest 0xFFFFFFFF 写）。
    # 归属判定已经能精确区分玩家/AI（见 _resolve_owner_fields），这里是第二道保险，
    # 只在归属字段解析失败时才会真正起作用。
    NPC_HINTS = ('Locust', 'Turret', 'Melee', 'Mortar', 'Boomer', 'Corpser', 'Ticker',
                 'Wretch', 'Kantus', 'Theron', 'Grenadier', 'Drone', 'Brumak', 'Skorge',
                 'RAAM', 'Lambent', 'Reaver', 'Nemacyst', 'Shrieker', 'Serapede',
                 'Barge', 'Siege', 'Trap')

    def _is_npc_weapon(self, cname):
        low = cname.lower()
        return any(h.lower() in low for h in self.NPC_HINTS)

    def refill(self):
        """补满 = 已用清零 + 备弹补到「这把枪自己的上限」。

        只处理玩家自己手上的武器（`_usable()` 已经按 Instigator→Controller 判过归属），
        敌人和队友的枪一发都不碰。上限直接读游戏的设计字段 `WeaponMaxSpareAmmo`（float），
        每把枪各不相同，不是写死的常量。读不到设计值时退回「同类武器见过的最大备弹」，
        再不行就什么都不写。写入闸门：已用必须为 0（平静时刻），且只往上抬。
        """
        if not self._churn_gate():
            return 0
        n = 0
        for obj, cname in self._usable():
            n += self._cool(obj)
            pair = self._pair(obj)
            if pair is None:
                continue
            used, spare = pair
            if used and self._w32(obj, self.USED_OFF, 0, 'refill'):
                n += 1
            _mag_f, cap_f = self._caps(obj)
            cap = int(round(cap_f)) if cap_f and 0 < cap_f <= 5000 else 0
            if not cap:
                cap = self._cap.get(cname, 0)        # 兜底：见过的最大值
            if not used and spare > cap and cap > 0:
                self._cap[cname] = spare             # 实际比设计值还高（改过的档），以实际为准
                cap = spare
            elif not used and spare > self._cap.get(cname, 0):
                self._cap[cname] = spare
            if not used and 0 < cap <= 5000 and spare < cap:
                if self._w32(obj, self.SPARE_OFF, cap, 'refill'):
                    n += 1
        n += self._cool_mounted()
        return n

    def _cool_mounted(self):
        """载具炮（GearVWeap_*）的过热：只清玩家自己那台载具上的枪。

        载具炮不参与补弹（弹链由游戏自己管，写错了容易把载具搞坏），但玩家骑在
        Reaver 上开的那些炮同样有 CurrentBarrelHeat，热量到顶一样会停火冷却。
        归属判据跟无敌用同一套：炮的 Instigator / Owner 落在「玩家侧对象」
        （玩家的座位 Pawn、玩家本体、玩家那台载具）里，才算玩家的。
        敌人 Reaver 上的炮归 AI 座位 Pawn 所有，一个字节都不碰。
        """
        if not self._vweaps:
            return 0
        side = set(self._god_pawns())
        if not side:
            return 0
        n = 0
        for obj, _cn, _cls in list(self._vweaps):
            inst = self._u32(obj + self.inst_off) if self.inst_off else 0
            own = self._u32(obj + self.owner_link_off) if self.owner_link_off else 0
            if inst in side or own in side:
                n += self._cool(obj)
        return n

    def _cool(self, obj):
        """把一把枪的过热按住（两种机制都要管）。

        ① 热量插值式：GearWeapon 上的 CurrentBarrelHeat / GoalBarrelHeat（float），
           打到 MaxBarrelHeat 才会置 bOverheated。每拍清零就永远到不了上限。
        ② 计时式：布鲁马克侧炮（GearWeap_BrumakWeaponBase）、特洛伊卡、转管炮这类，
           根本没有热量插值，而是「连射超过 MaxFiringTimeBeforeOverheat 秒 → 置
           bOverheated → 冷却 CooldownTime 秒」。对这种枪清零 CurrentBarrelHeat
           毫无效果（2026-12-25 用户实测「载具武器还是过热」就是这个原因）。
           处理办法：把 bOverheated 位清掉，并把 MaxFiringTimeBeforeOverheat 抬到
           HEAT_MAX_FIRE（1 小时），等于永远射不到那个阈值；关闭开关/断开时还原。

        设计值里只临时改 MaxFiringTimeBeforeOverheat 一项，而且原值记在
        _heat_saved 里、关掉就写回去；MaxBarrelHeat / CooldownTime 一个字节不动。
        """
        spec = self._heat_spec(self._u32(obj + self.CLS_OFF))
        n = 0
        for key, fallback in (('heat', self.heat_off), ('goal', self.heat_goal_off)):
            off = spec.get(key) or fallback
            if not off:
                continue
            raw = self._rd(obj + off, 4)
            if raw and len(raw) == 4 and int.from_bytes(raw, 'big'):
                if self._w32(obj, off, 0, 'cool'):
                    n += 1
        n += self._overheat_off(obj, spec)
        return n

    def _overheat_off(self, obj, spec):
        """计时式过热：清 bOverheated 位 + 抬高过热阈值。"""
        n = 0
        ov = spec.get('over')
        if ov and ov[1]:
            off, mask = ov
            word = self._u32(obj + off)
            if word is not None and (word & mask):
                if self._w32(obj, off, word & ~mask & 0xFFFFFFFF, 'cool-flag'):
                    n += 1
        mf = spec.get('maxfire')
        if mf:
            cur = self._f32(obj, mf)
            if cur is not None and 0 < cur < self.HEAT_MAX_FIRE:
                key = (obj, mf)
                if key not in self._heat_saved:
                    self._heat_saved[key] = cur
                bits = int.from_bytes(struct.pack('>f', self.HEAT_MAX_FIRE), 'big')
                if self._w32(obj, mf, bits, 'heatmax'):
                    n += 1
        return n

    def restore_heat(self):
        """关掉无限子弹 / 断开前：把改过的 MaxFiringTimeBeforeOverheat 写回原值。"""
        n = 0
        for (obj, off), v in list(self._heat_saved.items()):
            bits = int.from_bytes(struct.pack('>f', v), 'big')
            if self._w32(obj, off, bits, 'heatmax-off'):
                n += 1
        self._heat_saved.clear()
        return n

    def _mask_offset(self):
        """BoolProperty 的掩码字段在自己的结构体里，位置各作不同（2 代 +0x84，审判 +0x68）。

        不写死：拿一批 BoolProperty 试候选偏移。真正的掩码字段有两个特征：
        值全是「单 bit」，而且是 32 个不同的 bit 轮流用（同一个偏移槽上最多挤 32 个
        bool）。像 +0x44/+0x48 那种「全是 1」的字段（数组维度之类）只有 1 种取值，
        直接淘汰。一局只探一次。
        """
        if self._mask_off is not None:
            return self._mask_off
        meta = self._meta_scan()
        props = [o for o, _n, _c, cn in (meta['objs'] if meta else [])
                 if cn == 'BoolProperty'][:120]
        best, best_score = 0, 3          # 至少要有 4 种不同的 bit 才算
        for off in range(0x40, 0xB0, 4):
            seen = set()
            for p in props:
                v = self._u32(p + off) or 0
                if v and (v & (v - 1)) == 0:      # 单 bit
                    seen.add(v)
            if len(seen) > best_score:
                best, best_score = off, len(seen)
        self._mask_off = best
        if best:
            log_event(f'heat: BoolProperty mask field +0x{best:X} '
                      f'(auto-detected, {best_score} distinct bits)')
        return best

    def _heat_index(self):
        """只把四个热相关属性挑出来建索引（按名字），一局只建一次。"""
        if self._heatprops is not None:
            return self._heatprops
        want = ('CurrentBarrelHeat', 'GoalBarrelHeat', 'bOverheated',
                'MaxFiringTimeBeforeOverheat')
        idx = {k: [] for k in want}
        meta = self._meta_scan()
        for obj, nidx, _cls, cn in (meta['objs'] if meta else []):
            if cn not in ('FloatProperty', 'BoolProperty'):
                continue
            nm = self._name(nidx)
            if nm not in idx:
                continue
            outer = self._u32(obj + self.OUTER_OFF)
            off = self._u32(obj + self.PROP_OFF)
            if outer and off:
                idx[nm].append((outer, off, obj))
        self._heatprops = idx
        return idx

    def _heat_spec(self, cls):
        """类指针 -> 这个类族的过热字段布局（按属性名 + 继承深度解析，不写死）。"""
        if not cls:
            return {}
        spec = self._heat_cache.get(cls)
        if spec is not None:
            return spec
        hier = self._hier(cls)
        idx = self._heat_index()
        spec = {'heat': 0, 'goal': 0, 'over': None, 'maxfire': 0}
        for nm, key in (('CurrentBarrelHeat', 'heat'), ('GoalBarrelHeat', 'goal'),
                        ('MaxFiringTimeBeforeOverheat', 'maxfire')):
            best, depth = 0, -1
            for outer, off, _p in idx[nm]:
                d = hier.get(outer)
                if d is None:
                    continue
                if d > depth:
                    best, depth = off, d
            spec[key] = best
        moff = self._mask_offset()
        depth = -1
        for outer, off, pobj in idx['bOverheated']:
            d = hier.get(outer)
            if d is None or d <= depth:
                continue
            mask = (self._u32(pobj + moff) or 0) if moff else 0
            spec['over'] = (off, mask)
            depth = d
        self._heat_cache[cls] = spec
        return spec

    def set_native_flag(self, on):
        if not self._churn_gate():
            return 0
        n = 0
        for obj, _cname in self._usable():
            v = self._read_ammo(obj)
            if v is None:
                continue
            flag = v[3]
            nv = (flag | self.INF_SPARE_BIT) if on else (flag & ~self.INF_SPARE_BIT)
            if nv != flag and self._w32(obj, self.FLAG_OFF, nv, 'native'):
                n += 1
        return n

    def _owner_text(self):
        """界面提示里那句「只管玩家手上的武器」。"""
        if self.owner_ok:
            return (f'只管玩家武器（Instigator +0x{self.inst_off:X} → '
                    f'Controller +0x{self.ctrl_off:X}）',
                    f'player weapons only (Instigator +0x{self.inst_off:X} → '
                    f'Controller +0x{self.ctrl_off:X})')
        return ('归属字段没解析出来，退回按类名排除敌人',
                'owner fields unresolved — falling back to weapon class names')

    def hint(self):
        if not self.gw_cls:
            return tr('未找到 GearWeapon 类，可能还在读地图／版本不匹配',
                      'GearWeapon class not found — still loading, or a different build')
        own = self._owner_text()
        return tr(f'GObjects {self.info.get("objects", 0):,} 个对象，'
                  f'GearWeapon 类 0x{self.gw_cls:X}，弹药 +0x454/+0x458/+0x45C，'
                  f'每匣 +0x3BC、上限 +0x3C0（运行时读取）｜{own[0]}',
                  f'GObjects {self.info.get("objects", 0):,} objects · '
                  f'GearWeapon class 0x{self.gw_cls:X} · ammo +0x454/+0x458/+0x45C · '
                  f'mag +0x3BC, cap +0x3C0 (read at runtime) | {own[1]}')


class Gow2Backend(Gow3Backend):
    """战争机器 2（TU6 / COGBox rexglue 移植版）

    字段与 3 代同名但偏移不同，且没有直接的 MagazineSize：
    弹匣容量 = SpareAmmoCount / 剩余弹匣数（Lancer 300/6=50，手枪 96/8=12）。
    """

    exe = 'gow2.exe'
    implemented = True
    has_native = False            # 该作没有可用的原生无限弹药位
    refill_label = '无限子弹\n只补玩家手上的枪，手雷这类小数量也补回'
    refill_label_en = 'Infinite ammo\nPlayer weapons only, small items (grenades) included'
    native_label = ('游戏原生无限弹药/备弹\n'
                    '切 0x344 bit31、0x2B0 bit28（GOW2 未验证）')
    native_label_en = ('Native infinite ammo/reserve\n'
                       'toggles 0x344 bit31 and 0x2B0 bit28 (unverified in GOW2)')

    GNAMES = 0x83158BC8
    GOBJECTS = 0x83158BF4

    SUPER_OFF = 60
    PROP_OFF = 0x64               # 2 代的 UProperty 布局不同（3 代是 +0x54）

    USED_OFF = 0x4A4
    SPARE_OFF = 0x4AC
    MAGS_OFF = 0x4B0              # InitialMagazines（常数，不是剩余弹匣数）
    MAGSIZE_OFF = 0x418           # WeaponMagSize (float)：每匣容量
    CAP_OFF = 0x41C               # WeaponMaxSpareAmmo (float)：备弹上限，每把枪各不相同
    FLAG_OFF = 0x2B0              # bInfiniteSpareAmmo（该作没有实际作用，按钮已去掉）
    INF_SPARE_BIT = 0x80000000

    def __init__(self):
        super().__init__()
        self._spare_max = {}
        self._name_max = {}         # 同类武器见过的最大备弹（手雷补满靠它，才能补到 4 而不是 1）

    def _reset_cache(self):
        super()._reset_cache()
        self._spare_max = {}
        self._name_max = {}

    def _cls_is_weapon(self, cls):
        """2 代：类指针的「类」得是 Class，说明它本身是个 UClass。

        （2 代绕 super 链不稳，用这个判据更可靠；两代共用的 _scan_obj/_sweep 都调它。）
        """
        cc = self._u32(cls + self.CLS_OFF)
        return bool(cc) and self._name(self._u32(cc + self.NAME_OFF) or 0) == 'Class'

    def _read_ammo(self, obj):
        raw = self._rd(obj + self.USED_OFF, 16)
        if not raw or len(raw) != 16:
            return None
        used = int.from_bytes(raw[0:4], 'big')
        spare = int.from_bytes(raw[8:12], 'big')
        mags = int.from_bytes(raw[12:16], 'big')
        if used > 100000 or spare > 100000 or mags > 1000:
            return None         # 数值离谱 = 这块内存已经不属于武器了，别读、更别写
        return used, spare, mags

    def _pair(self, obj):
        v = self._read_ammo(obj)          # 2 代是 (used, spare, mags)
        return None if v is None else (v[0], v[1])

    def rows(self):
        res = []
        for obj, cname in self._usable():
            v = self._read_ammo(obj)
            if v is None:
                continue
            used, spare, mags = v
            mag_f, _cap_f = self._caps(obj)
            mag = int(round(mag_f)) if mag_f and mag_f > 0 else (spare // mags if mags else 0)
            if mag and used > mag:
                mag = used
            last = self._last.get(obj)
            if last is not None and (last[0] != used or last[1] != spare):
                self.held = obj
            self._last[obj] = (used, spare)
            # 记住这把武器「见过的最好状态」：数值 + 类名。
            # 类名一起存，是为了防止对象地址被别的武器复用时，把旧枪的上限写进新枪。
            prev = self._spare_max.get(obj)
            if prev is None or spare > prev[0]:
                self._spare_max[obj] = (spare, cname)
            if spare > self._name_max.get(cname, 0):
                self._name_max[cname] = spare        # 同类武器共用的容量上限（读不到设计值时兜底）
            res.append((f'0x{obj:08X}', cname, used, mag, mag - used, spare, False, obj))
        # 失效判定已经并入 _live()（看类指针还对不对得上），不再靠读失败次数猜
        if res and self.held not in {r[7] for r in res}:
            real = [r for r in res if r[5] > 0]
            self.held = max(real or res, key=lambda r: r[4] + r[5])[7]
        res.sort(key=lambda r: (r[7] != self.held, -r[2]))
        return [r[:7] for r in res]

    def freeze_snapshot(self):
        self._snap = {}
        for obj, _cname in self._usable():
            v = self._read_ammo(obj)
            if v is not None:
                self._snap[obj] = (v[0], v[1])
        return len(self._snap)

    def freeze_apply(self):
        """同 3 代：只冻住已用发数，不写备弹（原因见 Gow3Backend.freeze_apply）。"""
        if not self._churn_gate():
            return 0
        n = 0
        for obj, _cname in self._usable():
            v = self._read_ammo(obj)
            if v is None:
                continue
            used = v[0]
            if obj not in self._snap:
                self._snap[obj] = (used, v[1])
                continue
            used0 = self._snap[obj][0]
            if used != used0 and self._w32(obj, self.USED_OFF, used0, 'freeze'):
                n += 1
        return n

    def set_native_flag(self, on):
        return 0

    def hint(self):
        if not self.gw_cls:
            return tr('未找到 GearWeapon 类，可能还在读地图／版本不匹配',
                      'GearWeapon class not found — still loading, or a different build')
        own = self._owner_text()
        return tr(f'GObjects {self.info.get("objects", 0):,} 个对象，'
                  f'GearWeapon 类 0x{self.gw_cls:X}，弹药 +0x4A4/+0x4AC，'
                  f'每匣 +0x418、上限 +0x41C（运行时读取）｜{own[0]}',
                  f'GObjects {self.info.get("objects", 0):,} objects · '
                  f'GearWeapon class 0x{self.gw_cls:X} · ammo +0x4A4/+0x4AC · '
                  f'mag +0x418, cap +0x41C (read at runtime) | {own[1]}')


class GowjBackend(Gow3Backend):
    """战争机器：审判（TU4 / COGBox rexglue 移植版）

    槽位取自 GearsJ 自己的 cheats.cpp：GNames 0x8355A328、GObjects 0x8355A368，
    UObject 布局文本 "32,40,44,52,64,68,60,68,84,104,8,0,1" —— 与 3 代完全一致
    （name +44、class +52、super +64、children +68、next +60、property offset +84、
    bool 掩码 +104、Outer +40）。

    弹药字段不写死：连接时按属性表（UProperty 的 Outer 逐个比对）自己解析出
    AmmoUsedCount / SpareAmmoCount / MagazineSize 的偏移，找不到就直接判连接失败，
    绝不往猜出来的地址写东西。
    """

    exe = 'gowj.exe'
    implemented = True
    has_native = True              # 实测该作有 GearWeapon.bInfiniteSpareAmmo，按钮常驻

    GNAMES = 0x8355A328
    GOBJECTS = 0x8355A368

    # 实测值：bInfiniteSpareAmmo 在 GearWeapon +0x2C8，掩码 0x00200000
    FLAG_OFF = 0x2C8
    INF_SPARE_BIT = 0x00200000
    native_label = '游戏原生无限备弹标志\n切 bInfiniteSpareAmmo（+0x2C8 bit21）'
    native_label_en = 'Native infinite reserve flag\nbInfiniteSpareAmmo (+0x2C8 bit21)'

    OUTER_OFF = 40
    PROP_OFF = 84
    MASK_OFF = 104
    PROP_CLS = ('IntProperty', 'ByteProperty', 'UInt32Property', 'BoolProperty',
                'FloatProperty', 'ObjectProperty')
    NUM_FIELDS = ('AmmoUsedCount', 'SpareAmmoCount', 'MagazineSize', 'CriticalAmmoCount',
                  'RemainingMags', 'Mags')
    FLOAT_FIELDS = ('WeaponMaxSpareAmmo', 'WeaponMagSize')
    BOOL_FIELDS = ('bInfiniteSpareAmmo', 'bInfiniteAmmo')

    # 审判的偏移全靠运行时解析，所以这两个默认为 None（别拿 3 代的 0x3BC 去读）
    MAGSIZE_OFF = None
    CAP_OFF = None

    def __init__(self):
        super().__init__()
        self.used_off = None
        self.spare_off = None
        self.mag_off = None
        self.mags_off = None
        self.flag_off = None
        self.flag_mask = 0
        self._note_zh = ''
        self._note_en = ''

    # ---------------- 属性表解析 ----------------
    def _resolve_fields(self):
        meta = self._meta_scan()          # 与归属解析共用同一次遍历
        if not meta:
            return False
        objs = meta['objs']

        # 武器类谱系：super 链能走到 GearWeapon 的那些类
        hier = {self.gw_cls}
        for obj in meta['classes'].values():
            c = obj
            for _ in range(12):
                if c == self.gw_cls:
                    hier.add(obj)
                    break
                if not c:
                    break
                c = self._u32(c + self.SUPER_OFF)

        found = {}
        for obj, nidx, _cls, _cn in objs:
            if self.cancel:
                return False
            nm = self._name(nidx)
            if nm not in self.NUM_FIELDS and nm not in self.BOOL_FIELDS \
                    and nm not in self.FLOAT_FIELDS:
                continue
            outer = self._u32(obj + self.OUTER_OFF)
            if not outer or outer not in hier:
                continue
            off = self._u32(obj + self.PROP_OFF)
            if not off:
                continue
            mask = self._u32(obj + self.MASK_OFF) or 0
            prev = found.get(nm)
            if prev is None or (outer == self.gw_cls and prev[2] != self.gw_cls):
                found[nm] = (off, mask, outer)

        if 'AmmoUsedCount' not in found or 'SpareAmmoCount' not in found:
            self._note_zh = '属性表里没找到 AmmoUsedCount / SpareAmmoCount'
            self._note_en = 'AmmoUsedCount / SpareAmmoCount not found in the property table'
            return False

        self.used_off = found['AmmoUsedCount'][0]
        self.spare_off = found['SpareAmmoCount'][0]
        cap = found.get('MagazineSize') or found.get('CriticalAmmoCount')
        self.mag_off = cap[0] if cap else None
        mags = found.get('RemainingMags') or found.get('Mags')
        self.mags_off = mags[0] if mags else None
        # 设计上限（float）：有就用它当补满目标，没有就退回「学到的最大值」
        capf = found.get('WeaponMaxSpareAmmo')
        magf = found.get('WeaponMagSize')
        self.CAP_OFF = capf[0] if capf else None
        self.MAGSIZE_OFF = magf[0] if magf else None
        flag = found.get('bInfiniteSpareAmmo') or found.get('bInfiniteAmmo')
        self.flag_off = flag[0] if flag else None
        self.flag_mask = flag[1] if flag else 0

        self.USED_OFF = self.used_off
        self.SPARE_OFF = self.spare_off
        if self.flag_off:
            self.FLAG_OFF = self.flag_off
            self.INF_SPARE_BIT = self.flag_mask
        zh = (f'已用 +0x{self.used_off:X}、备弹 +0x{self.spare_off:X}'
              + (f'、容量 +0x{self.mag_off:X}' if self.mag_off else '（无容量字段）'))
        en = (f'used +0x{self.used_off:X}, reserve +0x{self.spare_off:X}'
              + (f', magazine +0x{self.mag_off:X}' if self.mag_off else ' (no magazine field)'))
        if self.flag_off:
            zh += f'、原生位 +0x{self.flag_off:X} 掩码 0x{self.flag_mask:08X}'
            en += f', native flag +0x{self.flag_off:X} mask 0x{self.flag_mask:08X}'
        if self.CAP_OFF:
            zh += f'、备弹上限 +0x{self.CAP_OFF:X}（设计值）'
            en += f', reserve cap +0x{self.CAP_OFF:X} (design value)'
        self._note_zh, self._note_en = zh, en
        return True

    def _after_connect(self):
        meta = self._meta_scan()
        if not meta:
            return False
        self.gw_cls = meta['classes'].get('GearWeapon')
        if not self.gw_cls:
            self._note_zh = '没找到 GearWeapon 类（可能还在读地图）'
            self._note_en = 'GearWeapon class not found (the level may still be loading)'
            self.fail(self._note_zh, self._note_en)
            return False
        if self.cancel:
            return False
        if not self._resolve_fields():
            self.fail(self._note_zh or '弹药字段识别失败', self._note_en or 'Ammo fields not resolved')
            return False
        self._resolve_owner_fields()
        count = self._u32(self.GOBJECTS + 4) or 0
        self.info = dict(objects=count, gearweapon=self.gw_cls)
        # 属性表里真有这个位才让按钮生效（万一换个版本没有，按钮点了也只是空转）
        self.has_native = self.flag_off is not None
        self.invalidate()
        self._meta = None
        return 0 < count < 800000

    def set_native_flag(self, on):
        if not self.flag_off:          # 没读到属性就不写，绝不动猜出来的地址
            return 0
        return super().set_native_flag(on)

    def _read_ammo(self, obj):
        u = self._rd(obj + self.used_off, 4)
        s = self._rd(obj + self.spare_off, 4)
        if not u or not s or len(u) != 4 or len(s) != 4:
            return None
        used = int.from_bytes(u, 'big')
        spare = int.from_bytes(s, 'big')
        if used > 1000000 or spare > 1000000:
            return None
        mag = 0
        if self.mag_off:
            m = self._rd(obj + self.mag_off, 4)
            if m and len(m) == 4:
                mag = int.from_bytes(m, 'big')
                if mag > 1000000:
                    mag = 0
        if not mag and self.mags_off:
            mm = self._rd(obj + self.mags_off, 4)
            if mm and len(mm) == 4:
                mags = int.from_bytes(mm, 'big')
                if 0 < mags < 1000 and spare:
                    mag = spare // mags
        if not mag:
            mag = max(spare, used, 1)     # 容量未知时用它兜底，只影响“弹匣 x/y”的显示
        flag = 0
        if self.flag_off:
            f = self._rd(obj + self.flag_off, 4)
            if f and len(f) == 4:
                flag = int.from_bytes(f, 'big')
        return used, mag, spare, flag

    def hint(self):
        if not self.gw_cls:
            return tr(f'未连接：{self._note_zh or "等待 gowj.exe"}',
                      f'Not connected: {self._note_en or "waiting for gowj.exe"}')
        own = self._owner_text()
        return tr(f'GObjects {self.info.get("objects", 0):,} 个对象，'
                  f'GearWeapon 类 0x{self.gw_cls:X}｜{self._note_zh}｜{own[0]}',
                  f'GObjects {self.info.get("objects", 0):,} objects · '
                  f'GearWeapon class 0x{self.gw_cls:X} | {self._note_en} | {own[1]}')


class PlaceholderBackend(BaseBackend):
    def __init__(self, exe, need):
        super().__init__()
        self.exe = exe
        self._need = need

    def _after_connect(self):
        return True

    def hint(self):
        return '已连接进程，但尚未实现：' + self._need


GAMES = [
    dict(key='gow2', title='战争机器 2', title_en='Gears of War 2', sub='Gears of War 2',
         factory=Gow2Backend),
    dict(key='gow3', title='战争机器 3', title_en='Gears of War 3', sub='Gears of War 3',
         factory=Gow3Backend),
    dict(key='gowj', title='战争机器：审判', title_en='Gears of War: Judgment',
         sub='Gears of War: Judgment', factory=GowjBackend),
]


# --------------------------------------------------------------------------- #
#  工作线程
# --------------------------------------------------------------------------- #
class Worker(QThread):
    rowsReady = pyqtSignal(list)
    stateChanged = pyqtSignal(bool, int)
    logLine = pyqtSignal(str)
    lostGame = pyqtSignal()

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._lock = threading.Lock()
        self._cmds = deque()
        self._stop = False
        self.refill = False         # 唯一的作弊开关：无限子弹（补满）
        self.god = False            # 无敌：只钉玩家自己的血量
        self.native_on = False
        self.visible = True
        self.last_reason = ''       # 断开/失败的原因，给界面决定提示文案

    def set_visible(self, on):
        self.visible = bool(on)

    def do_connect(self):
        self._push('connect')

    def do_disconnect(self):
        self._push('disconnect')

    def do_cancel(self):
        # 直接置标志，不走命令队列：连接/扫描正在这个线程里跑，队列要等它结束才读
        self.backend.cancel = True

    def do_native(self, on):
        self._push('native', on)

    def set_modes(self, refill, god):
        """两个作弊开关的状态由界面推过来（无限子弹 / 无敌）。"""
        with self._lock:
            before = self.refill
            self.refill = bool(refill)
            self.god = bool(god)
        if before and not refill:
            # 关掉无限子弹：把为「计时式过热」抬高过的阈值写回原值（在 worker 线程里做，
            # 避免和后台每拍写入抢同一个句柄）。断开时 _handle 里还会再兜一次。
            self._push('heat_restore')

    def stop(self):
        self._stop = True
        self.backend.cancel = True

    def _push(self, kind, value=None):
        with self._lock:
            self._cmds.append((kind, value))

    def _take(self):
        with self._lock:
            return self._cmds.popleft() if self._cmds else None

    def run(self):
        last_alive = 0.0
        last_rows = 0.0
        while not self._stop:
            cmd = self._take()
            while cmd is not None:
                try:
                    self._handle(cmd)
                except Exception as exc:
                    self.logLine.emit(tr(f'操作异常：{exc}', f'Operation error: {exc}'))
                cmd = self._take()

            b = self.backend
            active = self.refill or self.god
            if b.proc:
                now = time.time()
                if now - last_alive > 1.0:
                    last_alive = now
                    if not b.alive():
                        b.disconnect()
                        self.last_reason = 'lost'
                        log_event('game lost (process gone)')
                        self.stateChanged.emit(False, 0)
                        self.lostGame.emit()
                        # 这里绝对不能用 break：break 会让 Worker 线程直接退出，
                        # 之后再点「连接游戏」只是往队列里塞命令、却再也没有线程消费，
                        # 界面就会永远卡在「连接中…」。线程必须常驻，等下一次 do_connect。
                        continue
                try:
                    if b.implemented:
                        # 开了无限子弹才做增量补扫（捡到新枪要能被发现），平时完全不扫
                        b.cheat_active = bool(self.refill)
                        if self.refill:
                            b.refill()
                        if self.god:
                            b.god_apply()
                        # 表格只在对着这个游戏面板、或开关生效时才刷新；
                        # 但面板不在前台（最小化/切到游戏）也要低频读一次，让换关卡的失效能在后台被发现
                        if active or now - last_rows > (1.0 if self.visible else 2.0):
                            last_rows = now
                            rs = b.rows()
                            if self.visible or active:
                                self.rowsReady.emit(rs)
                            if getattr(b, '_auto_rescan', False):
                                b._auto_rescan = False
                                n = len(b._instances(force=True) or [])
                                self.logLine.emit(tr(
                                    f'武器对象失效（估计换关卡了），已自动重扫到 {n} 个',
                                    f'Weapon objects went stale (level change?) — '
                                    f'rescanned, {n} found'))
                except Exception as exc:
                    self.logLine.emit(tr(f'读取异常：{exc}', f'Read error: {exc}'))
            self.msleep(150 if active else 320)

    def _handle(self, cmd):
        kind, value = cmd
        b = self.backend
        if kind == 'connect':
            self.refill = False
            self.god = False
            self.native_on = False       # 新连接一律从“无作弊”状态开始
            ok = b.connect()
            if not ok:
                self.last_reason = 'fail'
                self.stateChanged.emit(False, 0)
                self.rowsReady.emit([])
                self.logLine.emit(tr('连接失败：没找到游戏进程（或已取消）',
                                     'Connect failed: game process not found (or cancelled)'))
                return
            self.logLine.emit(tr(f'正在扫描武器对象…（PID {b.proc.pid}）',
                                 f'Scanning weapon objects… (PID {b.proc.pid})'))
            rs = b.rows()            # 首次扫描约 5 秒，期间可以点按钮取消
            if b.cancel:
                b.cancel = False
                b.disconnect()
                self.last_reason = 'cancel'
                self.stateChanged.emit(False, 0)
                self.rowsReady.emit([])
                self.logLine.emit(tr('已取消连接', 'Connection cancelled'))
                return
            self.stateChanged.emit(True, b.proc.pid)
            log_event(f'connected {b.exe} pid={b.proc.pid}')
            self.logLine.emit(tr(f'已连接 PID {b.proc.pid}｜{b.hint()}',
                                 f'Connected — PID {b.proc.pid} | {b.hint()}'))
            self.rowsReady.emit(rs)
        elif kind == 'cancel':
            b.cancel = True
            self.logLine.emit(tr('正在取消连接…', 'Cancelling…'))
        elif kind == 'disconnect':
            if self.native_on and b.proc and b.implemented:
                b.set_native_flag(False)
                self.native_on = False
            if b.proc and b.implemented:
                try:
                    b.restore_heat()     # 阈值还原，别把抬高后的值留在游戏里
                except Exception:
                    pass
            b.disconnect()
            self.refill = False
            self.god = False
            self.last_reason = 'disconnect'
            log_event('disconnected')
            self.stateChanged.emit(False, 0)
            self.rowsReady.emit([])
            self.logLine.emit(tr('已断开', 'Disconnected'))
        elif kind == 'native' and b.proc:
            n = b.set_native_flag(bool(value))
            self.native_on = bool(value)
            self.logLine.emit(tr(f'原生无限备弹标志 {"置位" if value else "清除"}，改动 {n} 处',
                                 f'Native infinite reserve flag {"set" if value else "cleared"} '
                                 f'— {n} locations'))
        elif kind == 'heat_restore' and b.proc:
            try:
                n = b.restore_heat()
            except Exception:
                n = 0
            if n:
                self.logLine.emit(tr(f'过热阈值已还原（{n} 处）',
                                     f'Overheat threshold restored ({n} place(s))'))


# --------------------------------------------------------------------------- #
#  面板
# --------------------------------------------------------------------------- #
TOGGLE_ON = ('background:#1b7f3f; border:1px solid #35d06a; color:#eafff0;'
             'border-radius:8px; padding:9px 16px; font-size:14px; font-weight:600;')
TOGGLE_OFF = ('background:#7d2323; border:1px solid #e05a5a; color:#ffecec;'
              'border-radius:8px; padding:9px 16px; font-size:14px; font-weight:600;')


class ToggleButton(QPushButton):
    """一眼能看出开/关的大按钮：开=绿，关=红。"""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(44)
        self.toggled.connect(self._restyle)
        self._restyle(self.isChecked())

    def _restyle(self, on):
        self.setStyleSheet(TOGGLE_ON if on else TOGGLE_OFF)


class GamePanel(QWidget):
    lockChanged = pyqtSignal()      # 连接状态变了：让主窗口重算左侧列表能不能点

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.connected = False
        self.pid = 0
        self.phase = 'idle'        # idle / connecting / cancelling / connected / disconnecting
        self._last_rows = []
        self._build()
        self.worker = Worker(backend, self)
        self.worker.rowsReady.connect(self.on_rows)
        self.worker.stateChanged.connect(self.on_state)
        self.worker.logLine.connect(self.say)
        self.worker.lostGame.connect(self.on_lost)
        self.worker.start()
        self.apply_lang()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        head = QHBoxLayout()
        self.lbl_state = QLabel()
        self.lbl_state.setObjectName('dot')
        self.lbl_state.setStyleSheet('color:#e05555;')
        self.btn_connect = QPushButton()
        self.btn_connect.clicked.connect(self.toggle_connect)
        head.addWidget(self.lbl_state)
        head.addStretch(1)
        head.addWidget(self.btn_connect)
        lay.addLayout(head)

        self._box = QGroupBox()
        g = QGridLayout(self._box)
        g.setContentsMargins(14, 18, 14, 14)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)

        self.chk_refill = ToggleButton('')
        self.chk_refill.toggled.connect(self.on_refill)
        g.addWidget(self.chk_refill, 0, 0, 1, 3)

        # 无敌：血量字段是连上游戏后在属性表里解析出来的，没解析到就不给点
        self.chk_god = ToggleButton('')
        self.chk_god.toggled.connect(self.on_god)
        g.addWidget(self.chk_god, 1, 0, 1, 3)

        # 只有真正有可用原生位的作品才建这个按钮；没有就完全不建
        self._grid = g
        self.chk_native = None
        self._sync_native_button()

        g.setColumnStretch(2, 1)
        lay.addWidget(self._box)

        self.lbl_weapons = QLabel()
        self.lbl_weapons.setObjectName('weapons')
        self.lbl_weapons.setWordWrap(True)
        lay.addWidget(self.lbl_weapons)

        self.lbl_hint = QLabel()
        self.lbl_hint.setObjectName('sub')
        self.lbl_hint.setWordWrap(True)
        lay.addWidget(self.lbl_hint)
        lay.addStretch(1)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(200)
        self.log.setFixedHeight(96)
        lay.addWidget(self.log)

        self.set_controls_enabled(False)

    # ---------------- 语言 ----------------
    def apply_lang(self):
        self._box.setTitle(tr('弹药（点一下切换，绿=开 红=关）',
                              'Ammo (click to toggle — green = on, red = off)'))
        self.chk_refill.setText(tr(self.backend.refill_label, self.backend.refill_label_en))
        self.chk_god.setText(tr(self.backend.god_label, self.backend.god_label_en))
        if self.chk_native is not None:
            self.chk_native.setText(self.backend.native_text())
        self._refresh_connect()
        self._refresh_state()
        self._refresh_hint()
        if self._last_rows:
            self.on_rows(self._last_rows)
        else:
            self.lbl_weapons.setText(tr('未连接', 'Not connected'))

    def _refresh_connect(self):
        if self.phase == 'connecting':
            text = tr('连接中…（点一下取消）', 'Connecting… (click to cancel)')
        elif self.phase == 'cancelling':
            text = tr('正在取消…', 'Cancelling…')
        elif self.phase == 'disconnecting':
            text = tr('断开中…', 'Disconnecting…')
        elif self.connected:
            text = tr('断开', 'Disconnect')
        else:
            text = tr('连接游戏', 'Connect')
        self.btn_connect.setText(text)
        self.btn_connect.setEnabled(self.phase not in ('cancelling', 'disconnecting'))

    def _refresh_state(self):
        if self.connected:
            self.lbl_state.setText(tr(f'●  已连接 PID {self.pid}', f'●  Connected — PID {self.pid}'))
            self.lbl_state.setStyleSheet('color:#43c463;')
        else:
            self.lbl_state.setText(tr('●  未连接', '●  Not connected'))
            self.lbl_state.setStyleSheet('color:#e05555;')

    def _refresh_hint(self):
        exe = self.backend.exe
        reason = getattr(self.worker, 'last_reason', '') if hasattr(self, 'worker') else ''
        if self.connected:
            self.lbl_hint.setText(self.backend.hint())
            self.lbl_hint.setStyleSheet('')
        elif reason == 'fail':
            self.lbl_hint.setText(tr('连接失败：', 'Connection failed: ') + self.backend.fail_text())
            self.lbl_hint.setStyleSheet('color:#e08585;')
        elif reason == 'cancel':
            self.lbl_hint.setText(tr('已取消连接', 'Connection cancelled'))
            self.lbl_hint.setStyleSheet('color:#bbb;')
        elif reason == 'lost':
            self.lbl_hint.setText(tr(f'游戏进程已退出，重新启动 {exe} 后再点连接',
                                     f'The game exited — restart {exe}, then connect again'))
            self.lbl_hint.setStyleSheet('color:#e0a050;')
        else:
            self.lbl_hint.setText(tr(f'等待 {exe} 启动', f'Waiting for {exe}'))
            self.lbl_hint.setStyleSheet('')

    # ---------------- 原生标志按钮 ----------------
    def _sync_native_button(self):
        """按后端当前状态建 / 拆“原生标志”按钮。

        3 代是构造时就有的；审判要连上游戏、读到属性表之后才知道有没有这个位，
        所以连接成功后还要再同步一次。
        """
        want = bool(getattr(self.backend, 'has_native', False))
        if want and self.chk_native is None:
            self.chk_native = ToggleButton(self.backend.native_text())
            self.chk_native.toggled.connect(self.on_native)
            self._grid.addWidget(self.chk_native, 2, 0, 1, 3)
            self.chk_native._restyle(False)
            self.chk_native.setEnabled(self.connected and self.backend.implemented)
        elif not want and self.chk_native is not None:
            self.chk_native.blockSignals(True)
            self.chk_native.setParent(None)
            self.chk_native.deleteLater()
            self.chk_native = None

    def set_controls_enabled(self, on):
        self.chk_refill.setEnabled(on and self.backend.implemented)
        self.chk_god.setEnabled(on and self.backend.implemented and self.backend.has_god)
        if self.chk_native is not None:
            self.chk_native.setEnabled(on and self.backend.implemented)
        self.btn_connect.setEnabled(True)

    def say(self, text):
        self.log.appendPlainText(f'{time.strftime("%H:%M:%S")}  {text}')

    def toggle_connect(self):
        if self.phase == 'connecting':
            self.worker.do_cancel()
            self.phase = 'cancelling'
            self._refresh_connect()
            return
        if self.connected:
            self.worker.do_disconnect()
            self.reset_toggles()
            self.phase = 'disconnecting'
            self._refresh_connect()
            return
        self.phase = 'connecting'
        self._refresh_connect()
        self.say(tr('正在连接…', 'Connecting…'))
        self.worker.do_connect()

    def on_state(self, ok, pid):
        self.connected = ok
        self.pid = pid or 0
        self.phase = 'connected' if ok else 'idle'
        self._sync_native_button()          # 审判这类“连上才知道有没有原生位”的，在这里长按钮
        self._refresh_connect()
        self._refresh_state()
        if not ok:
            self.lbl_weapons.setText(tr('未连接', 'Not connected'))
            self._last_rows = []
            self.reset_toggles()
        self._refresh_hint()
        self.set_controls_enabled(ok)
        self.lockChanged.emit()

    def reset_toggles(self):
        """断开/游戏退出/连接失败时，把所有作弊开关复位成红色。"""
        for w in (self.chk_refill, self.chk_god, self.chk_native):
            if w is None:
                continue
            # 屏蔽 toggled 是为了不触发“写内存”的槽函数，但颜色是靠 toggled 驱动的，
            # 所以复位后要手动刷一次样式，否则按钮会一直是绿的
            w.blockSignals(True)
            w.setChecked(False)
            w.blockSignals(False)
            w._restyle(False)
        self.worker.set_modes(False, False)
        self.worker.native_on = False

    def on_lost(self):
        self.phase = 'idle'
        self.connected = False
        self.lockChanged.emit()
        self._refresh_connect()
        self._refresh_hint()
        self.reset_toggles()
        self.say(tr('游戏进程已退出，作弊开关已全部关闭',
                    'The game exited — all cheats were switched off'))

    def on_rows(self, rows):
        if not self.connected:
            return
        self._last_rows = rows
        if not rows:
            self.lbl_weapons.setText(tr('没找到玩家手上的武器（先进关卡、手上拿把枪）',
                                        'No player-held weapon yet — get in-game and hold a gun'))
            return
        held = rows[0]                      # 已按「已用发数」降序，第一行就是手上那把
        _addr, name, used, mag, left, spare, native = held
        if LANG == 'zh':
            text = (f'只管玩家手上 <b>{len(rows)}</b> 把　｜　手持 <b>{name}</b>：'
                    f'弹匣 <b>{left}/{mag}</b>　备弹 <b>{spare}</b>　合计 <b>{left + spare}</b>')
            if self.chk_native is not None:
                text += f'　原生标志 {"开" if native else "关"}'
        else:
            text = (f'<b>{len(rows)}</b> player weapon(s) tracked　|　holding <b>{name}</b>: '
                    f'mag <b>{left}/{mag}</b>　reserve <b>{spare}</b>　total <b>{left + spare}</b>')
            if self.chk_native is not None:
                text += f'　native flag {"on" if native else "off"}'
        self.lbl_weapons.setText(text)

    def on_refill(self, state):
        on = bool(state) and self.connected
        self.worker.set_modes(on, self.chk_god.isChecked() and self.connected)
        self.say(tr('无限子弹已开启', 'Infinite ammo on') if on
                 else tr('无限子弹已关闭', 'Infinite ammo off'))

    def on_god(self, state):
        on = bool(state) and self.connected
        self.worker.set_modes(self.chk_refill.isChecked() and self.connected, on)
        self.say(tr('无敌已开启（只保护玩家自己）', 'God mode on (player pawns only)') if on
                 else tr('无敌已关闭', 'God mode off'))

    def on_native(self, state):
        if self.connected:
            self.worker.do_native(bool(state))

    def is_locked(self):
        # 连上游戏就锁住切换，不用等作弊开关
        return bool(self.connected)

    def shutdown(self):
        self.worker.stop()
        self.worker.wait(4000)
        self.backend.disconnect()

    def showEvent(self, event):
        super().showEvent(event)
        self.worker.set_visible(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.worker.set_visible(False)


# --------------------------------------------------------------------------- #
#  主窗口
# --------------------------------------------------------------------------- #
STYLE = """
QMainWindow, QWidget { background: #1b1d21; color: #e6e6e6; font-size: 13px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif; }
QListWidget { background: #22252b; border: 1px solid #33373f; border-radius: 8px; outline: none; }
QListWidget::item { padding: 12px 10px; border-radius: 6px; }
QListWidget::item:selected { background: #2f6fd0; color: white; }
QGroupBox { border: 1px solid #33373f; border-radius: 8px; margin-top: 14px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: #9fb6d6; }
QPushButton { background: #2f6fd0; border: none; border-radius: 6px; padding: 7px 14px; color: white; }
QPushButton:hover { background: #3c80e6; }
QPushButton:disabled { background: #3a3f47; color: #7d838d; }
QPushButton#ghost { background: #2a2e35; }
QPushButton#ghost:hover { background: #343941; }
QTableWidget { background: #22252b; border: 1px solid #33373f; border-radius: 8px;
    gridline-color: #2c3037; alternate-background-color: #262a31; }
QTableWidget::item { padding: 3px 8px; }
QHeaderView::section { background: #2a2e35; border: none; padding: 6px; color: #9fb6d6; }
QPlainTextEdit { background: #15171a; border: 1px solid #33373f; border-radius: 8px; color: #9aa3ad; }
QLabel#title { font-size: 20px; font-weight: 600; }
QLabel#sub { color: #8b93a1; }
QLabel#dot { font-size: 15px; }
QLabel#weapons { background:#22252b; border:1px solid #33373f; border-radius:8px;
    padding:12px 14px; font-size:14px; line-height:150%; }
"""


CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'GearsTrainer.json')
CFG_OLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), '战争机器修改器.配置.json')


def _cfg_read():
    for path in (CFG_PATH, CFG_OLD):        # 老文件里的设置接着用
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def _cfg_write():
    try:
        with open(CFG_PATH, 'w', encoding='utf-8') as f:
            json.dump({'game': LAST_GAME, 'lang': LANG}, f, ensure_ascii=False)
    except Exception:
        pass


LAST_GAME = ''


def bootstrap_config():
    global LANG, LAST_GAME
    data = _cfg_read()
    if data.get('lang') in ('zh', 'en'):
        LANG = data['lang']
    LAST_GAME = str(data.get('game') or '')


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._tr = []                       # [(widget, 中文, English)]
        self.setWindowTitle(tr('战争机器 修改器', 'Gears of War Trainer'))
        self.resize(940, 660)
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel(tr('战争机器 修改器', 'Gears of War Trainer'))
        title.setObjectName('title')
        head.addWidget(title)
        self._reg(title, '战争机器 修改器', 'Gears of War Trainer')
        head.addStretch(1)
        self.btn_lang = QPushButton(tr('English', '中文'))
        self.btn_lang.setObjectName('ghost')
        self.btn_lang.setFixedWidth(88)
        self.btn_lang.clicked.connect(self.toggle_lang)
        head.addWidget(self.btn_lang)
        self.btn_about = QPushButton(tr('关于', 'About'))
        self.btn_about.setObjectName('ghost')
        self.btn_about.setFixedWidth(88)
        self.btn_about.clicked.connect(self.show_about)
        head.addWidget(self.btn_about)
        outer.addLayout(head)

        sub = QLabel(tr('只改弹药和玩家自己的血量，不碰位置／伤害／代码段；内存操作跑在后台线程，界面不卡',
                        'Ammo and the player\'s own health only — no position, damage or code patching. '
                        'Memory work runs on a background thread, so the UI stays smooth.'))
        sub.setObjectName('sub')
        sub.setWordWrap(True)
        outer.addWidget(sub)
        self._reg(sub, '只改弹药和玩家自己的血量，不碰位置／伤害／代码段；内存操作跑在后台线程，界面不卡',
                 'Ammo and the player\'s own health only — no position, damage or code patching. '
                 'Memory work runs on a background thread, so the UI stays smooth.')

        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.list = QListWidget()
        self.list.setFixedWidth(230)
        self.panels = {}
        self._guard = False
        self._blocking = False      # 「先断开连接」提示框开着时为 True，防嵌套重入
        self.stack = QStackedWidget()

        for g in GAMES:
            backend = g['factory']()
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, g['key'])
            self.list.addItem(item)
            panel = GamePanel(backend)
            panel.lockChanged.connect(self._apply_row_lock)
            self.stack.addWidget(panel)
            self.panels[g['key']] = panel
        self._fill_game_list()

        self.list.currentRowChanged.connect(self.on_row_changed)
        self.list.viewport().installEventFilter(self)
        keys = [g['key'] for g in GAMES]
        self.list.setCurrentRow(keys.index(LAST_GAME) if LAST_GAME in keys else 1)
        split.addWidget(self.list)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        outer.addWidget(split, 1)

        tip = QLabel()
        tip.setObjectName('sub')
        tip.setWordWrap(True)
        outer.addWidget(tip)
        self._tip = tip
        self._set_tip()
        self._apply_row_lock()

    # ---------------- 语言 ----------------
    def _reg(self, widget, zh, en):
        self._tr.append((widget, zh, en))

    def _set_tip(self):
        self._tip.setText(tr(
            '只改弹药和玩家自己的血量。2 代 / 审判的字段在连接时按各自的对象属性表识别，'
            '识别不到就直接报错、不会往猜出来的地址写；关闭窗口不影响已置上的标志位。',
            'Ammo and the player\'s own health only. For Gears 2 / Judgment the field offsets '
            "are resolved from each game's own property table on connect; if they can't be found "
            'the app refuses instead of writing to a guessed address. Closing the window keeps flags set.'))

    def _fill_game_list(self):
        for i, g in enumerate(GAMES):
            item = self.list.item(i)
            if item is not None:
                item.setText(f"{tr(g['title'], g['title_en'])}\n{g['sub']}")

    def toggle_lang(self):
        global LANG
        LANG = 'en' if LANG == 'zh' else 'zh'
        _cfg_write()
        self.apply_lang()

    def apply_lang(self):
        self.setWindowTitle(tr('战争机器 修改器', 'Gears of War Trainer'))
        self.btn_lang.setText(tr('English', '中文'))
        self.btn_about.setText(tr('关于', 'About'))
        for widget, zh, en in self._tr:
            widget.setText(tr(zh, en))
        self._fill_game_list()
        self._set_tip()
        for panel in self.panels.values():
            panel.apply_lang()
        self._apply_row_lock()      # 切语言会重置提示文字，锁定的置灰/提示要再刷一次

    # ---------------- 关于 ----------------
    def show_about(self):
        QMessageBox.about(
            self, tr('关于', 'About'),
            f"<b>{tr('战争机器 修改器', 'Gears of War Trainer')}</b> "
            f"v{APP_VERSION}<br><br>"
            f"{tr('开发者', 'Developer')}: <b>{AUTHOR}</b><br>"
            f"GitHub: <a href='{REPO_URL}'>{REPO_URL}</a><br><br>"
            f"{tr('只改弹药数值和玩家自己的血量，不动代码段。', 'Changes ammo and the player\'s own health — never patches code.')}<br>"
            f"{tr('仅支持单机，不支持合作模式。', 'Single-player only — co-op is not supported.')}")

    def _list_locked(self):
        cur = self.stack.currentIndex()
        panel = self.stack.widget(cur) if cur >= 0 else None
        return bool(panel is not None and panel.is_locked())

    def _apply_row_lock(self):
        """连着游戏时，让左侧其它作品「点不动」，但不许动选中态。

        走过的两条弯路：
        1) 只在 currentRowChanged 里把选中行钉回去 —— QListWidget 是先发信号、后提交
           自己的选中状态，提交那一下不会再发信号，于是页面没换、高亮却跑了。
        2) 把其它条目 setFlags(禁用) —— 点击确实被挡住了，但点一个禁用条目会让列表
           的选中/高亮被重画掉，当前作品反而看不出来在哪一页。
        现在的做法：条目照常可用，只把非当前条目的文字调暗做提示；真正拦点击靠
        viewport 上的事件过滤器（eventFilter），鼠标事件压根不送到列表，选中态原封不动。
        """
        cur = self.stack.currentIndex()
        locked = self._list_locked()
        grey = QBrush(QColor('#6b7280'))
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item is None:
                continue
            flags = item.flags()
            item.setFlags(flags | Qt.ItemFlag.ItemIsEnabled)
            if locked and i != cur:
                item.setForeground(grey)
                item.setToolTip(tr('已连接游戏：先点「断开」才能切换作品。',
                                   'Connected: click "Disconnect" before switching games.'))
            else:
                item.setForeground(QBrush())
                item.setToolTip('')
        if not hasattr(self, '_tip'):
            return
        if locked:
            self._tip.setText(tr(
                '已连接：左侧其它作品暂时点不动，先点「断开」再切换。',
                'Connected — the other games in the list are locked. Click "Disconnect" first.'))
        else:
            self._set_tip()

    def eventFilter(self, obj, ev):
        """锁定时把「点向其它作品」的鼠标事件直接吃掉，选中高亮一点都不会变。"""
        try:
            if obj is self.list.viewport() and self._list_locked():
                t = ev.type()
                if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                         QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove):
                    if t == QEvent.Type.MouseMove and ev.buttons() == Qt.MouseButton.NoButton:
                        return super().eventFilter(obj, ev)
                    idx = self.list.indexAt(ev.position().toPoint())
                    if (not idx.isValid()) or idx.row() != self.list.currentRow():
                        return True      # 吞掉：这一下既不改选中，也不改页面
        except Exception:
            pass
        return super().eventFilter(obj, ev)

    def _select_row(self, row):
        """把左侧列表的选中行钉回 row，且绝不触发 on_row_changed。"""
        if row < 0 or self.list.count() <= row:
            return
        self._guard = True
        self.list.blockSignals(True)
        try:
            self.list.setCurrentRow(row)
        finally:
            self.list.blockSignals(False)
            self._guard = False

    def on_row_changed(self, row):
        """有作弊开关开着时，禁止切到别的游戏，避免两套写回互相冲突。"""
        global LAST_GAME
        if row < 0 or self._guard:
            return
        cur = self.stack.currentIndex()
        if cur >= 0 and cur != row:
            panel = self.stack.widget(cur)
            if panel is not None and panel.is_locked():
                # QListWidget 是「先发 currentRowChanged、后提交自己的选中状态」的：
                # 在信号里 setCurrentRow(cur)，随后它把自己那个待提交的 row 落下来，
                # 结果就是提示弹了、右边页面没换，但左边高亮跑到了另一个作品。
                # 所以钉三次：立刻一次、进事件循环一次（0ms）、对话框关掉后一次。
                if self._blocking:      # 对话框还开着（嵌套循环里又被改了一次）：只钉不弹
                    self._select_row(cur)
                    return
                self._blocking = True
                try:
                    self._select_row(cur)
                    QTimer.singleShot(0, lambda r=cur: self._select_row(r))
                    panel.say(tr('还没断开连接，已阻止切换游戏',
                                 'Still connected — switching games is blocked'))
                    QMessageBox.information(
                        self, tr('先断开连接', 'Disconnect first'),
                        tr('当前游戏还连着（改内存的线程在跑）。\n'
                           '为避免两个面板同时操作游戏，请先点「断开」再切换游戏。',
                           'The current game is still connected (a worker thread is writing).\n'
                           'Click "Disconnect" before switching to another game.'))
                finally:
                    self._blocking = False
                self._select_row(cur)
                self.stack.setCurrentIndex(cur)
                return
        self.stack.setCurrentIndex(row)
        item = self.list.item(row)
        if item is not None:
            LAST_GAME = item.data(Qt.ItemDataRole.UserRole)
            _cfg_write()

    def closeEvent(self, event):
        log_event('window closed by user')
        for p in self.panels.values():
            p.shutdown()
        super().closeEvent(event)


ICON_FILES = ('GearsTrainer.ico', 'icon.png')      # 和脚本放一起，找不到就用系统默认


def app_icon():
    """窗口/任务栏图标：优先 .ico（多尺寸），退回 png。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ICON_FILES:
        p = os.path.join(here, name)
        if os.path.exists(p):
            ic = QIcon(p)
            if not ic.isNull():
                return ic
    return QIcon()


def _install_crash_log():
    """给「进程莫名其妙没了」留证据。

    pythonw 没有控制台，未捕获异常默认只往 stderr 丢（等于丢进虚空），
    PyQt6 里槽函数抛异常还会直接 abort 进程。三件事都接上：
      ① faulthandler：段错误 / 访问冲突这类硬崩，立刻把 Python 栈写进文件；
      ② sys.excepthook + threading.excepthook：Python 层没接住的异常；
      ③ atexit：正常退出也留一行，方便区分「被关掉」和「崩掉」。
    """
    import atexit
    import faulthandler
    import threading
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'GearsTrainer-crash.log')
    try:
        _fh = open(path, 'a', encoding='utf-8', buffering=1)
        faulthandler.enable(file=_fh, all_threads=True)
    except Exception:
        pass

    def hook(exc_type, exc, tb):
        import traceback
        text = ''.join(traceback.format_exception(exc_type, exc, tb))
        log_event('UNCAUGHT ' + text.replace('\n', ' | ')[:1800])
        try:
            with open(path, 'a', encoding='utf-8') as f:
                f.write(f'--- {time.strftime("%Y-%m-%d %H:%M:%S")} uncaught ---\n{text}\n')
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook

    def thook(args):
        hook(args.exc_type, args.exc_value, args.exc_traceback)

    threading.excepthook = thook
    atexit.register(lambda: log_event('program exit (normal)'))


def main():
    _install_crash_log()
    log_event('program started')       # 每次启动落一行，用来确认跑的是哪一版、什么时候启动的
    bootstrap_config()                 # 语言 / 上次选的作品
    try:
        # 让任务栏把这个进程当成独立程序，否则会显示 pythonw 的图标
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('yan1990y.GearsTrainer')
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    for fam in ('Microsoft YaHei UI', 'Microsoft YaHei', 'SimHei'):
        if fam in QFontDatabase.families():
            app.setFont(QFont(fam, 10))
            break
    app.setStyleSheet(STYLE)
    ic = app_icon()
    if not ic.isNull():
        app.setWindowIcon(ic)
    win = MainWindow()
    if not ic.isNull():
        win.setWindowIcon(ic)
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()











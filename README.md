# cogbox-gears-of-war-trainer

Unofficial memory trainer for COGBox. Currently supports **Gears of War 2**,
**Gears of War 3** and **Gears of War: Judgment**, for single-player testing only.
Not affiliated with COGBox or Xbox Game Studios.

A small, ammo-only trainer for the **COGBox / rexglue** PC builds. PyQt6
single-file GUI, runs on Windows, reads the Xbox 360 guest memory the emulator
maps into the game process.

> Single-player / co-op use on your own saves only. Do not use it online.

## Features

| Feature | GOW2 | GOW3 | GOWJ |
| --- | --- | --- | --- |
| Infinite ammo (freeze the count) | ✅ | ✅ | ✅ |
| Auto refill (zero rounds used, top up reserve) | ✅ | ✅ | ✅ |
| Native "infinite spare ammo" flag | — (does not exist) | ✅ `+0x2C4 bit23` | ✅ `+0x2C8 bit21` |

- Ammo only — never touches health, position, damage, or the code section.
- All memory work runs on a worker thread, so the window never freezes.
- Weapon instances are scanned once on connect, then cached; if the game
  rebuilds them (level change / reload) the trainer notices and rescans.
- Connecting locks the game selector so two panels can never write at once.
- Disconnect / game exit / failed connect resets every cheat switch.
- Remembers the last game and the UI language (`zh` / `en`) in `GearsTrainer.json`
  next to the script.

## How it works

No Cheat Engine-style value scanning, and no code patching. The emulator maps the
guest's `GNames` / `GObjects` tables into the host process, so the trainer:

1. Finds `gow2.exe` / `gow3.exe` / `gowj.exe` and opens it (needs the same
   privilege level as the game — usually administrator).
2. Walks the `UObject` table and follows `UProperty` metadata
   (`+84` offset, `+104` bool mask) to resolve the ammo fields of the
   `GearWeapon` class hierarchy.
3. Reads / writes those fields directly.

Resolved layout (per build; the trainer re-resolves them at connect time):

| | GOW2 | GOW3 | GOWJ |
| --- | --- | --- | --- |
| GNames slot | `0x83158BC8` | `0x8344D918` | `0x8355A328` |
| GObjects slot | `0x83158BF4` | `0x8344D958` | `0x8355A368` |
| `AmmoUsedCount` | `+0x4A4` | `+0x454` | resolved (`+0x4BC`) |
| magazine size | `+0x4AC / +0x4B0` | `+0x458` | resolved (`+0x4C0`) |
| `SpareAmmoCount` | `+0x4AC` | `+0x45C` | resolved (`+0x4C4`) |
| native infinite flag | none | `+0x2C4` bit23 | `+0x2C8` bit21 |

GOW2 and GOWJ do not hardcode the ammo offsets: they are read from each game's
own property table on connect. If the fields cannot be resolved the trainer
refuses to connect instead of writing to a guessed address.

The HUD number is not stored anywhere — it is `(magazine − used) + reserve`,
which is why value-scanning for it never works.

## Requirements

- Windows 10 / 11
- Python 3.10+ (tested with 3.12)
- `PyQt6`
- The game running in the background, and the trainer started with equal or
  higher privileges (administrator) so `OpenProcess` succeeds

```
pip install PyQt6
```

## Run

```
pythonw GearsTrainer.pyw
```

or make a shortcut with `pythonw.exe` as the target and the `.pyw` path as the
argument, working directory set to the folder that holds the script.

1. Start the game, get into a level.
2. Open the trainer, pick the game on the left, click **Connect**.
3. Flip **Infinite ammo** / **Auto refill** (green = on, red = off).

## Notes and limits

- The listed slot addresses are build-specific (they come from the rexglue
  symbol maps of the COGBox releases). A different TU / build needs new slots.
- GOW2 has no usable native infinite-ammo bit; only the two external switches.
- GOW3 and GOWJ offsets are verified against the retail campaign builds.
- Closing the trainer does not undo a native flag you switched on.

## License

MIT — see `LICENSE`.

---

# 战争机器 修改器（GearsTrainer）

只改弹药的**单机**修改器，支持 **COGBox / rexglue** 移植版《战争机器 2》《战争机器 3》
《战争机器：审判》。PyQt6 单文件界面，Windows 下运行。

> 仅限单机 / 合作模式自用，不要在联机对局里使用。

## 功能

| 功能 | 战争机器 2 | 战争机器 3 | 审判 |
| --- | --- | --- | --- |
| 无限子弹（冻结当前数值） | ✅ | ✅ | ✅ |
| 自动补满（已用归零、备弹推满） | ✅ | ✅ | ✅ |
| 游戏原生「无限备弹」标志 | —（该作没有） | ✅ `+0x2C4 bit23` | ✅ `+0x2C8 bit21` |

- 只动弹药，绝不碰血量、坐标、伤害和代码段。
- 内存读写全在工作线程，界面不会卡。
- 连接时扫一次武器实例并缓存；换关卡导致对象重建会自动重扫。
- 连上游戏就锁住作品切换，避免两块面板同时写内存。
- 断开连接 / 游戏退出 / 连接失败，所有开关自动复位成关闭。
- 记住上次选的游戏和界面语言，存在脚本同目录的 `GearsTrainer.json`。

## 原理

不是数值扫描，也不打代码补丁。模拟器把 guest 的 `GNames` / `GObjects`
表映射进游戏进程，所以修改器：

1. 找到 `gow2.exe` / `gow3.exe` / `gowj.exe` 并打开进程（需要和游戏同级权限，通常是管理员）。
2. 遍历 `UObject` 表，顺着 `UProperty` 元数据（`+84` 偏移、`+104` bool 掩码）
   解析出 `GearWeapon` 类谱系的弹药字段。
3. 直接读写这些字段。

HUD 上那个数字在内存里并不存在，它是 `(弹匣容量 − 已用) + 备弹` 算出来的，
所以按数字去扫永远扫不到——这也是本项目不再走数值扫描的原因。

## 运行要求

- Windows 10 / 11
- Python 3.10+（实测 3.12）
- `PyQt6`
- 游戏已在运行，且修改器以同级或更高权限启动，否则 `OpenProcess` 会失败

## 使用

1. 先开游戏，进到关卡里。
2. 打开修改器，左侧选作品，点「连接游戏」。
3. 点「无限子弹」「自动补满」切换（绿=开，红=关）。

## 限制

- 槽位地址是特定 build 的（来自 COGBox 版本的 rexglue 符号表），换 TU / 换版本要重新找。
- 2 代没有可用的原生无限弹药位，只有两个外部开关。
- 审判和 2 代的弹药字段是连接时从各自属性表现场解析的，解析不到会直接报错，
  不会往猜出来的地址写。

## 许可

MIT，详见 `LICENSE`。

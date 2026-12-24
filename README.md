# cogbox-gears-of-war-trainer

非官方 COGBox 内存修改器，只改弹药：支持《战争机器 2》《战争机器 3》《战争机器：审判》，**仅支持单机，不支持合作模式**。
Unofficial memory trainer for COGBox — ammo only. Supports Gears of War 2, Gears of War 3 and Gears of War: Judgment. **Single-player only — co-op is not supported.**
Not affiliated with COGBox or Xbox Game Studios.

**[中文](#中文)** ｜ **[English](#english)**

---

## 中文

**目录：** [这是什么](#这是什么) ｜ [功能](#功能) ｜ [原理](#原理) ｜ [字段与槽位](#字段与槽位) ｜ [运行要求](#运行要求) ｜ [使用](#使用) ｜ [已知限制](#已知限制) ｜ [许可](#许可)

### 这是什么

给 **COGBox / rexglue** 移植版《战争机器》做的一个小工具，单文件 PyQt6 界面，在 Windows 上跑。
它只做一件事：**改弹药**——点开那个开关，玩家手上的枪就一直满着（已用发数每 150 ms 清零、
备弹推到这把枪自己的设计上限、手雷补到 4 颗）；游戏本身支持的作品还能顺手打开原生的“无限备弹”标志位。

不碰血量、坐标、伤害，也不打代码补丁；读的是模拟器映射进游戏进程的 Xbox 360 guest 内存。
所有内存读写都在后台线程里做，界面不会因为扫描二十万个对象而卡住。

> 仅支持单机模式，不支持合作模式，也不要在联机对局里使用。

![GearsTrainer 界面：左侧三作列表，中间是作弊开关（红=关，开时变绿）——上一个是无限子弹，游戏本身有原生位时下面多一个「原生无限备弹」；右上角连接按钮与实时的武器／弹匣／备弹摘要](docs/screenshot-zh.png)

### 功能

| 功能 | 战争机器 2 | 战争机器 3 | 审判 |
| --- | --- | --- | --- |
| 无限子弹：已用清零 + 备弹补到该枪上限（手雷补到 4 颗） | ✅ | ✅ | ✅ |
| 枪管过热清零（重机枪那类会过热停火的枪） | ✅ | ✅ | ✅ |
| 无敌：只把玩家自己的血量钉回上限（步行 / 骑载具都算） | ✅ | ✅ | ✅ |
| 游戏原生「无限备弹」标志 | —（该作没有这个位） | ✅ `+0x2C4 bit23` | ✅ `+0x2C8 bit21` |

> 以前的「数值冻结」按钮已经删掉：补满本身就在做同一件事而且更彻底（冻结只是把“已用”钉在
> 基准值，补满还会把备弹推到上限），留两个按钮只会让人以为要开两个。

「游戏原生「无限备弹」标志」是**可选**的第二条路，只 3 代和审判有（2 代没有这个属性）。
它和「无限子弹」互相独立：无限子弹每 150 ms 把数值补满，原生标志是置游戏自己的
`bInfiniteSpareAmmo` 位让游戏自己拦消耗。只开无限子弹就够了；想连游戏内部也认为“无限”时再叠上它。

「补满」不是补一个弹匣，而是补到**这把枪自己的设计上限**：直接读 `GearWeapon` 上的
`WeaponMaxSpareAmmo`（float）和 `WeaponMagSize`（float），每把枪都不一样。实测：

- 3 代：Lancer 360（每匣 60）、手枪 72（12）、霰弹 31（8）、狙击 23（1）、手雷 3
- 2 代：Lancer 500（50）、手枪 120（12）、霰弹 31（8）、狙击 23（1）、手雷 3（HUD 3+1=4 颗）
- 审判：Lancer 360（60）、手枪 72（12）、霰弹 31（8）、手雷 3；偏移不写死，连接时从属性表解析
  （实测 `+0x424` / `+0x420`）

**枪管过热**跟着「无限子弹」一起处理掉了（不再单独一个按钮）：

- 能过热的枪（重机枪、转管炮这类）在 `GearWeapon` 上有 `CurrentBarrelHeat`（float，2 代 `+0x8FC`）
  和 `GoalBarrelHeat`（`+0x904`），打到 `MaxBarrelHeat` 才会置 `bOverheated`、进惩罚冷却。
- **载具炮也算**：`GearVWeap_*`（骑 Reaver 时开的那个转管炮 / 炮）是单独的类，名字不是
  `GearWeap` 开头，一开始被实例扫描漏掉了。现在单独收一份名单，只清**玩家自己那台载具上**的炮
  （判据和无敌同一套：炮的 `Instigator` / `Owner` 落在玩家座位 Pawn、玩家本体、玩家载具里）。
  实测骑 Reaver 时：玩家座位 `GearWeaponPawn` 名下那把 `GearVWeap_ReaverMinigun`、
  玩家 `Vehicle_RideReaver` 名下那把 `GearVWeap_RideReaverCannon` 算玩家侧；
  敌人 Reaver 的炮归 AI 座位 Pawn，一个字节都不碰。
- 补满那一拍顺手把这两个**运行时值**清零，热量永远到不了上限，也就不会停火冷却。
- **还有第二种过热机制：计时式**。布鲁马克侧炮（`GearWeap_BrumakWeaponBase`）、特洛伊卡
  （`GearWeap_TroikaBase`）、转管炮（`GearWeap_HeavyMiniGunBase`）这类根本没有热量插值，
  而是「连射超过 `MaxFiringTimeBeforeOverheat` 秒（2 代布鲁马克侧炮是 6 秒）就置 `bOverheated`，
  然后冷却 `CooldownTime` 秒」。对这种枪清零 `CurrentBarrelHeat` 一点用都没有——
  2026-12-25 用户实测「骑布鲁马克时炮还是过热」就是这个原因（当时 `bOverheated` 位确实是置着的）。
  现在按**类族**解析这组字段（`bOverheated` 的偏移和掩码每个类都不一样：布鲁马克 `+0x924`
  mask `0x08000000`、特洛伊卡 `+0x930` mask `0x40000000`、Reaver 转管炮 `+0x97C` mask `0x40000000`、
  重机枪 `+0xA48` mask `0x40000000`），每拍清 `bOverheated` 位，并把
  `MaxFiringTimeBeforeOverheat` 临时抬到 3600 秒（等于永远打不到阈值）。
- 这个阈值是唯一被临时改动的设计值，**原值记录在案，关掉「无限子弹」或断开连接时立刻写回**。
  `CooldownTime` / `OverheatPenaltyTime` / `MaxBarrelHeat` 这些一个字节都不动。
- `BoolProperty` 的掩码字段位置各作不同（2 代 `+0x84`、审判 `+0x68`），现在是**自动探测**的：
  拿一批 bool 属性试候选偏移，取「单 bit 取值种类最多」的那一个（2 代探出来是 `+0x84`，31 种 bit），
  不再写死。
- 只清这两个当前值，`MaxBarrelHeat` / `BarrelHeatPerShot` / `BarrelHeatCooldownTime` 这些**设计值
  一个字节都不动**；本来就为 0（不能过热的枪）读一下发现是 0 就不写，等于零开销。

**无敌**是第二个开关，只保护玩家自己那一两个 Pawn：

- 每 150 ms 读一次血量，掉到上限以下就写回上限（只抬不降）；已经死了（血量 ≤ 0）一个字节都不写，
  交给游戏正常流程，不会出现“尸体站起来”。
- 为什么写回上限、而不是写个很大的数：血条、受击红屏、脚本判定全都是拿 `Health` / `HealthMax`
  算的，改上限会把 HUD 和剧情判断一起搞乱；每拍抬回上限等价于“这一下打空了”，肉眼就是血条不动。
- 为什么不用 `bCanBeDamaged = false`：那会把“必须受伤”的脚本段（处决、剧情杀）一并挡掉，容易卡关。
- 骑载具时玩家本体不挂在 `Controller.Pawn` 上（那里读出来是 0），所以目标是用两条链找的：
  ① `Pawn.Controller` 是玩家控制器的（骑 Reaver 时是那个座位 `GearWeaponPawn`）；
  ② 再沿 `Actor.Owner` / `Instigator` 补两圈（实测 `Marcus.Owner` = 玩家座位 Pawn，
  玩家骑的那台 `Vehicle_RideReaver` 的 `Instigator` = `Marcus`）。
- 队友（Dom 等，控制器是 AI）和敌人的 Pawn 不在名单里，一个字节都不碰。

除了那个作弊开关，界面本身还有这些行为：

- **只动玩家自己手上的武器**：先看 `PlayerController.Pawn.Weapon`（手上那把，最权威），
  其余随身武器用 `GearWeapon.Instigator → Pawn.Controller` 判归属，
  控制器是 `PlayerController` 才算玩家的；敌人的枪、队友（AI 队友）的枪、场景里的无主枪一个字节都不碰。
  这些偏移同样不写死，连接时从属性表里按名字解析；万一读出来不像个 `Pawn`，立刻放弃过滤、
  退回「按类名排除敌人」的老办法，绝不用错偏移去写。
- 连接时扫一次武器实例并缓存，平时每拍只读两个指针（`Controller.Pawn` → `Pawn.Weapon`）拿到手上那把。
- 每轮写前先验类指针（地址被别的对象复用了就跳过这一条），并在对象总数突变（换关卡／读档）时静默 2.5 秒不写。
- 换关卡导致对象重建时能自己发现，并自动重扫（日志会写一行）。
- 回主菜单再进关卡（整表换地址）：静默 2.5 秒后自动整表重扫，玩家 controller 失效也能自己重新认出来，
  几秒内恢复补弹，不用断开重连。
- **玩 DLC 章节 / 读档后对象数变化不足 2000 时**，那条「总数突变」的触发会哑掉（2026-12-25 玩 DLC
  就是这样失效的：日志里 `0 player weapon(s) of 2 tracked` 一直不重扫）。现在补了两条语义化触发：
  ① 玩家 controller 失效、从缓存的枪也反推不出玩家 → 立刻排整表重扫；
  ② 缓存里明明有一堆武器、却一把都不归玩家 → 同样排重扫。两条都限速 6 秒一次，不会反复扫。
- 连上游戏就锁住左侧作品切换（其它作品的条目直接置灰、点不动），避免两个面板同时往同一个进程写内存。
- 断开连接 / 游戏退出 / 连接失败，所有开关自动复位成红色关闭。
- 记住上次选的作品和界面语言，存在脚本同目录的 `GearsTrainer.json`。
- 右上角可一键切换中文 / English，About 里有版本与仓库地址。
- 旁边留一份 `GearsTrainer-writes.log` 写入留痕，只保留最近 5 分钟，崩溃时能和“上一秒写了什么”对齐。

### 原理

不是 Cheat Engine 那种数值扫描，也不改代码段。模拟器把 guest 的 `GNames` / `GObjects`
表映射进了游戏进程，所以工具可以像引擎自己一样去遍历对象表：

1. 找到 `gow2.exe` / `gow3.exe` / `gowj.exe` 并打开进程（和游戏同级权限即可，普通启动一般不拦）。
2. 遍历 `UObject` 表，顺着 `UProperty` 的属性元数据（`+84` 偏移、`+104` bool 掩码）
   解析出 `GearWeapon` 类谱系上的弹药字段。
3. 直接读写这些字段：把“已用发数”清零（一开枪就在 150 ms 内按回去），
   把备弹补到这把枪的 `WeaponMaxSpareAmmo` 设计值（每把枪不同）。

武器实例在连接时扫一次并缓存，之后**手上那把**不用扫：直接读
`PlayerController.Pawn`（`+0x1BC`）→ `Pawn.Weapon`（`+0x38C`），两个指针就知道现在拿的是什么，
捡枪后一拍（150 ms）就补上。另外每 10 秒才在后台扫对象表的一小段兜底，
用来兜住“没经过手”就出现在世界里的武器；整表重扫（十几万个对象、要 1 秒多）只在连接和换关卡时做。

顺带解释一个常被踩的坑：HUD 上那个数字在内存里**并不存在**，它是
`(弹匣容量 − 已用) + 备弹` 算出来的。所以按屏幕上的数字去扫描永远扫不到，
最多扫到显卡驱动里的计数器——这也是本项目一开始放弃数值扫描的原因。

手雷是这套规则的例外，也是踩坑最多的一处：它的 HUD 颗数 = **备弹 + 1**，那个“+1”
是手上那颗（弹匣数恒为 1）。所以“补满 4 颗”= 备弹写 3；而 `+0x4B0` 是游戏每帧
按备弹重算出来的派生量，写它会被立刻算回去（曾经写成 4，HUD 依然显示 1）。

审判的弹药偏移不写死，而是连接时从它自己的对象属性表现场解析；解析不到就直接报连接失败，
绝不往猜出来的地址写。2 代则是固定偏移（`+0x4A4` / `+0x4AC`），但“每把枪各不相同”的
上限（`WeaponMaxSpareAmmo`）是运行时从武器对象上读的，不是常量。

顺带一个 2 代的坑：它的 `UProperty` 布局和 3 代／审判不一样，属性偏移字段在 `+0x64`
（3 代是 `+0x54`）。一开始用 3 代的布局去读，读出来全是 0 和垃圾，所以早期只能硬扫实例；
后来拿已知的 `AmmoUsedCount = +0x4A4` 当锚点反推，才把 `+0x64` 找出来。

### 字段与槽位

槽位地址来自各个 COGBox 版本的 rexglue 符号表，**换 build / 换 TU 必须重找**。

| | 战争机器 2 | 战争机器 3 | 审判 |
| --- | --- | --- | --- |
| GNames 槽位 | `0x83158BC8` | `0x8344D918` | `0x8355A328` |
| GObjects 槽位 | `0x83158BF4` | `0x8344D958` | `0x8355A368` |
| `AmmoUsedCount` | `+0x4A4` | `+0x454` | 连接时解析（实测 `+0x4BC`） |
| `SpareAmmoCount` | `+0x4AC`（手雷 = 库存 − 1） | `+0x45C` | 连接时解析（实测 `+0x4C4`） |
| `WeaponMagSize`（每匣容量，float） | `+0x418` | `+0x3BC` | `+0x420`（连接时解析） |
| `WeaponMaxSpareAmmo`（备弹上限，float） | `+0x41C` | `+0x3C0` | `+0x424`（连接时解析） |
| `InitialMagazines`（常数，只读不写） | `+0x4B0` | — | 连接时解析 |
| 原生无限备弹位 | 无 | `+0x2C4` bit23 | `+0x2C8` bit21 |
| `Health` / `HealthMax`（无敌，int） | `+0x2B4` / `+0x2B8` | 连接时解析 | 连接时解析 |
| `CurrentBarrelHeat` / `GoalBarrelHeat`（过热，float） | `+0x8FC` / `+0x904` | 连接时解析 | 连接时解析 |
| `Actor.Owner`（骑载具时串玩家本体，int） | `+0x98` | 连接时解析 | 连接时解析 |

对象结构（三代通用）：`Outer +40`、`FName +44`、`Class +52`、`Next +60`、`SuperStruct +64`、
`Children +68`、属性偏移 `+84`、bool 掩码 `+104`。

### 运行要求

- Windows 10 / 11
- Python 3.10+（实测 3.12）
- `PyQt6`
- 游戏已在运行。修改器和游戏用同样的权限启动就行：正常双击即可，**不需要管理员**；
  只有当游戏本身以管理员身份运行时，修改器才要跟着提权（否则打不开进程）

```
pip install PyQt6
```

### 使用

```
pythonw GearsTrainer.pyw
```

也可以做个快捷方式：目标填 `pythonw.exe`，参数填 `.pyw` 的完整路径，起始位置设成脚本所在目录。

**目录里各文件是干什么的**（运行时生成的两项已加进 `.gitignore`）：

| 文件 | 作用 |
|---|---|
| `GearsTrainer.pyw` | 修改器本体，双击/快捷方式启动 |
| `GearsTrainer.ico` / `icon.png` | 程序图标（多尺寸 / 大图） |
| `make_icon.py` | 从 `assets/` 里的 logo 重新生成图标 |
| `GearsTrainer.json` | 运行时记住的语言和上次选的作品（自动生成） |
| `GearsTrainer-writes.log` | 写入留痕，只在崩溃排查时看，只保留最近 5 分钟（自动生成） |
| `docs/screenshot-*.png` | README 配图 |

1. 先开游戏，进到关卡里。
2. 打开修改器，左侧选作品，点「连接游戏」（首次扫描几秒，可以点一下取消）。
3. 点「无限子弹」「自动补满」切换，绿色=开，红色=关；3 代和审判还有一个原生标志按钮。

### 已知限制

- **仅支持单机，不支持合作模式**。
- 槽位地址是特定 build 的；换了 TU 或别的移植版本要重新找槽位。
- 2 代没有可用的原生无限弹药位，只有两个外部开关（这是游戏本身没有这个属性，不是没找到）。
- 枪械的备弹上限直接读游戏的 `WeaponMaxSpareAmmo`（每把枪不同）；万一该字段读不到
  （别的 build），会退回“连接后见过的最大备弹”，再不行就不写。
- 手雷固定补到 4 颗（2 代实战验证；备弹写 3 + 手上 1 颗 = HUD 4）。
- 审判和 2 代的弹药字段靠属性表解析，属性表结构变了会直接连不上，而不是乱写。
- 关闭修改器不会撤销已经打开的原生标志位，需要先点一下关掉再退出。

### 许可

MIT，详见 [LICENSE](LICENSE)。

[⬆ 回到顶部](#cogbox-gears-of-war-trainer) ｜ [切换到 English](#english)

---

## English

**Contents:** [What it is](#what-it-is) ｜ [Features](#features) ｜ [How it works](#how-it-works) ｜ [Offsets](#offsets) ｜ [Requirements](#requirements) ｜ [Usage](#usage) ｜ [Limits](#limits) ｜ [License](#license)

### What it is

A small tool for the **COGBox / rexglue** PC builds of Gears of War. Single-file
PyQt6 GUI, runs on Windows. It does exactly one thing: **ammo** — one switch keeps the
player's guns topped up (rounds-used zeroed every 150 ms, reserve pushed to that weapon's own
design cap, grenades back to 4), plus the game's own "infinite spare ammo" flag where the game
has one.

No health, no position, no damage, no code patching. It reads the Xbox 360 guest
memory the emulator maps into the game process. All memory work happens on a
worker thread, so walking a couple hundred thousand objects never freezes the UI.

> **Single-player only — co-op is not supported.** Do not use it online.

![GearsTrainer UI: game list on the left, the cheat switch in the middle (red = off, green = on) — infinite ammo on top, plus a "native infinite reserve flag" where the game has such a bit; connect button and a live weapon / magazine / reserve summary](docs/screenshot-en.png)

### Features

| Feature | GOW2 | GOW3 | GOWJ |
| --- | --- | --- | --- |
| Infinite ammo: zero rounds-used + reserve up to the weapon's cap (grenades to 4) | ✅ | ✅ | ✅ |
| Barrel heat zeroed (weapons that overheat and stop firing) | ✅ | ✅ | ✅ |
| God mode: pins only the player's own health back to max (on foot or riding) | ✅ | ✅ | ✅ |
| Native "infinite spare ammo" flag | — (no such field) | ✅ `+0x2C4 bit23` | ✅ `+0x2C8 bit21` |

> The old "freeze the count" switch is gone on purpose: refill already does the same thing and
> goes further (freeze only pins "rounds used" to a baseline, refill also pushes the reserve to
> the cap). Two buttons just made people think both had to be on.

The native **"infinite spare ammo" flag** is an optional second path, available in GOW3 and
Judgment only (GOW2 has no such property). It is independent of Infinite ammo: Infinite ammo
tops the numbers up every 150 ms, while the flag sets the game's own `bInfiniteSpareAmmo` bit so
the game itself refuses to consume. Infinite ammo alone is enough; stack the flag on top only if
you also want the game's internal state to say "infinite".

"Refill" does not mean one magazine — it fills to **the weapon's own design cap**,
read straight from `WeaponMaxSpareAmmo` (float) and `WeaponMagSize` (float).
Measured:

- GOW3: Lancer 360 (60/mag), pistol 72 (12), shotgun 31 (8), sniper 23 (1), grenade 3
- GOW2: Lancer 500 (50), pistol 120 (12), shotgun 31 (8), sniper 23 (1), grenade 3
  (HUD shows 3+1 = 4)
- Judgment: Lancer 360 (60), pistol 72 (12), shotgun 31 (8), grenade 3; offsets are not
  hardcoded — resolved from its property table (`+0x424` / `+0x420` measured). If the
  field is missing, it falls back to the largest reserve seen since connecting.

**Barrel heat** is handled by the same "Infinite ammo" switch (no separate button):

- Weapons that can overheat (heavy machine guns, rotary cannons) carry
  `CurrentBarrelHeat` (float, GOW2 `+0x8FC`) and `GoalBarrelHeat` (`+0x904`) on
  `GearWeapon`; only when heat reaches `MaxBarrelHeat` does the game set `bOverheated`
  and force a penalty cooldown.
- The refill tick zeroes those two **runtime** values, so heat never reaches the cap and
  the gun never stops to cool down.
- **Vehicle guns count too**: `GearVWeap_*` (the rotary cannon / cannon you fire while riding a
  Reaver) is a separate class family whose names don't start with `GearWeap`, so the instance
  scan used to miss them entirely. They now get their own list, and only the guns on **your own**
  vehicle are cooled (same ownership test as god mode: the gun's `Instigator` / `Owner` must be
  your seat pawn, your body, or your vehicle). Measured while riding a Reaver: the
  `GearVWeap_ReaverMinigun` owned by the player's `GearWeaponPawn` seat and the
  `GearVWeap_RideReaverCannon` owned by the player's `Vehicle_RideReaver` are player-side;
  the guns on enemy Reavers belong to AI seat pawns and are never touched.
- Only those runtime values are touched: `MaxBarrelHeat`, `BarrelHeatPerShot` and
  `BarrelHeatCooldownTime` (design values) are never written. Weapons that can't overheat
  already read 0, so nothing is written for them — zero cost.
- **There is a second overheat mechanism: timed.** The Brumak side gun
  (`GearWeap_BrumakWeaponBase`), the Troika (`GearWeap_TroikaBase`) and heavy miniguns
  (`GearWeap_HeavyMiniGunBase`) have no barrel-heat interpolation at all. They work as
  "keep firing longer than `MaxFiringTimeBeforeOverheat` (6 s on the GOW2 Brumak side gun)
  → set `bOverheated` → cool down for `CooldownTime` seconds". Zeroing `CurrentBarrelHeat`
  does nothing for them — that is exactly why the user still overheated while riding a
  Brumak on 2026-12-25 (`bOverheated` was in fact set at the time). The trainer now resolves
  that field group **per class family** (`bOverheated` differs per subclass: Brumak `+0x924`
  mask `0x08000000`, Troika `+0x930` mask `0x40000000`, Reaver minigun `+0x97C` mask
  `0x40000000`, heavy minigun `+0xA48` mask `0x40000000`), clears the `bOverheated` bit on
  every tick, and temporarily raises `MaxFiringTimeBeforeOverheat` to 3600 s so the threshold
  can never be reached.
- That threshold is the only design value touched temporarily, and the original is recorded
  and written back as soon as you turn "Infinite ammo" off or disconnect. `CooldownTime`,
  `OverheatPenaltyTime` and `MaxBarrelHeat` are never modified.
- The `BoolProperty` mask field sits at a different offset per game (GOW2 `+0x84`,
  Judgment `+0x68`) and is now **auto-detected**: sample a batch of bool properties, try
  candidate offsets, and keep the one with the most distinct single-bit values (GOW2 resolves
  to `+0x84` with 31 distinct bits).

**God mode** is the second switch, and it covers only the player's own pawns:

- Every 150 ms it reads health and writes it back to max whenever it dropped below max
  (raise-only). If health is already ≤ 0 (dead) it writes nothing at all, so the normal death
  flow still runs — corpses never stand up.
- Why max instead of a huge number: the health bar, the red damage vignette and script
  conditions are all computed from `Health` / `HealthMax`. Raising the max would break the HUD
  and scripted checks, while topping health back up every frame is exactly "that hit did
  nothing" — the bar simply doesn't move.
- Why not `bCanBeDamaged = false`: that would also block the scripted segments that *require*
  damage (executions, scripted deaths) and can soft-lock a level.
- While riding a vehicle the player's body is not reachable through `Controller.Pawn`
  (it reads 0), so targets are gathered along two links: ① every pawn whose `Pawn.Controller`
  is the player controller (riding a Reaver this is the seat `GearWeaponPawn`), then
  ② two rounds of `Actor.Owner` / `Instigator` expansion (measured: `Marcus.Owner` = the
  player's seat pawn, and the player's `Vehicle_RideReaver.Instigator` = `Marcus`).
- Teammates (Dom et al., AI controllers) and enemy pawns are never in the list — not one byte.

Beyond that single switch:

- **Player-held weapons only.** The weapon in hand comes straight from
  `PlayerController.Pawn.Weapon`; everything else carried is decided by
  `GearWeapon.Instigator → Pawn.Controller`: only a pawn driven by a `PlayerController` counts.
  Enemy guns, AI squadmate guns and loose level weapons are never touched — not one byte. All
  offsets are resolved from the property table by name at connect time; if what comes back
  doesn't look like a `Pawn`, the filter is dropped immediately and it falls back to excluding
  enemies by class name, so a wrong offset can never be used to write.
- Weapon instances are scanned once on connect and cached; steady state is two pointers
  (`Controller.Pawn` → `Pawn.Weapon`) for the weapon in hand.
- Every write is gated by a class-pointer check (a reused address is skipped) and
  all writes pause for 2.5 s when the object count jumps (level change, reload).
- If the game rebuilds the objects it notices and rescans, and says so in the log.
- Back to the main menu and into a level again (whole table re-addressed): after a 2.5 s
  write pause it does one full rescan and re-learns the player controller, so refill is back
  within seconds — no need to disconnect and reconnect.
- **DLC chapters / reloads whose object count changes by less than 2000** slip past that
  "count jump" trigger (that is how it broke in a DLC chapter on 2026-12-25: the log sat at
  `0 player weapon(s) of 2 tracked` and never rescanned). Two semantic triggers were added:
  (1) the player controller went stale *and* the cached weapons can no longer point at the
  player → queue a full rescan immediately; (2) the cache still holds weapons but none of them
  belongs to the player → also queue a rescan. Both are rate-limited to once every 6 s.
- Connecting locks the game selector (the other entries are greyed out and can't be clicked),
  so two panels can never write at once.
- Disconnect / game exit / failed connect resets every switch to off (red).
- Remembers the last game and UI language in `GearsTrainer.json` next to the script.
- Top-right buttons switch between Chinese and English, and open an About box with
  the version and repo URL.
- A `GearsTrainer-writes.log` write trail is kept next to the script (last 5 minutes
  only), so a crash can be lined up against whatever was written a second earlier.

### How it works

No Cheat Engine-style value scan, no code patches. The emulator maps the guest's
`GNames` / `GObjects` tables into the host process, so the tool can walk the object
graph the same way the engine does:

1. Find `gow2.exe` / `gow3.exe` / `gowj.exe` and open it (same privilege level as
   the game — normally a plain launch works).
2. Walk the `UObject` table and follow `UProperty` metadata (`+84` offset,
   `+104` bool mask) to resolve the ammo fields on the `GearWeapon` hierarchy.
3. Read and write those fields directly: zero "rounds used" (it gets pushed back within 150 ms
   of a shot) and top the reserve to the weapon's own `WeaponMaxSpareAmmo` design value.

Weapon instances are scanned once at connect time and cached, but **the weapon in hand needs no
scan at all**: `PlayerController.Pawn` (`+0x1BC`) → `Pawn.Weapon` (`+0x38C`) is two pointers, so a
picked-up gun is refilled one tick (150 ms) later. A small sweep of the object table still runs in
the background every 10 s as a safety net for weapons that appear without passing through your
hands; the full table walk (a couple hundred thousand objects, over a second) only happens on
connect and on a level change.

Worth knowing: the number on the HUD is **not stored anywhere** — it is
`(magazine size − used) + reserve`. That is why scanning for it never works; the
best you get is a counter inside the GPU driver. Ditching value scanning for the
object table is what made this project work at all.

Grenades are the exception, and the source of most of the pain: the HUD count is
**reserve + 1**, where the "+1" is the grenade in hand (the magazine count is always
1). So "fill to 4" means writing 3 to the reserve; `+0x4B0` is the magazine count the
game recomputes every frame, so writing it is pointless (it was set to 4 and the HUD
still showed 1).

Judgment's ammo offsets are not hardcoded: they are resolved from its own property
table at connect time, and if that fails the trainer refuses to connect instead of
writing to a guessed address. GOW2 uses fixed offsets (`+0x4A4` / `+0x4AC`), but the
per-weapon cap (`WeaponMaxSpareAmmo`) is read from the weapon object at runtime
rather than baked in.

One GOW2 trap worth recording: its `UProperty` layout differs from GOW3/Judgment —
the offset field sits at `+0x64`, not `+0x54`. Reading it with the GOW3 layout gave
zeros and garbage, which is why the first versions had to scan the instance instead.
It was found by anchoring on the known `AmmoUsedCount = +0x4A4`.

### Offsets

Slot addresses come from the rexglue symbol maps of each COGBox build. **A different
build or TU needs new slots.**

| | GOW2 | GOW3 | GOWJ |
| --- | --- | --- | --- |
| GNames slot | `0x83158BC8` | `0x8344D918` | `0x8355A328` |
| GObjects slot | `0x83158BF4` | `0x8344D958` | `0x8355A368` |
| `AmmoUsedCount` | `+0x4A4` | `+0x454` | resolved (`+0x4BC` measured) |
| `SpareAmmoCount` | `+0x4AC` (grenades: stock − 1) | `+0x45C` | resolved (`+0x4C4` measured) |
| `WeaponMagSize` (per-mag cap, float) | `+0x418` | `+0x3BC` | resolved (`+0x4C0` measured) |
| `WeaponMaxSpareAmmo` (reserve cap, float) | `+0x41C` | `+0x3C0` | resolved (used if present) |
| `InitialMagazines` (constant, read-only) | `+0x4B0` | — | resolved |
| native infinite flag | none | `+0x2C4` bit23 | `+0x2C8` bit21 |
| `Health` / `HealthMax` (god mode, int) | `+0x2B4` / `+0x2B8` | resolved | resolved |
| `CurrentBarrelHeat` / `GoalBarrelHeat` (overheat, float) | `+0x8FC` / `+0x904` | resolved | resolved |
| `Actor.Owner` (links body ↔ vehicle when riding, int) | `+0x98` | resolved | resolved |

Object layout (all three): `Outer +40`, `FName +44`, `Class +52`, `Next +60`,
`SuperStruct +64`, `Children +68`, property offset `+84`, bool mask `+104`.

### Requirements

- Windows 10 / 11
- Python 3.10+ (tested with 3.12)
- `PyQt6`
- The game running. Run the trainer at the same privilege level as the game:
  a normal double-click is enough — **no administrator needed**. Only elevate if
  the game itself runs as administrator, otherwise `OpenProcess` fails

```
pip install PyQt6
```

### Usage

```
pythonw GearsTrainer.pyw
```

Or make a shortcut: target `pythonw.exe`, argument the full path to the `.pyw`,
working directory set to the folder that holds it.

**What's in the folder** (the two runtime files are gitignored):

| File | Purpose |
|---|---|
| `GearsTrainer.pyw` | the trainer itself — start it via the shortcut |
| `GearsTrainer.ico` / `icon.png` | app icon (multi-size / large) |
| `make_icon.py` | rebuilds the icon from the logo in `assets/` |
| `GearsTrainer.json` | remembers language and last selected game (auto-generated) |
| `GearsTrainer-writes.log` | write trace for crash triage, last 5 minutes only (auto-generated) |
| `docs/screenshot-*.png` | README screenshots |

1. Start the game, get into a level.
2. Open the trainer, pick the game on the left, click **Connect** (the first scan
   takes a few seconds; click the button again to cancel).
3. Toggle **Infinite ammo**: green = on, red = off. GOW3 and Judgment also have a
   native-flag button.

### Limits

- **Single-player only — co-op is not supported.**
- Slot addresses are build-specific; a different TU or port needs new ones.
- GOW2 has no usable native infinite-ammo bit — only the external switch. The game
  simply has no such property.
- Reserve caps are read from the game's own `WeaponMaxSpareAmmo` (each weapon
  differs). If that field is unreadable on some other build, the trainer falls back
  to the largest reserve seen since connecting, and writes nothing if it has none.
- Grenades always fill to 4 (verified on GOW2: reserve 3 + 1 in hand = 4 on the HUD).
- GOW2 and Judgment resolve ammo fields from the property table; if that table
  changes, the trainer fails to connect instead of writing somewhere random.
- Closing the trainer does not clear a native flag you switched on; turn it off first.

### License

MIT — see [LICENSE](LICENSE).

[⬆ Back to top](#cogbox-gears-of-war-trainer) ｜ [切换到中文](#中文)

# 提交说明：local-figure-edit-guard

科研绘图 G03 · 局部修改与连续版本保护。入口 `SKILL.md`，共 12 个 UTF-8 文本文件。

---

## 好任务

### 面向哪一类任务

本 Skill 面向**单一目标区域的生成式局部改图，以及跨轮次的版本继承**：输入给定
原图、目标对象、具体修改说明、保护范围和本轮必须使用的底图版本（必要时附替换
素材），要求 AI 调用生图模型只改指定部分，交付真实修改后的图片、修改前后对照和
修改记录。

**适用对象与场景**：栅格科研插图中一个可以用矩形、多边形、椭圆或掩膜圈定的局部
——图例色块、曲线/柱体配色、散点标记、材质与纹理、箭头与标注框、以及用随附素材
替换某一局部。支持单轮，也支持 R02、R03 这类"基于指定历史版本继续改"的连续轮次。

**典型输入**：一张底图 + 一份自然语言的修改说明 + 一份版本清单。
**期望产出**：按 `output_contract` 命名的图片、前后对照图、修改记录，以及
`result.json`——每一项都写绝对路径，且在任何分支（含失败分支）都存在。

### 明确不处理

- 成组文字与多语言版式（属 G04）；
- 从底层数据重新绘图、整图改版、图形设计与美化；
- 决定一张图"应该画什么"；
- **凭空捏造或"恢复"原图中不存在的实验细节**——提示词里明令禁止新增数据点、
  数字、单位、坐标刻度值、图例文字与题注，`SKILL.md` 第 2 节硬规则第 4 条重复
  一次；
- 矢量交付物的像素级比对（需要同 DPI 栅格化两边，本包不做，如实记为 `skipped`）。

### 为什么值得做

题面点出的两个失败是不同性质的问题。"其他区域跟着变了"不是提示词写得不够好，而是
生图模型本来就不保证"别处不动"——在下文的验证中，一次模拟模型应答改动了所给裁剪
区 **80,364 像素中的 74,741 个（93%）**，其中包括被保护的图例文字，还凭空加了一行
`n=12`。靠请求模型"请不要改别处"去防这件事，方向就错了。

"选错底图丢掉前几轮修改"则是一个**可以被哈希钉死**的问题：第 N 轮的底图是否等于
第 N−1 轮已确认的输出，是一个判定，不是一个判断。

所以这个任务的价值在于把两件事各归其位：**生成交给模型，保证交给代码**。模型负责
"改好"，确定性代码负责"只改这里"和"接上上一轮"，并在报告成功之前把这两件事量出来。

---

## 好作品

### 设计原则：生成式是方法，确定性是保证

题面两次写明 Skill 的用途是"**指导 AI 调用生图模型**"。因此本包**不**用 Pillow
裁剪拼贴去替代生图调用——那样确实能让"不该改的地方保持原样"这一维轻松满分，但它
绕开了题目本身。本包的做法是：

> **题目要求生成的地方用生成，能换来保证的地方用确定性。**

目标区域的新像素由生图模型产生；随后确定性代码把这份应答**经保护掩膜合成**回底图，
掩膜外的像素保持底图原字节，再逐项验证四条不变量。保护不再是"请求"，而是**构造上
不可能违反**。这是设计优势，不是妥协。

### 文件分工

| 文件 | 职责 |
|---|---|
| `SKILL.md` | 面向 AI 的自足契约：五步流程、`editplan.json` 字段规则、全部错误码与对应修复指令、预算与降级表。明确声明"不必打开 scripts/"，避免把请求预算花在读源码上 |
| `scripts/prepare.py` | 阶段一：解析 `case.json` 的 `output_contract`、按内容识别全部输入、定位本轮底图版本、输出 brief 与**可直接填空的 editplan 骨架**，并**立刻写出一套诚实的占位交付物** |
| `scripts/genimage.py` | 阶段二：校验计划、栅格化掩膜、裁出带上下文的区域、生成提示词、探测并调度生图路由 |
| `scripts/finalize.py` | 阶段三：经掩膜合成、验证、写出全部交付物与版本台账 |
| `scripts/verify.py` | 四条不变量，可独立运行在**非本包产出**的图上 |
| `scripts/editlib.py` | 共享确定性原语：内容发现、掩膜、合成、度量、verdict 对象 |
| `rules/edit_rules.yaml` | 全部阈值（含依据注释）与路由配置，`--rules` 可覆盖 |
| `docs/generative_routes.md` | 生图模型到底怎么调、调不到时怎么办 |
| `docs/reusable_modules.md` | 每个模块的独立命令与**真实输出** |
| `docs/failure_modes.md` | 题面点名的每种失败 → 哪个文件哪个函数负责拦截 |

### 主要步骤

```
1 prepare.py            读 case.json → 契约/输入/底图版本 → brief + 计划骨架 + 安全网交付物
2 填写 editplan.json    唯一需要判断的一步：目标对象、修改说明、目标区域、保护区域
3 genimage.py           裁剪 + 提示词 + 路由探测/调度
4 调用生图模型           ← 生成式的一步
5 finalize.py           经掩膜合成 → 验证 → 写出全部交付物
```

三个脚本都**以退出码 0 打印 JSON**，判定在文件里，不在信号里。

### 关键判断规则

**保护是减法，不是加法。** 可编辑掩膜 = `target_regions ∧ ¬protect_regions`。
`target_regions` 之外的一切自动受保护，无需声明；两者重叠时保护优先。羽化只在
掩膜内部做（掩膜模糊后再乘以自身，掩膜外 alpha 恰为 0），合成后未触及像素再按
底图字节回贴一次——float 往返可能让某个通道偏 1 个最低位，那在本题就是一次真实的
保护违规。

**四条不变量，阻断项与披露项分两张表。**

| 检查 | 失败条件 | 含义 |
|---|---|---|
| `pixel_guard` | 目标区外或保护区内有像素变化 | 对应"不该改的地方是否保持原样" |
| `target_changed` | 目标区与底图逐字节相同 | 对应"指定的部分是否改好"的下限：空改不得报成功 |
| `inheritance` | 底图哈希 ≠ 输入指定版本，或 ≠ 第 N−1 轮已确认输出 | 对应"是否保留前几轮已确认的修改" |
| `figure_valid` | 无法解码／格式与契约不符／画布尺寸变了／矢量文件里塞了整幅位图 | 对应"交付文件是否符合要求" |

`fail` 阻断，消息是**写给模型的修复指令**（"重跑 finalize.py，让像素走掩膜"、
"修正 editplan.json 里这组坐标"），不是诊断。`warn` 不阻断，原文抄进
`result.json` 的 `uncertainty`。**没有测到就记 `skipped`，永远不记 `pass`**；
只要任一核心不变量被 `skipped`，`verified` 即为 false，状态最高只能是 `partial`。

**哪些检查故意不阻断**（阻断它们会误杀正确交付物）：改动量小于可编辑区 2%（细线条
或单个标记的合法改动）、保护区落在目标区内部（这正是"改图例框但不动文字"的表达
方式）、模型返回尺寸不符（重采样后披露，不退回重算）。

### 可复用性

- `verify.py` 只要两张图加一个区域就能跑，**不需要本包的其他部分**，可用于校验别
  的工具产出的改图：`--base a.png --output b.png --target-bbox 860,90,1126,216`。
  没有计划或台账时 `inheritance` 记 `skipped` 并列入 `unmeasured`，不记通过。
- 输入按**内容**识别，不按文件名：能被 Pillow 打开的是图；带
  `versions`/`base_version`/`rounds`/`history` 键的 JSON 是版本清单；带
  `output_contract`/`case_id` 的是 case 文件。因此只公开了一个案例输入
  （`case-G03R02-input`）这件事，不会让本包过拟合到那一个案例的文件名上。
- `output_contract` 缺失时退回**有文档记载的默认值**并在 `uncertainty` 里说明，
  绝不因为缺一个文件就中止——本赛道缺产物是 0 分，诚实的部分产物不是。
- 输出目录按 `OUTPUT_DIR` → `case.json:output_root` → `/app/output` → `./output`
  解析；脚本路径一律由 `$SKILL_DIR` 或相对自身解析，包内无任何硬编码的安装路径。

---

## 好效果

以下全部是实跑结果。本题组织方的案例图片未公开（公开数据集只含 `case.json` 与
manifest 两个 JSON），因此验证用的是自建合成图与模拟的模型应答；**不对组织方案例
作任何成绩或效果声称，也不引用任何平台分数。**

### 验证素材

用 Pillow 画了一张 1200×800 的合成科研插图：坐标轴、网格、刻度与刻度标签、三条带
噪声的数据曲线、右上角一个含标题与三个彩色色块 + 文字标签的图例框。

- 目标区域（图例框）：`[860, 90, 1126, 216]` = **33,516** 像素
- 保护区域（图例标题与文字）：**24,720** 像素
- 实际可编辑区域（目标 − 保护）：**8,796** 像素

模拟的模型应答刻意做成"真实生图模型会返回的样子"：完成了被要求的色块灰阶化，
**同时**在整个裁剪区叠加 ±3 的随机漂移，**并且**在被保护的图例文字区凭空加了一行
红色 `n=12`。该应答改动了裁剪区 80,364 像素中的 **74,741 个（93%）**。

### 结果一：合成步把 93% 的漂移挡在外面

经 `finalize.py` 合成后，最终交付图相对底图：

| 度量 | 值 |
|---|---|
| 总变化像素 | 7,678 |
| **目标区域之外的变化像素** | **0** |
| **保护区域之内的变化像素** | **0** |
| 可编辑区内变化比例 | 87.3% |
| 保护区文字逐字节相同 | True |

三个色块确实变成了灰阶（RGB 由 `(200,40,40)/(40,90,200)/(30,150,80)` 变为
`(212,217,213)/(143,137,143)/(58,57,62)`）。`n=12` 与 ±3 漂移被构造性丢弃。
`status: completed`，`verified: true`。

### 结果二：14 个场景的完整判定矩阵

`verify.py` 对每个场景独立运行（退出码恒为 0，判定在 verdict 文件里）：

```
--- 正例：必须不报 fail ---
R1 生成式局部修改          verified=True  fail=-                       warn=effective_edit_area
R2 正确继承 R1 输出        verified=True  fail=-                       warn=effective_edit_area
细微合法改动（5.2%）       verified=True  fail=-                       warn=effective_edit_area
极细微合法改动（1.1%）     verified=True  fail=-                       warn=effective_edit_area,target_changed
模型返回尺寸不符           verified=True  fail=-                       warn=effective_edit_area
诚实的 SVG                 verified=False fail=-   skip=pixel_guard,target_changed
含小幅内嵌位图的 SVG       verified=False fail=-   skip=pixel_guard,target_changed
--- 反例：必须被抓到 ---
裁剪区直接回贴（绕过掩膜） verified=False fail=pixel_guard
保护区内的文字被改         verified=False fail=pixel_guard
空改动冒充完成             verified=False fail=target_changed
R2 用了 R1 之前的底图      verified=False fail=pixel_guard,inheritance
位图伪装成 .svg            verified=False fail=figure_valid
格式损坏的 SVG             verified=False fail=figure_valid
画布被缩放                 verified=False fail=figure_valid,pixel_guard
```

**7 个正例，0 次误报。7 个反例，全部被对应的不变量抓到。**

两点必须如实说明：

1. 两个 SVG 正例的 `verified` 是 **false**，因为像素类不变量在矢量交付物上无法
   测量，被记为 `skipped`。这是设计意图——没测到就不能算通过——但它意味着矢量
   交付物只被 `figure_valid` 和 `inheritance` 覆盖。
2. `effective_edit_area` 这条 `warn` 在**每个**声明了内部保护区的场景里都会出现。
   它不是告警而是披露：说明本轮实际只改了 8,796 / 33,516 像素，让评审知道保护区
   是被**刻意**按底图值保持的。它不阻断，也不影响状态。

### 结果三：误报专项（这是最该怕的那种 bug）

一个会误杀正确交付物的门禁，比没有门禁更糟。两个专门构造的"合法但微小"的改动：

| 场景 | 可编辑区变化 | 判定 |
|---|---|---|
| 只改一个色块（455 / 8,796 px = 5.2%） | 高于 2% 阈值 | `target_changed: pass`，`status: completed` |
| 只改 20×5 一小块（100 / 8,796 px = 1.1%） | 低于 2% 阈值 | `target_changed: **warn**`，原文"细线条或小标记的合法改动，不算失败"，`status` 仍为 `completed` |

即**唯有逐字节无变化才判失败**；小于阈值只披露比例，不阻断。模型返回 300×184
而非 362×222 时，重采样对齐后 `pixel_guard` 仍为 0/0，`status: completed`，重采样
本身写进 `uncertainty`。

### 结果四：连续轮次

第 2 轮以第 1 轮输出为底图运行：`inheritance: pass`，台账里
`previous_output_sha256 == base_sha256 == 89da88fd…`，`rounds` 两条记录均
`confirmed: true`。把同一份第 2 轮计划的底图换成第 1 轮**之前**的图（即丢掉已确认
的灰阶图例）后：`inheritance: fail`，消息为"Round 2 was built on an image hashing
da224936…, but round 1 recorded its confirmed output as 89da88fd…. Earlier
confirmed edits are being dropped."；同时 `pixel_guard` 也因保护区内出现差异而
失败——两条独立信号指向同一个错误。

### 结果五：降级路径

| 场景 | 实测行为 |
|---|---|
| `--no-generation`（无生图模型） | 写出 `figure.png` / `before_after.png` / `changes.md` / `result.json` / `edit_manifest.json` 全部 5 个文件；`status: blocked`，`method: none`，`target_changed: fail`，修改记录标题为 *NOT YET EDITED*，图为未改动的底图 |
| 输入中无 `case.json` | `output_contract_fallback_used: true`，退回默认契约，`uncertainty` 写明 "documented default (case.json absent)"；底图仍由哈希匹配定位 |
| Pillow 与 numpy 均不可用 | `verify.py` 把 `pixel_guard`/`target_changed`/`figure_valid` 全记 `skipped`（非 pass），`verified: false`；`prepare.py` 仍写出 `changes.md` 与 `result.json`，并给出 `blocking_problem`："No readable image was found… Do not invent a figure." |

### 还会失败或受限的情况

- **区域选得对不对，本包管不了。** 把自然语言的"右上角图例"翻译成坐标是 AI 的
  判断。本包只能让错误**可见**：生成前有红框预览图，生成后 `pixel_guard` 报出
  "offending bbox"。选错但自洽的区域会一路通过所有不变量。
- **"改好了没有"只测到下限。** `target_changed` 能证明目标区确实变了、变了多少，
  不能证明变成了"浅灰/中灰/深灰"而不是别的灰。语义正确性仍然要人看或模型看。
- **矢量交付物**只被两条不变量覆盖（见上）。
- **跨轮继承依赖 `edit_manifest.json`。** 前一轮若在本 Skill 之外完成且没留台账，
  连续性记为"未验证"，不假设通过。
- **生图路由无法预先确定。** 评测环境里有什么图像工具，本包看不到，因此首选路由是
  "调用方自己的图像工具"，并如实标注 `reachable: caller-decides`，而不是声称一个
  无法观测的能力。
- **全部验证基于自建合成图与模拟应答**。真实生图模型在真实科研插图上的融合质量、
  字体与抗锯齿匹配程度，本包没有数据，不作任何声称。

### 可复算

上述每个数字都来自 `scripts/verify.py` 写出的 verdict 文件与 `result.json`，两者
都含输入文件的 sha256、区域坐标、像素计数与阈值，可按 `docs/reusable_modules.md`
里的命令在任意一对图上复算。

### 凭证

本包内任何文件都不含账号、密码、令牌或 API Key。`genimage.py` 只报告环境变量的
**名字**是否存在，从不读取、打印或存储其值；若使用 `$IMAGE_EDIT_COMMAND` 路由，
凭证由该命令自己的环境提供，不经过本包。

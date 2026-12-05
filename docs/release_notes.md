# ZF AI v0.5.3（2026-12-06 · Speech to Speech + Streaming Paraformer）

> 语音页支持可切换的 Speech to Speech 对话模式，默认识别模型换成
> **Streaming Paraformer Bilingual**（中英双语、流式）。

- 设置 →「语音」新增：
  - **语音模式**：`s2s` Speech to Speech（连续通话，可随时插话）/
    `turn` 轮流对话（一句一答，回复播完自动重新开麦）；
  - **语音识别模型**：`paraformer`（默认）/ `vosk` / `whisper`，改完下一次开始语音生效。
- 新增 `ParaformerBackend`（`services/voice/asr.py`）：sherpa-onnx
  `OnlineRecognizer.from_paraformer`，一句话复用同一个 `OnlineStream`，
  只喂新增音频；3.3 秒中文实测约 0.66 秒，中英混说可用。
- 语音桥（`services/webchat/voice_bridge.py`）把 `voice.mode` 传给
  `RealtimeVoiceSession`；`turn` 模式在该轮朗读完成后自动重新开麦，用户结束会话则不再重开。
- `VoiceServiceImpl` 每次开始聆听按 `voice.asr_backend` 重新选择后端，
  设置页保存后立即清缓存，不需要重启。
- 设置 Schema 的选项支持 `choice_labels`，下拉框显示中文说明而不是 `s2s` / `paraformer` 这类内部值。
- 打包：sidecar 带入 `sherpa-onnx` 的 `_sherpa_onnx.pyd` 与 `onnxruntime.dll`；
  模型仍放用户目录，不打进安装包。

# ZF AI v0.5.2 补充（2026-12-06 · 设置页直接管理模型服务）

> 之前只有经典界面（PySide6）能新增/编辑模型服务，Tauri 新界面只能读。
> 现在**设置 →「模型服务」**就是完整的 Provider 管理中心。

- 设置导航新增「模型服务」面板（`assets/app/js/views/settings.js`）：
  - 列出全部配置：名称、类型、接口地址、默认模型、启用状态、"已存 Key"标记；
  - 开关直接启用/停用；铅笔编辑；垃圾桶删除（带确认）；
  - 右上「新建」打开表单：名称 / 类型 / 地址 / API Key / 默认模型，支持
    「检测本机」（自动填 Ollama、LM Studio 与其它回环端口）、「扫描模型」（真实请求 `/models`）、
    「测试连接」（真实探活并显示延迟与模型数）。
- 后端接口补齐（`services/webchat/api_v2.py`）：`POST /api/v2/providers`（保存）、
  `DELETE /api/v2/providers/{id}`、`POST /api/v2/providers/{scan,test,detect}`。
  - 编辑时 API Key 留空 = **保留原密钥**，不会把已存的 Key 清掉；
  - 删除当前生效的配置会自动回退到下一个启用的配置，没有可用的则转 `disconnected`。
- 设置分组标签由 `Provider` 改为「模型服务」（`SETTING_GROUPS`），经典界面同步生效。
- 测试：`tests/services/webchat/test_api_v2.py` 覆盖保存/扫描/测试/探测/删除与密钥保留；
  `tests/services/providers/test_service.py` 覆盖删除后的状态回退。

# ZF AI v0.5.0 发布说明（2026-12-05 · 改名 ZF AI + 侧边栏重做 + 独立安卓版）

> 状态：软件正式改名 **ZF AI**；左侧导航整体重写并放大，折叠/展开与悬停都有动画；
> 聊天页输入区重置；新增**独立安卓客户端**，不依赖电脑，直接接自己的模型接口。

## ① 改名：Nexus AI → ZF AI

| 项 | 说明 |
|---|---|
| 可见位置 | 窗口标题、侧栏 Logo、关于页、页脚版本行、网页端标题、备份卡文案全部换成 ZF AI |
| 可执行文件 | `ZFAI.exe`，产物目录 `dist/ZF-AI-<版本>/` |
| 数据目录 | **仍为 `%APPDATA%\NexusAI`**（存储协议不随品牌改，改了等于换一台机器，角色/聊天/记忆会"消失"） |
| 未改 | Python 包名 `nexus_ai`、环境变量 `NEXUS_AI_HOME`、日志 `nexus.log` |

## ② 侧边栏重做（`ui/widgets/sidebar_nav.py`）

- 折叠/展开：`minimumWidth` 与 `maximumWidth` 同步做 220ms OutCubic 缓动，避免单边动画导致布局互顶"抽一下"；文字用透明度淡出/淡入，展开时延迟 70ms 再淡入。
- 条目：悬停底色 130ms 淡入；选中时左侧 3×18 的指示条从中间"长"出来（220ms），图标颜色随选中/悬停切换。
- 品牌区：自绘 30×30 渐变圆角徽标 + "Z"，不依赖图片；折叠后徽标落在 68px 列中轴上。
- 折叠态只留图标，条目自动挂 tooltip；底部折叠按钮文字在 `‹ 收起导航` / `»` 之间切换。
- 兼容性：仍继承 `QPushButton`，原有测试的 `mouseClick`、`isChecked()`、`findChildren(QPushButton)` 契约不变。

## ③ 安卓版（`android/`）

- 形态：**独立原生 App**，装到手机就能用，桌面端的聊天数据不必打开。当前 3.0.0。
- **3.0 界面重塑**：整包换掉视觉，功能不变。
  - 调色板整体压深（`#0F141C` 底 / `#161D28` 卡片 / `#2A3444` 描边），品牌紫改成 `#8B5CF6 → #C4B5FD` 渐变，发送键、当前角色卡、空态徽标、头像都用这一套渐变。
  - 顶栏：38px 渐变首字头像 + 角色名 17sp + 签名，右侧 `···` 收成 34px 圆形图标。
  - 气泡：用户侧紫渐变、右下角收小（16/16/5/16）；助手侧深色卡片 + 细描边、左下角收小，左侧配 28px 头像；气泡内 10sp 元信息（名字 · 时间）压到很轻。
  - 输入区：整块改成 24px 圆角胶囊，语音/朗读换成 36px 圆图标（麦克风、喇叭），发送键 44px 圆形渐变，生成中自动变红方块停止。
  - 空态：74px 渐变 Z 徽标 + "ZF AI" + 一句引导，不再是干巴的一行字。
  - 底部导航：四个自绘矢量图标（对话/角色/记忆/设置）+ 11sp 文字，选中紫色加粗并在上方出一条 16×3 指示条，整栏 64px。
  - 角色页：46px 渐变头像、18px 圆角卡，当前角色紫描边 + 右上角"当前"徽标；记忆页圆点改圆、输入条胶囊化；设置页卡片 18px 圆角、分区标题加字距、保存键渐变。
- 两种用法：
  - **直连模型**：聊天记录、角色、记忆存手机本地 SQLite（`zfai.db`），模型请求由手机直连你填的 OpenAI 兼容接口（DeepSeek / OpenAI / Kimi / 本地 Ollama 都行），SSE 流式逐字；
  - **电脑版**：内嵌 WebView 打开桌面端自带的网页聊天（默认 `8777`），角色、历史、记忆、模型全在电脑上，能力与桌面端一致——和 1.0 的用法相同。
- 包名 `com.zfai.chat`，minSdk 23 / targetSdk 34，纯 framework（不依赖 AndroidX / Play 服务），APK 约 81 KB。
- 底部四页：对话 / 角色 / 记忆 / 设置。
  - 对话：流式输出、Markdown（粗体/斜体/行内代码/代码块）、长按复制-朗读-删除、停止生成、错误就地显示、上下文条数可调、系统 TTS 自动朗读。
  - 角色：多角色，名字/签名/人设/开场白可编辑，新建-编辑-删除，点一下切换。
  - 记忆：给当前角色攒"他记得的事"，每次请求自动拼进 system prompt。
  - 设置：服务地址、API Key、模型、温度、上下文条数、最大 tokens、附加提示词、自动朗读、**测试连接**、**连接电脑（电脑版）**、导出当前角色记录、清空本地数据。
- 地址容错：只填 `192.168.0.100:11434` 会自动补 `http://` 和缺省端口（模型 11434 / 电脑版 8777）。
- 构建：`pwsh -File android\build_apk.ps1 -VersionName 3.0.0 -VersionCode 5`，产物 `dist/android/ZF-AI-3.0.0.apk`（aapt2 + javac + d8 + zipalign + apksigner，不依赖 Gradle）。
- 直连模式相对桌面版暂缺：群聊、表情包、日记/时间线、关系值、角色主动消息、图片理解——这些用电脑版就有。

## ④ 桌面端界面重置（`chat_page.py` / `voice_panel.py` / `theme.py` / `chat_area.py`）

- 侧栏条目由 42px 放大到 48px 高、字号 13→14px、图标 20→22px，展开宽 214→232、折叠 68→72；折叠态图标在列内居中。
- 输入区：高度下限 72→80，按钮改短文案并配 16px 线性图标（`附件` / `语音就绪` / `朗读` / `停止`），发送按钮 92×38；语音状态文案压缩到 8 字内，不再撑破输入栏。
- 气泡圆角 12→14 并加 1px 细边（助手 `#302B3A`、自己 `#56466F`），输入框圆角 16→18，工具按钮 padding 收紧。
- 修掉聊天区底部的横向滚动条（禁用横向滚动 + 气泡最大宽度按视口宽度扣掉容器内边距后计算）。

## ⑤ 验证状态

- `tests/ui`：133 passed。
- APK：aapt2 资源/清单校验、apksigner 签名校验、dex 类清单检查通过（`ZfApp`/`MainActivity` 等 10 个类齐全）。
- **未在真机或模拟器上运行**（本机 BIOS 关闭 VT-x，模拟器起不来），首次装机请按 `android/README.md` 的步骤走一遍。

---

# Nexus AI v0.4.0 发布说明（2026-11-29 · 分段回复 + 角色主动开口）

> 状态：聊天不再是"一大段文字一次性砸下来"，角色会在你久不联系时主动来找你，
> 你没回它会先想清楚再换个说法。两项能力都有开关，默认：分段开、主动关。

## ① 分段回复（默认开启）

| 项 | 说明 |
|---|---|
| 行为 | 长回复按句拆成 2~4 条短气泡，间隔约 0.3 秒依次出现；短回复（<110 字）不拆 |
| 上限 | 每段 ≤170 字，最多 4 段；超出的并进最后一段，不刷屏 |
| 历史 | 分段一起入库，重开对话还是多条，不会合并回一大段 |
| 开关 | 设置 → 角色表现 →「分段回复（长回复拆成多条气泡）」 |

## ② 角色主动消息（默认关闭）

| 项 | 说明 |
|---|---|
| 触发 | 你沉默 ≥45 分钟，角色主动发第 1 条（默认参数都可在设置里改） |
| 追问 | 你没回，隔 12 分钟再问，最多 2 条；一回复立即清零 |
| "想清楚" | 第 2 条起先做一次内心判断（你在忙 / 上一句是不是说重了），结论写进消息的思考，再换轻松、不施压的说法 |
| 约束 | 每角色每日上限 3 条；免打扰 23:00-08:00（支持跨零点）；生成失败退避 5 分钟 |
| 呈现 | 正在聊的角色直接上屏；其他角色在左侧名字旁亮未读圆点，点进去即清零 |
| 开关 | 设置 → 角色表现 →「角色主动消息」，下面的阈值/间隔/条数/时段可调 |

## ③ 同步修复

- 启动时"冒出一堆小窗又消失"：气泡内部控件在成为子控件前被 show，已改为带父创建（真实平台观测确认只剩主窗口）。
- 角色资料面板页签栏"白底浅字"：补 `QTabBar` 样式，选中页签有品牌色下划线。
- 集成冒烟夹具、UI 测试残留窗口清理等测试基建修正。

## ④ 打包与验证

- 产物：`dist/NexusAI-0.4.0/NexusAI.exe`（onedir，无需安装）。
- 门禁：UI 123 passed；非 UI 444 passed / 3 skipped；打包后启动 12 秒进程存活。

# Nexus AI v0.2.8 发布说明（2026-11-28 · 接入本机 Qwen3-TTS 语音模型）

> 状态：用户在 `C:\AI\TTS` 准备好的 **Qwen3-TTS** 语音模型已经接入 Nexus AI，
> 朗读（自动朗读 + 实时语音）现在可以直接用你自己的模型出声。
> 服务端与 Nexus 之间走的是 **OpenAI 兼容的 `/v1/audio/speech`**，
> Nexus 侧只加了"按需自动拉起本地服务"这一项能力。

## ① 接入方式

| 项 | 说明 |
|---|---|
| 服务端 | 新增 `C:\AI\TTS\server.py`：把 Qwen3-TTS 包成 OpenAI 兼容的语音服务（`/v1/models`、`/v1/audio/voices`、`/v1/audio/speech`、`/v1/unload`、`/v1/health`） |
| 音色登记 | `C:\AI\TTS\voices.json`：每条音色决定用哪个检查点、怎么用 |
| Nexus 侧 | 设置 → 语音交互 →「朗读引擎」选「模型服务」，填地址 / 模型 / 音色；新增「**本地语音服务启动命令**」，朗读时连不上就自动在后台无窗口拉起它 |
| 命令行 | `NexusAI.exe --check-tts "你好呀"`（不开窗口，把引擎、耗时、失败原因写进日志） |
| 一键启动 | `C:\AI\TTS\start_server.bat`（也可以让 Nexus 自动拉起） |

当前三个音色：

| 音色 id | 模型 | 显存 | 说明 |
|---|---|---|---|
| `baotao-clone` | 0.6B Base | 2.0GB | **推荐**：克隆白桃音色，能和聊天模型共存 |
| `baotao-clone-icl` | 0.6B Base | 2.0GB | 克隆（ICL 高保真），需要参考文本完全对齐 |
| `baotao` | 1.7B VoiceDesign | 3.9GB | 自然语言描述音色（`instruct`），最像原声但占显存 |

## ② 三个必须说清楚的技术事实

### ① 克隆路径**必须**用 bfloat16，fp16 会崩

`torch.multinomial` 的 device-side assert。README 写的是 bfloat16，
但 2070（sm_75）上 fp16 也会溢出。VoiceDesign 路径反而 fp16 正常——
所以服务端**按模式选精度**（`MODE_DTYPES`）：clone→bf16、voicedesign→fp16。

### ② 8GB 显存的卡上，聊天模型和 TTS 模型**不能同时常驻**

- 聊天模型（qwen2.5:3b）约 2.2GB，桌面本身占约 3GB；
- VoiceDesign 1.7B 需要 3.9GB → 装不下；
- 克隆 0.6B 只需 2.0GB → **能共存**。

服务端的做法：**显存够就保留聊天模型**（不动它，聊天就不会因为模型被踢
下线而重新加载）；不够才请 Ollama 让位（`/api/generate` + `keep_alive: 0`），
并等待显存真正空出来。空闲 20 秒后自动卸载自己的模型，把显存还给聊天模型。

顺带修掉一个真问题：Ollama 会**同时常驻多个模型**（实测 qwen2.5:3b +
Qwen3.5-4B 共 5.4GB），服务端会一次性让它们全部让位。

### ③ 这台机器上的生成速度是硬件决定的

无 flash-attn 的 Turing 卡上，Qwen3-TTS 的多码本生成是**逐帧串行**的：

| 音色 | 5 秒音频耗时 | 实时率 |
|---|---|---|
| `baotao-clone-icl` | 39s | 0.14x |
| `baotao-clone` | 59s | 0.09x |
| `baotao`（设计音色） | 126s | 0.04x |

所以自动朗读是**异步**的：朗读在后台线程进行，界面不卡，可以继续打字。
另外把生成上限从固定的 4096 token 改成**按文本长度自适应**
（`len(text) * 4`，12Hz 码本 ≈ 3 token/字），避免一句话生成几分钟。

## ③ 验证

| 项 | 结果 |
|---|---|
| 服务端 | `POST /v1/audio/speech` → 16bit WAV（24kHz / 单声道），三个音色全部出声（peak 0.52~0.64，无静音） |
| Nexus 端到端 | `python main.py --check-tts "你好呀，我是白桃…"` → `引擎=model`、HTTP 200、**语音自检成功（67.6s）**、exit 0 |
| 打包产物 | `NexusAI.exe --check-tts "…"` → 引擎=model、**语音自检成功（72.6s）**、exit 0 |
| 自动拉起 | 停掉服务后跑 `--check-tts`：Nexus 自己把 `C:\AI\TTS\server.py` 拉起来并完成朗读；退出时把自己拉起的服务停掉 |
| 显存共存 | 聊天模型常驻 2.2GB 时，克隆音色（2.0GB）**不触发**让位；设计音色（3.9GB）才让位 |
| 回归测试 | 新增 6 条（`tests/voice/test_model_tts_autostart.py`），含**真实拉起子进程**的用例 |
| 完整闭环 | 聊天 → 回复落库 → 自动朗读 → **Nexus 自动拉起 TTS 服务** → clone 模型合成出声（约 45s），服务端日志可查（`C:\AI\TTS\logs\server.log`） |
| 全量 | `pytest`：**982 passed / 3 skipped**，0 失败 |
| 打包 | `tools\build_release.py` 全 PASS → `dist\NexusAI-0.2.8`（261 文件 / 227.6 MB） |

顺带修掉两个真实缺陷：

1. **Nexus 不知道服务已经在跑** → 会再拉起一个（端口被占用、新进程启动失败），
   旧进程继续服务但用的是旧代码 → 偶发 500。现在拉起前先探活。
2. **角色日记写入报错**（另一个 Agent 的改动里用了 `time.monotonic()` 但
   没 `import time`）→ `NameError`，日记全部写不进去。已修。

产物：`dist\NexusAI-0.2.8\NexusAI.exe`（227.6 MB）。

---

# Nexus AI v0.2.7 发布说明（2026-11-28 · 记忆质量、模型占用闸门、语音电平）

> 状态：把上一轮列出的三项未完成全部做完，并修掉两个实测暴露的老问题。
> 这一轮还发现**另一个 Agent 在同时改同一个工程目录**（见文末"协作提示"）。

## ① 记忆提取质量（此前是台"噪声发生器"）

用户真实记忆库里 34 条记忆大半是垃圾——问句、乱码、骂人话，甚至
「我可以操你妈」被判成 *relationship*。三个根因：

| 根因 | 现象 | 修法 |
|---|---|---|
| **切句时丢掉了句末标点** | `_SENTENCE_RE` 用 `[^。！？!?；;\n]+`，问号被吃掉 → `endswith("？")` 这条疑问句判断**从来没生效过**，于是「今晚的星空是什么样」「这张图是什么颜色」全被当成"事实"存进记忆库 | 切句**保留**句末标点（判定用带标点的原句，入库时再去掉）；疑问词出现在句中任意位置也算提问 |
| **没有乱码过滤** | 「dsadasd」「213124」「FKVDSHJSAJDHJLK」「shuohua」全被当成"具体信息量高"的事实 | 既无中文又无空格的串判为乱码；指令性句子（"回答我/解释一下/帮我…"）也不再入库 |
| **单字亲属称谓无条件命中** | 「你妈」「他妈」里的"妈"也命中 → 骂人话被判成 relationship | 单字亲属称谓前面是"你/他/她/它"时不计（说的是别人的亲属） |

入库后记忆正文不再带句末标点；新增 18 条回归测试
（`tests/memory/test_extract_quality.py`）。

## ② 模型占用闸门：实时语音不再挤占聊天模型

用户上一轮的建议："建议继续沿用之前设计的自动模型资源调度系统，避免语音功能
启动后挤占聊天模型的资源。"

- `ModelResourceManager` 实现了但**没接进任何运行时代码**（只有测试引用）；
  它还是纯 async（`asyncio.Condition`），而聊天/语音都跑在工作线程里，
  跨事件循环搭桥容易死锁。
- 新增**同步**的 `ModelUsageGate`（`providers/resource.py`）：
  **本机地址并发上限 1**（同一个本地模型同一时刻只跑一个任务），
  云端 4；排队按优先级，超时抛 `ResourceBusyError`。
- 装在 `services/chat/client.py` 的 HTTP 入口上——聊天窗口与**实时语音会话**
  共用同一个 `ChatService` → 同一条客户端链路 → 天然互斥。
- 真机实测：两个并发请求打同一个本地模型，第二个**等待 11.3 秒**
  （日志：`等待模型空闲 11.3 秒后继续`），模型只加载了一次。
  假服务器集成测试断言**服务器观测到的并发峰值 == 1**。

## ③ 实时语音：真电平 + 实时字幕

- **电平一直是死的**：`realtime_vm.level_changed` 信号声明了却从未被 emit，
  `voice_page.set_level()` 也没人调用；旧实现是用"识别文本长度"去伪造电平
  （用户没开口时恒为 0，一开口又直接跳满）。
  现在从**采集帧直接算 RMS**（`audio_utils.frame_level`），25 次/秒节流。
- **语音球根本不理会电平**：`paintEvent` 里画的是固定半径的圆。
  现在球的大小与波纹振幅都跟着真实电平走。
- **识别中的中间结果（partial）从来没显示过**：`_on_realtime_partial`
  把文本丢掉了，只拿长度去伪造电平。现在有独立的"正在识别：…"实时字幕，
  最终结果落进对话记录后自动收起。
- `VoiceService.start_listening` 新增可选的 `on_level` 回调（契约
  `interfaces.py` 与 `mocks.py` 同步更新）。

## ④ 日记：退出前写完，不再丢对话

"按小时汇总角色日记"（避免逐轮生成空洞记录）的实现里，`shutdown()`
只**取消**了汇总定时器，缓冲区里的对话随进程一起没了——用户退出前聊的
那一小时等于白聊。现在退出时先把缓冲写进日记，再撤定时器。

## ⑤ 验证

| 项 | 结果 |
|---|---|
| 记忆清理 | 用户库 34 条 → 按"新提取器判定为噪声"这条客观规则**软删除** 19 条（`is_deleted=1`，可恢复），剩 15 条保留 |
| 模型闸门 | 真机：第二个请求等待 11.3 秒；集成测试：服务器观测并发峰值 == 1 |
| 电平链路 | 新增 7 条测试（`frame_level` 换算、服务层回调、会话转发） |
| 回归测试 | 新增 19 条（记忆 18 + 闸门 10 + 电平 7 …… 合计 35 条新增） |
| 全量 | `pytest`：**954 passed / 3 skipped**，0 失败 |
| 打包 | `tools\build_release.py` 全 PASS → `dist\NexusAI-0.2.7`（261 文件 / 227.6 MB） |

产物：`dist\NexusAI-0.2.7\NexusAI.exe`（227.6 MB）。

---

## 协作提示（本轮的意外）

本轮施工期间，**另一个 Agent 在同时修改同一个工程目录**
（18:45~19:03 动了 20+ 个文件，包括 `core/models.py`、`db/repositories.py`、
`ui/widgets/*`、`ui/theme.py` 等）。副作用：

1. 它在 `services/chat/service.py` 里加入了"按小时汇总日记"，**没有**同步更新
   既有测试 `tests/chat/test_context_assembly.py::test_journal_and_simulation_invoked_after_turn`，
   把全量测试跑红了 —— 本轮按"退出前写完"的语义一并修好（见 ④）。
2. 它的写入与本轮的写入存在**互相覆盖**风险：中途出现过一次
   `NameError`（读到半写文件）。本轮所有改动已逐条复核仍在位
   （电平链路 8 个文件、token 预算翻倍、联网失败提示均已验证）。

**建议**：多 Agent 并行时按"模块"切分文件所有权，或各自用分支/worktree，
否则最后写入的一方会静默吃掉另一方的工作。

---

# Nexus AI v0.2.6 发布说明（2026-11-28 · 联网搜索 + 深度思考落地）

> 状态：**联网搜索**与**深度思考**都已经在**打包产物**上跑通，并且都由用户
> 自己开关（设置 → 聊天 → 「联网搜索」/「深度思考」/「思考强度」）。
> 同版本还修掉了 4 个真 bug：退出期 access violation、默认模型挑到视觉模型、
> 联网失败静默降级、深度思考时 token 预算被推理吃光。

## ① 联网搜索

| 项 | 说明 |
|---|---|
| 开关 | 设置 → 聊天 →「联网搜索」（默认关），逐角色之外的全局开关 |
| 机制 | 走 **OpenAI function calling**：模型自己决定要不要搜、搜什么；服务层执行搜索，把结果作为上下文注入后再流式作答 |
| 搜索后端 | `services/search/`（Bing CN HTML 解析）。DuckDuckGo html/lite 在本机返回反爬页，不可用 |
| 模型要求 | 模型必须支持工具调用。Ollama 上 `qwen2.5:3b` 可用，**视觉模型不支持**（见 ③） |
| 命令行 | `NexusAI.exe --ask "帮我查一下今天上海的天气"`（同一条 ChatService 路径，方便在产物上验收） |

## ② 深度思考

| 项 | 说明 |
|---|---|
| 开关 | 设置 → 聊天 →「深度思考」+「思考强度」（low / medium / high） |
| 协议 | Ollama 走 `think: true`，推理内容取自 `delta.reasoning`（兼容 `delta.reasoning_content`）；OpenAI 兼容端点额外发 `reasoning_effort` |
| 界面 | 思考过程在气泡内**可展开**（默认折叠、有高度上限 + 内部滚动），与正文分开存储与落库 |
| 本机可用 | `deepseek-heretic:latest`（≈3000 字推理）、`sushi-coder:latest`、`Qwen3.5-4B-Uncensored` |

## ③ 修掉的真 bug

| # | 现象 | 根本原因 | 修法 |
|---|---|---|---|
| 1 | 进程退出时 `Windows fatal exception: access violation` | 后台"自动接入本地模型"线程是 **daemon**，解释器收尾时它还卡在 `socket.connect` 里；CPython 先清模块状态再让线程跑 → use-after-free | 线程改**非守护**（模块清理前会被 join）+ `threading._register_atexit` 提前置停机信号 + `shutdown_services()` 显式收尾（并保留"退出后不残留非守护线程"的既有契约） |
| 2 | 默认模型挑到**视觉模型**，联网搜索一次都跑不起来 | 列表顺序由服务端决定（Ollama 是"最近使用优先"），常常把 `qwen2.5vl:3b` 排最前；而视觉模型在 Ollama **不支持工具调用** | 新增 `pick_default_model()`：跳过嵌入/重排/语音/审核类与视觉类模型（名字含 `vl`/`vision`/`llava`），再取第一个 |
| 3 | 联网搜索失败被**静默降级**成普通回答 | 探针失败只写日志，回复里一字不提，用户以为搜了 | 失败时在回复开头给出可操作提示（"本次**没有联网**：当前模型不支持工具调用…换用 qwen2.5:3b"） |
| 4 | 深度思考时正文被截成空 / 残句 | `max_tokens` 同时装"推理 + 正文"，实测带人设的推理模型光推理就写 3000~6800 字 | 深度思考时预算翻倍（设置里的数值当"正文预算"，推理再拿一份，上限 32768）；正文仍为空时保留原有"关推理重试"兜底 |

另外修了一个**启动级**缺陷：`_try_registry()` 对可能来自第三方的 `runtime.registry`
做了硬导入 `from ... import SLOT_CONVENTIONS`——第三方实现没有这个名字就会
ImportError 把启动整个带崩（错误信息还指向一个"存在"的模块，极难排查）。
改为从已拿到的模块对象 `getattr`。

## ④ 验证

| 项 | 结果 |
|---|---|
| 产物·联网搜索 | `NexusAI.exe --ask "帮我查一下今天上海的天气…"` → 模型自发发起 `web_search`（查询「上海 今天 天气」），回复引用真实结果 |
| 产物·深度思考 | 同一命令开思考 → 思考过程 7979 字（用户真实库 · 白桃），状态机 listening → thinking → speaking → idle |
| 产物·退出 | `NexusAI.exe --smoke-exit 12` 连跑 3 次：exit 0、日志无 access violation |
| 用户真实环境 | 白桃 + 用户自己的 `settings.json`（两个开关都开着）→ 联网搜索与深度思考**同时**生效 |
| 单测 | 新增 14 条（默认模型挑选 10 + 联网失败提示 4）+ 停机 4 条 + 思考预算 1 条 |
| 全量 | `pytest`：**918 passed / 3 skipped**，0 失败 |
| 打包 | `tools\build_release.py` 全 PASS → `dist\NexusAI-0.2.6`（260 文件 / 227.5 MB） |

产物：`dist\NexusAI-0.2.6\NexusAI.exe`（227.5 MB）。

---

# Nexus AI v0.2.5 发布说明（2026-11-22 · 默认模型可"扫描后选择"）

> 状态：Provider 配置里的「默认模型」不再是空白输入框——填完接口地址，
> 点「扫描模型」即从服务端 `/models` 拉真实列表并自动选中第一个。

## ① 扫描模型

| 项 | 说明 |
|---|---|
| UI | 「默认模型」一行改为「可编辑下拉框 + 扫描模型按钮」；地址填完失焦且模型框为空时自动扫一次 |
| 服务层 | 新增 `ProviderService.fetch_models(config)`：只拉列表，**不探测状态、不写状态推送、不写缓存**（扫描不会把"已连接的 Provider"改动） |
| 结果 | 成功：`✓ 发现 N 个模型` + 列表预览，自动选中第一个（已选的模型若仍在列表中则保留）；空列表 / 失败：明确写原因与排查方向 |
| 命令行 | `NexusAI.exe --list-models "http://127.0.0.1:11434/v1"`（配合 `--api-key`） |

顺带修掉：可编辑下拉框 `clear()` 只清选项不清输入框文字，导致「新建 Provider → 填地址」被误判成
"已有模型"，自动扫描不触发（`_on_new` 里补 `clearEditText()`）。

## ② 验证

| 项 | 结果 |
|---|---|
| 真实扫描 | 指向 Ollama `http://127.0.0.1:11434/v1` → 6 个真实模型（`qwen2.5vl:3b`、`qwen2.5:3b`、`sushi-coder:latest` …），自动选中第一个 |
| 单测 | 新增 4 条服务层（含"扫描不改状态"）+ 5 条 UI 流程（填充 / 保留已选 / 空地址 / 失败 / 自动扫描）+ 4 条 CLI |
| 全量 | `pytest`：**891 passed / 3 skipped / 2 xfailed** |
| 打包产物 | `dist\NexusAI-0.2.5\NexusAI.exe --list-models …` → 6 个模型、exit 0 |

产物：`dist\NexusAI-0.2.5\NexusAI.exe`（227.5 MB）。

---

# Nexus AI v0.2.4 发布说明（2026-11-22 · 朗读接入自己的语音模型）

> 状态：**朗读引擎可在「本机语音」与「自己的语音模型」之间切换**。
> 模型侧走 OpenAI 兼容的 `POST /v1/audio/speech`，兼容 Kokoro-FastAPI、
> GPT-SoVITS-OpenAI-API、CosyVoice、openedai-speech、OpenAI 官方接口。
> 用真实的 Piper `zh_CN-huayan` 神经语音模型做了端到端验证：
> 设置 → HTTP 合成 → 16bit WAV → 声卡出声，全程无桩。

## ① 朗读接入模型（新能力）

| 项 | 说明 |
|---|---|
| 新增后端 | `ModelTTSBackend`（`services/voice/tts.py`）：`base_url` + `model` + `api_key` + 音色，逐句合成、边合成边播 |
| 设置项 | `voice.tts_backend` / `voice.tts_api_base` / `voice.tts_api_key` / `voice.tts_model`（+ 原 `voice.tts_voice` 支持手输模型音色） |
| 热切换 | `VoiceServiceImpl.attach_settings()` + `refresh_tts()`：改完设置立即生效，无需重启 |
| 诊断 | 设置页「🔌 检测服务」真实探活；命令行 `--check-tts "文本"` 打印引擎、原因、耗时 |
| 音量 | 模型接口没有音量参数 → 客户端缩放 16bit PCM（`apply_wav_volume`），设置里的音量依旧有效 |
| 语速 | `rate` -10~10 → `speed` 0.5~1.5 |

关键取舍：

* **选了模型却填错地址时不会退回 SAPI** —— 否则用户会以为模型生效了，实际听到的
  还是系统音；现在会直接报"未配置地址"。
* **只接受 16bit WAV** —— 播放层只解析 WAV；服务端返回 MP3 时给出
  "请把 response_format 设为 wav"的可操作提示（Kokoro / GPT-SoVITS / CosyVoice 都支持）。
* HTTP 错误保留服务端原话，并对 401 / 404 / 422 / 5xx 分类提示
  （例如 404 → "确认地址以 /v1 结尾"）。

## ② 顺带修掉的缺陷

| 现象 | 根因 | 修法 |
|---|---|---|
| 语速默认值莫名其妙 | `voice.tts_rate` 在 schema 里**定义了两次**（int -10~10 与 float 0.5~2.0），后者覆盖前者 | 删掉重复定义，语速回到 -10~10 的滑块语义 |
| 换引擎后音色选不到 | 音色下拉是只读的，模型音色不一定能枚举 | 设置页 / 角色编辑的音色框改为**可编辑**，支持手输 `af_bella` / `zf_xiaoxiao` |
| 改了设置要重启才生效 | 后端在首次朗读时构造后就被缓存 | 保存设置即 `refresh_tts()` 重建后端 |

## ③ 验证

| 项 | 结果 |
|---|---|
| 单元测试 | `pytest`：**878 passed / 3 skipped / 2 xfailed**（新增 16 条模型 TTS 协议测试 + 4 条 CLI 自检测试） |
| 真实模型链路 | Piper `zh_CN-huayan` + 本地 OpenAI 兼容服务：3.3 秒 WAV / 22050Hz，`sounddevice` 实际播放 3.66 秒 |
| 打包产物 | `NexusAI.exe --check-tts "晚上好…"` → `引擎=model`、HTTP 200、4.22 秒、exit 0 |
| 失败路径 | 端口未开 → "连接模型语音服务失败（…）：ConnectError …"；MP3 → "请把 response_format 设为 wav" |

产物：`dist\NexusAI-0.2.4\NexusAI.exe`（227.5 MB）。

---

# Nexus AI v0.2.3 发布说明（Agent 08 · 2026-11-22 · 第二阶段）

> 状态：**11 个服务槽位全部真实接入**，打包产物内可与真实本地模型对话
> （Ollama `qwen2.5:3b`）、可语音输入、可自动朗读、可**实时语音对话**、
> 可**发送图片**给模型（`qwen2.5vl:3b` 实测正确描述图片内容）。
> 本阶段解决第二阶段任务书里的 8 个问题（PowerShell 弹窗 / 图标标题栏 /
> 滚动条 / 焦点白框 / 清空对话入口 / 实时语音 / 自动朗读 / 人物同步），
> 并追加"发图片给模型"。

## ① 消除 PowerShell 控制台窗口

| 现象 | 根因 | 修法 |
|------|------|------|
| 每次回复都弹出黑色控制台窗口 | GUI 程序**没有控制台**，子进程（PowerShell）默认**新开**一个 | 新增 `core/winproc.py`：Windows 下统一用 `CREATE_NO_WINDOW` + `SW_HIDE`，TTS 与 netstat 都走它 |

## ② 图标与标题栏

- 窗口/任务栏/Alt-Tab 统一用 `assets/nexus.ico`（多尺寸 16~256），
  打包时作为数据文件一起带走，不再退回 Python/Qt 默认图标。
- 原生标题栏切成**深色**（DWM 沉浸式暗色模式 `DWMWA_USE_IMMERSIVE_DARK_MODE`），
  **不用无边框窗口**——系统窗口管理（拖动/双击最大化/贴边/阴影）完全不受影响。

## ③ 滚动条

`QScrollBar` 的 `groove` / `add-line` / `sub-line` 之前没写全，Windows 主题的
浅色底槽会漏出来，看起来"像没做"。现在：10px 纤细、暗色滑块、
悬停/拖动时提亮，滚动区视口一并压暗。

## ④ 焦点白框

点击左侧导航/人物列表后文字周围的白色虚线框，是样式没接管焦点框绘制
（Qt 退回画原生 focus rect）。现在 `:focus`（鼠标）与 `:focus-visible`
（键盘）分开处理：**鼠标点击只剩选中反馈，键盘 Tab 仍保留品牌色描边**。

## ⑤ 移除「清空对话」入口

右上角按钮已移除；底层 `ChatViewModel.clear_history` / 服务侧会话管理能力**保留**
（仍可被其它入口调用），历史记录与消息管理不受影响。

## ⑥ 实时语音对话模式（新增独立页面）

```
麦克风 ──► VAD ──► STT ──► LLM（流式） ──► 断句 ──► TTS ──► 播放
   ▲                                            │
   └──────────── 用户插话 → 打断播放/取消生成 ◄─┘
```

- 新增 `services/voice/realtime.py`（**不依赖 Qt**）：编排 + 打断 + 断句朗读；
- `VoiceService.start_listening(..., continuous=True)`：**持续聆听**，
  说完一句不停下来继续等下一句；
- 新增「实时语音」页面（`ui/pages/voice_page.py`）：状态动画球
  （聆听=麦克风波纹 / 思考=转圈 / 说话=声波）、对话记录、开始/停止/退出；
- **打断**：人物说话**或正在想**时用户开口 → 立刻停止播放、取消未完成的生成；
- 与普通聊天的自动朗读**完全独立**（各自的播放策略与状态管理，
  共用底层 TTS Provider）。

### ⑥-1 麦克风"没反应"的真正原因（实测）

用户反馈"无法语音输入"。查下来是**两个独立问题**：

1. **打包产物里没有 numpy** —— `sounddevice` 顶层就 `import numpy`，
   我为了瘦身把 numpy 和 faster-whisper 一起排除了，结果**产物里麦克风
   模块根本导不进来**（"语音不可用"）。numpy 必须留在包里。
2. **语音判定阈值太高** —— 实测 USB 麦克风（THS-319）安静时峰值只有
   0.0068；固定阈值 0.015 会把**所有**语音判成静音。现在绝对下限降到
   0.003（真正的阈值交给"噪声底噪 × 3"的相对规则），采集链路再加**自动增益**。

麦克风**回环实测**（扬声器放人声 → 麦克风录进来）：VAD 正确给出
`speech_start` / `speech` / `speech_end`。

## ⑦ 自动朗读控制

- 设置页新增：自动朗读开关、朗读音色（下拉列出系统音色）、语速、音量、
  ▶试听、■停止播放；
- **每个角色可以用自己的音色**（角色编辑对话框新增音色/语速/音量，
  落库到 `characters.voice_name/voice_rate/voice_volume`，v6 迁移）；
- 人物没设置时回落到全局默认；TTS 失败只提示，**不影响文字回复**；
- 朗读时状态栏有"🔊 正在朗读…"反馈（否则界面毫无动静，用户以为没朗读）；
- 默认改为**开启**（此前默认关闭，等于功能存在但没人用）。

## ⑧ 人物创建后其他模块同步

- 根因：记忆/关系/日记/时间线/人格调试器五个页面在 `showEvent` 里
  **只在人物下拉框为空时**加载一次列表，且"人物创建成功"**没有任何广播**
  ——于是新建的人物在这五处永远看不到（数据层其实是对的）。
- 修法：页面每次进入都重载 + `character_saved/character_deleted`
  广播给所有按人物分模块的 ViewModel；顺带修正"先广播后赋值"
  导致下拉框与实际选中项不一致的顺序问题。
- 附带修掉：新人物 `created_at` 写成 "HH:MM"（与 ISO 混排导致列表排序错乱）。

## ⑨ 发送图片给模型（追加）

- 输入框新增 **📎** 按钮 → 选图 → 图片存进 `cache/images/`，
  输入框上方显示文件名标签；发送时作为 OpenAI 兼容的
  `{"type":"image_url","image_url":{"url":"data:image/...;base64,..."}}` 段发给模型；
- 图片**不进数据库**（base64 一张就几百 KB，历史会被撑爆），
  库里只留描述符（路径 / MIME / 文件名），组装请求时再编码；
- 附件随消息落库、重启后仍能读回并继续带着图片对话；
- 模型不支持图片时给出**可操作**的错误（"当前模型不支持图片：请把角色的
  模型改成支持视觉的模型"）——顺带修了流式请求读不到错误响应体的老问题
  （`_safe_read_body` 没先 `read()`，用户只看到干巴巴的「500」）；
- 顺带修掉：同一条用户消息被发两遍（历史里已有本次消息时又追加一次）。

## 验证

```bash
python -m pytest -q      # 855 passed / 3 skipped / 2 xfailed
python tools/build_release.py   # 测试门禁 → 打包 → 冒烟，全 PASS
```

真实链路实测：

| 链路 | 结果 |
|------|------|
| 语音输入 | 麦克风回环（扬声器→麦克风）：VAD 正确检出 speech_start/speech/speech_end |
| 语音识别 | Vosk：SAPI 合成「你好呀，今晚的星星很亮。」→「今晚的星星很亮」 |
| 模型回复 | Ollama `qwen2.5:3b` → 星尘人设的流式回复 |
| 自动朗读 | SAPI 合成 659,972 字节 WAV，经 sounddevice 播放 |
| 实时语音 | SAPI→Vosk→Ollama→断句→SAPI，状态机 listening→thinking→speaking |
| 发图片 | `qwen2.5vl:3b` 正确描述纯蓝图片：「这张图是蓝色的」 |
| 打包产物 | 日志确认「语音能力：识别=可用｜朗读=可用」 |

---

# Nexus AI v0.2.3 发布说明 · 补充：语音（第一阶段）

> 状态：**11 个服务槽位全部真实接入**（无 Mock 兜底），打包产物内可与
> 真实本地模型对话（已用 Ollama `qwen2.5:3b` 在 `NexusAI.exe` 里实测），
> **语音输入与自动朗读也都跑通了**（Vosk 识别 + 系统 SAPI 朗读）。

## 语音：从"占位"到"能用"

| 缺陷 | 表现 | 修法 |
|------|------|------|
| **TTS 只有协议占位，`speak()` 从没被调用过** | 设置里"自动朗读"是灰的（"即将支持"） | 装配层接上 `MainWindow._on_reply_finished` → `VoiceService.speak`；设置页的开关真正生效，并显示朗读的真实可用性 |
| **ASR 与 TTS 混用一个可用性判断** | 没装麦克风依赖 → 连朗读也被一起禁用 | `VoiceService` 契约拆出 `availability()`（识别）与 `tts_available()`（朗读） |
| **麦克风按钮只说"语音不可用"** | 用户不知道缺什么 | 显示**真实原因**（缺哪个依赖 / 没有输入设备），tooltip 里给安装指引 |
| **Vosk 中文输出按词切分** | 识别结果"今晚 的 星空 像是 …"，填进输入框很难看 | `normalize_cjk_spacing` 只删中文之间的空格，英文词间空格保留 |
| **模型目录跟着 `NEXUS_AI_HOME` 走** | 测试隔离出临时目录后，真实引擎联调误判成"没装引擎" | 模型是**共享资产**：查找顺序 = `NEXUS_ASR_MODEL_DIR` → 当前数据目录 → 默认用户目录 |
| **Vosk 模型目录名必须精确匹配** | 用户下的是 `vosk-model-small-cn-0.22`，代码找不到 | 在模型目录里自动找任意 `vosk-model*` 子目录 |
| **真实引擎联调喂的是正弦音** | 真实引擎对噪声正确地返回空串，测试却要求"非空 final" | 改用**系统 TTS 念真中文**再识别：实测 vosk 还原出「今晚的星空像是宇宙深处的秘密」 |

## 打包

- 语音栈（`sounddevice` + `vosk`）进包：产物 **197.5MB**（原 170.5MB）。
- `faster-whisper` 那条"重装备选"（torch / ctranslate2 / onnxruntime / av，
  近 800MB）**排除**：默认走 Vosk，缺了不影响语音输入与朗读。

---

# Nexus AI v0.2.2 发布说明（Agent 08 · 2026-11-22）

> 状态：**11 个服务槽位全部真实接入**（无 Mock 兜底），打包产物内可与
> 真实本地模型对话（已用 Ollama `qwen2.5:3b` 在 `NexusAI.exe` 里实测）。

## 这一版解决什么

用户反馈"没法聊天、接不上自己的大模型"。逐层定位到 5 个独立缺陷：

| # | 缺陷 | 表现 | 修法 |
|---|------|------|------|
| 1 | 打包漏掉 `httpx` 与整个 `services` 包 | 产物静默降级 Mock：状态显示"已连接"，回复是假数据 | spec 补 hiddenimport / package-data；打包入口复用 `main.py` |
| 2 | 只探写死的几个端口 | 桌面端模型应用换端口就认不出（实测 2253 / 1235 / 18434） | 增回环端口扫描 + OpenAI `/models` 形状校验；需要 Key 的服务用 llama.cpp `/health`、LM Studio `/api/v0/models` 二次确认 |
| 3 | 配置指向的本地服务已经没跑 | 状态永远"错误"，用户以为软件坏了 | `auto_configure_local` 自愈（仅回环地址，云端 Provider 不动） |
| 4 | 首字节超时 30 秒 | 本地模型冷加载 33 秒 → 被误判成"服务挂了" | 默认提到 120 秒；设置页新增「首字节超时」 |
| 5 | 滚动条 range 异步 + 把"内容变高"误判成"用户上翻" | 最后一条回复露不全 | `_follow` 状态 + 延迟贴底 + 气泡按真实宽度重排 |

顺带：状态栏订阅时机修正（不再卡在 `disconnected`）、状态栏与聊天页徽标一致。

## 验证

```bash
python -m pytest -q            # 815 passed / 2 skipped / 2 xfailed
python tools/build_release.py  # 测试门禁 → 打包 → 冒烟，全 PASS
```

真实链路：打包后的 `NexusAI.exe` → 自动探测 Ollama → 写好 Provider →
发消息 → 星尘人设的流式回复落库。

---

# Nexus AI v0.1.0 发布说明（Agent 10 · 2026-11-20）

> 状态：**工程可构建，产品功能按 Mock/部分真实服务装配**。业务层仍在并行
> 开发中；未完成槽位由 ServiceRegistry 自动降级 Mock 兜底。

## 功能清单（v0.1.0 范围）

### UI 层（完整，27 项测试通过）
- 主窗口 + 深色主题（QSS）、角色列表、聊天区（气泡流式渲染、自动滚动、
  视口宽度自适应）、状态指示
- 角色编辑对话框、Provider 配置对话框、设置页（改动即保存 + 提示）
- 语音面板（ASR partial/final 工作流）、错误横幅与重试
- ChatViewModel 流式状态机（发送/取消/失败重试/清空历史）

### 服务装配（runtime）
- `ServiceRegistry`：按「模块 + 工厂函数」约定探测五个服务槽位，
  协议校验失败自动 Mock 兜底，SlotReport 记录来源
- `AppLifecycle`：按依赖顺序装配组件、统一 shutdown
- qasync 事件循环安装与安全协程调度

### 已接入真实服务（并行开发中，以 registry 探测结果为准）
- characters（内存 + 持久化）、providers、settings（JSON/SQLite 双后端）
- chat（engine 提示词拼装 + 上下文截断；探测未通过时 Mock 兜底）
- voice（探测未通过时 Mock 兜底）

## 已知问题（详见 docs/quality_report.md）

| ID | 影响 | 状态 |
| --- | --- | --- |
| R-02 | 1 万条消息历史渲染不可用（>40 倍超预算），长会话性能差 | 待修复（UI 虚拟化） |
| R-04 | 真实 Provider 后台线程回调存在竞态窗口 | 待修复（回调 marshal） |
| R-07 | 真实服务降级 Mock 时用户无感知 | 待修复（状态栏提示） |
| R-01/R-03/R-05/R-06/R-08 | 分层/引用滞留/版本号等工程一致性问题 | 低风险，待修复 |

## 构建步骤（Windows x64）

```bash
# 1. 环境自检（Python>=3.12、依赖、字体、数据目录、图标、无模型权重混入）
python tools/check_env.py

# 2. 一键构建：测试门禁(tests/ui+audit+perf) → 图标 → PyInstaller onedir → 冒烟
python tools/build_release.py

# 产物
dist/NexusAI-<版本>/NexusAI.exe      # onedir 主程序
dist/build_report.json               # 真实构建报告（步骤/结论/产物大小）
```

- 版本单源：`src/nexus_ai/__init__.py.__version__`（spec 与 check_env 均从此读取）
- 打包排除：tests/docs/packaging 与未使用的 PySide6 大模块（WebEngine/Pdf/
  Multimedia 等）；**不含任何本地模型权重**（check_env 有红线检查）
- 冒烟口径：offscreen 启动 exe 10s 进程存活（窗口未崩溃）；「发送一条
  Mock 消息流式」链路由 tests/ui/test_streaming.py 在开发环境覆盖——
  产物内无测试 instrumentation，无法在 exe 内自动驱动 GUI，此为口径局限

## 测试

```bash
python -m pytest tests/ui tests/audit tests/perf -q
# 2026-11-20 基线：62 passed / 2 skipped（chat 契约待业务交付、联调回归待真实服务） / 2 xfailed（R-01、R-02）
```

- audit：契约同构、协议签名、分层铁律、线程/资源静态与运行时审计
- perf：冷启动 <2s（中位 0.028s）、Mock 首字 <800ms（实测 14.8ms）、
  1 万条历史 VM 加载 <500ms（实测 17.8ms）、UI 渲染 1000 条 xfail（R-02）

# Nexus AI 集成联调清单（Agent 08 维护）

> 最后更新：2026-11-28 · 数据来源：`pytest`（954 passed / 3 skipped，0 失败）、
> `python tools/build_release.py`（打包 + 冒烟全 PASS）、
> **真实本地模型联调**（Ollama，打包后的 `NexusAI.exe` 里真实发消息并收到回复）、
> **真实联网搜索**（模型自发发起 `web_search`，Bing CN 真实结果被引用）、
> **真实深度思考**（思考过程 7979 字）、
> **真实模型占用闸门**（两个并发请求，第二个等待 11.3 秒，模型只加载一次）、
> **真实语音联调**（Vosk 识别 + 系统 SAPI 朗读，打包产物内同样可用）。
> 接口契约唯一事实源：`src/nexus_ai/ui/viewmodels/interfaces.py` 的 `Services` dataclass。

## 〇四、记忆质量 / 模型占用 / 语音电平（v0.2.7 新增）

| 项 | 状态 | 验证方式 |
|------|------|---------|
| **记忆提取质量** | ✅ | 用户库 34 条中 19 条被判定为噪声并软删除；问句、乱码、指令性句子、骂人话不再入库；亲属称谓不再误判。18 条回归测试 |
| **模型占用闸门** | ✅ | `ModelUsageGate`（同步）：本机地址并发上限 1，云端 4；装在 `chat/client.py` 的 HTTP 入口，聊天与实时语音共用链路 → 天然互斥。真机实测第二个请求等待 11.3 秒；假服务器断言并发峰值 == 1 |
| **实时语音电平** | ✅ | 从采集帧算真 RMS（`audio_utils.frame_level`），语音球大小与波纹随电平变化；25 次/秒节流 |
| **实时识别字幕** | ✅ | partial 文本以前被直接丢弃，现在有独立的"正在识别：…"字幕 |
| **日记不丢对话** | ✅ | "按小时汇总"的实现里 `shutdown()` 原本只取消定时器、丢掉缓冲；现在退出前先写完 |

## 〇三、联网搜索 + 深度思考（v0.2.6 新增）

| 能力 | 状态 | 验证方式 |
|------|------|---------|
| **联网搜索** | ✅ | 设置 → 聊天 →「联网搜索」；模型经 OpenAI function calling 自选查询，服务层执行 `services/search`（Bing CN）并把结果注入上下文。打包产物 `NexusAI.exe --ask "帮我查一下今天上海的天气"` 实测：模型发出「上海 今天 天气」查询，回复引用真实结果 |
| **深度思考** | ✅ | 设置 → 聊天 →「深度思考」+「思考强度」；`think: true` + `delta.reasoning`。实测 `deepseek-heretic` ≈3000 字推理、`Qwen3.5-4B` ≈8000 字；思考过程在气泡内可展开（带高度上限 + 内部滚动）并独立落库 |

同一轮修掉的真 bug：

| 现象 | 根因 | 修法 |
|------|------|------|
| 退出时 `access violation` | 后台探测线程是 daemon，解释器收尾时还卡在 `socket.connect` | 改非守护 + `_register_atexit` 停机信号 + `shutdown_services()` 显式收尾 |
| 默认模型挑到视觉模型 → 联网搜索跑不起来 | 列表顺序由服务端决定；视觉模型不支持工具调用 | `pick_default_model()` 跳过视觉/非聊天模型 |
| 联网失败被静默降级 | 只写日志，回复不提 | 回复开头给出"本次没有联网"的可操作提示 |
| 深度思考时正文被截空 | `max_tokens` 装不下"推理 + 正文" | 深度思考时预算翻倍（上限 32768） |
| 启动可能直接崩 | `_try_registry` 对第三方 registry 硬导入 `SLOT_CONVENTIONS` | 改为从模块对象 `getattr` |

## 零、本地模型"开箱即用"（v0.2.1 新增）

此前"装好本地模型却一句话也发不出去"的根因有四个，本轮一并修掉：

| 根因 | 症状 | 修法 |
|------|------|------|
| **没有任何 Provider 配置** | 每次发消息都得到"尚未配置模型服务" | 启动时后台探测本机 LM Studio(1234) / Ollama(11434) / llama.cpp(8080)，探测到就自动写一条启用中的 Provider（`services/providers/discovery.py` + `bootstrap._auto_configure_local_provider`） |
| **system 消息发了两条** | llama.cpp / LM Studio 的 chat template 渲染失败，服务端返回 500，界面上一条字都出不来 | `build_chat_payload_messages` 把人格 / 开场白 / 历史 system 段**合并成唯一一条 system** |
| **服务端流中途报错被吞掉** | 流"正常结束"但内容为空，用户看不到任何原因 | `_parse_sse_line` 识别 `{"error": {...}}` 并抛 `StreamError`（中文可读） |
| **推理模型把思考过程写进正文** | 气泡里出现一坨英文 `<think>` / `</analysis>` | `client.ThinkingFilter` 过滤思考块（开标签成对、孤立结束标签都要处理） |

另外补上：模型返回**空正文**时按错误处理（提示调大"单次回复上限"），
设置页的 `chat.max_tokens` / `chat.temperature` 现在**真的**影响请求
（`runtime.wiring.make_defaults_resolver` 读设置服务），启动时已有 Provider
会主动探活一次（状态药丸不再显示"未连接"）。

## 零点五、本地模型"真的连得上"（v0.2.2 新增）

上一节解决的是"配置写得对不对"，这一节解决的是"服务在哪儿"和"等不等得起"。

| 现象 | 根因 | 修法 |
|------|------|------|
| **桌面端模型应用换了端口就认不出** | 只探 1234/11434/8080 三个写死的端口；实测见过 2253 / 1235 / 18434 | `discovery` 增���**回环端口扫描**：枚举本机监听端口，逐个探 OpenAI 兼容的 `/models`，用响应形状严格校验过滤误报（端口枚举下沉到 `core/ports.py`，避开 Provider 包的"不得 import 进程类模块"红线） |
| **配置指向的本地服务已经没跑** | 状态永远停在"错误"，用户以为软件坏了 | `ProviderService.auto_configure_local` 增**自愈**：只有"指向回环 + 已经连不上"才把地址改写到探测到的服务；**云端 Provider 永不被本地服务覆盖** |
| **首字节超时误判"服务挂了"** | 默认 30 秒；本地模型首次请求要把权重加载进显存，实测 Ollama 冷加载 3B 用了 **33 秒** | 首字节超时默认提到 **120 秒**，并在「设置 → 对话生成」暴露 `chat.first_byte_timeout`（10–600 秒）；超时文案提示"本地模型正在加载" |
| **最后一条回复露不全** | 滚动条 range 是异步更新的，且"内容变高"被误判成"用户上翻"，自动跟随中途就停了 | `ChatArea` 用 `_follow` 状态 + 延迟贴底（`_snap_to_bottom` 连贴几轮），气泡插入后按真实视口宽度重排一次 |
| **状态栏与聊天页徽标不一致** | 状态栏订阅晚于页面，错过了"已连接"那一次推送 | `ProviderViewModel` 缓存最新状态，`MainWindow` 提前订阅并用缓存值初始化状态栏 |

扫描有 30 秒按端口缓存 + 全进程共用一个 8 线程池，避免反复装配服务时开出几百条连接线程。

## 〇二、语音（v0.2.3 新增）

| 能力 | 状态 | 验证方式 |
|------|------|---------|
| 语音输入（麦克风 → VAD → Vosk → 输入框） | ✅ 可用 | 真实链路：系统 TTS 念中文 → 16k PCM → VAD → Vosk →「今晚的星空像是宇宙深处的秘密」 |
| 自动朗读（回复 → SAPI → 声卡） | ✅ 可用 | 真实应用里抓 TTS 产出：659,972 字节 WAV（`sapi` 后端） |
| 识别引擎 | Vosk `small-cn`（45MB） | 模型在 `%APPDATA%\NexusAI\cache\models\asr\` |
| 朗读引擎（本机） | Windows `System.Speech` | 零依赖；系统自带中文语音「Microsoft Huihui Desktop」 |
| 朗读引擎（模型） | OpenAI 兼容 `/v1/audio/speech` | v0.2.4 新增：设置里填地址 / 模型 / Key，支持 Kokoro、GPT-SoVITS、CosyVoice、OpenAI |
| 模型朗读实测 | ✅ | Piper `zh_CN-huayan` + 本地兼容服务：3.3s WAV / 22050Hz → `sounddevice` 实际播放 3.66s |
| 打包产物内可用 | ✅ | `dist/NexusAI-0.2.4`（227.5MB）：`NexusAI.exe --check-tts` → `引擎=model`、HTTP 200、4.22s、exit 0 |

契约上把**识别**与**朗读**的可用性拆开（`availability()` / `tts_available()`）——
没装麦克风依赖不该连朗读一起禁用。朗读引擎在 `system` / `model` 之间切换
（`voice.tts_backend`），保存设置后通过 `refresh_tts()` 热重建，无需重启。

## 〇一、槽位装配状态

| 槽位 | 负责 Agent | 探测约定（`runtime.registry.SLOT_CONVENTIONS`） | 状态 | 已验证项 | 遗留问题 |
|------|-----------|---------|------|---------|---------|
| characters | Agent 03 | `services.characters.create_character_service` | ✅ 已交付 | 真实探测接入、协议校验、落库（重启存活） | — |
| chat | Agent 04 | `services.chat.create_chat_service` | ✅ 已交付 | 真实探测接入、消息落库、记忆/关系/人格注入 | — |
| providers | Agent 05 | `services.providers.create_provider_service` | ✅ 已交付 | 真实探测接入、探活（本地地址绕过系统代理） | — |
| settings | Agent 07 | `services.settings.create_settings_service` | ✅ 已交付 | 真实探测接入、`shutdown()` 由 lifecycle 调用 | 路径硬编码已修（支持 `NEXUS_AI_HOME`） |
| voice | Agent 06 | `services.voice.create_voice_service` | ✅ 已交付 | 真实探测接入（缺 ASR 依赖时自动降级） | 依赖缺失时仍为 real（内部降级到无声 TTS） |
| memory | Agent 01 | `services.memory.create_memory_service` | ✅ 已交付 | 真实探测接入、落库、提取算法 | — |
| relationship | Agent 03 | `services.relationship.create_relationship_service` | ✅ 已交付 | 真实探测接入、落库、阶段演进 | — |
| journal | Agent 04 | `services.journal.create_journal_service` | ✅ 已交付 | 真实探测接入 | — |
| simulation | Agent 04 | `services.simulation.create_simulation_service` | ✅ 已交付 | 真实探测接入 | — |
| persona | Agent 03 | `services.characters.persona.create_persona_compiler` | ✅ 已交付 | 真实探测接入、6 区块结构、记忆预算裁剪 | 协议注解为 `PersonaCompileResult`，实现返回 `str`（运行时不受影响） |
| router | Agent 05 | `services.providers.create_model_router` | ✅ 已交付 | 真实探测接入、三级路由 | 该槽位不进 `Services` 契约（装配层专属） |

状态图例：✅ 已交付已验证 · ⚠️ 部分交付 · ⏳ 未交付（Mock 兜底，不阻塞）

> 另有 `runtime/registry` / `runtime/lifecycle` / `runtime/qasync_loop` / `runtime/wiring`
> 四个集成层模块，全部已交付并有单测覆盖。

## 二、联调验收结果

| 验收标准 | 结果 |
|---------|------|
| `pytest tests/integration` 全通过 | ✅ 32 passed |
| 11 个槽位全部真实接入（0 个 mock 兜底） | ✅ `python main.py --smoke-exit 3` 日志 11 行 `source=real` |
| 数据跨重启存活（角色 / 记忆） | ✅ `test_data_survives_restart` |
| 记忆进入 System Prompt | ✅ `test_memory_reaches_prompt` |
| 退出码 0，无残留线程 | ✅ `test_shutdown_releases_resources` + 子进程冒烟 |
| 全量单元测试 | ✅ 807 passed / 2 skipped / 2 xfailed |
| 真实本地模型端到端（LM Studio @127.0.0.1:1234） | ✅ 流式收到角色化回复并落库 |

## 三、问题清单

### 已解决

- **P0 · 气泡文字被裁（用户可见"消息被挡住一半"）** —— 已解决：
  主题 QSS 给 `#bubbleText` 加了内边距，视口比控件矮 12px；
  旧代码按"控件宽度"排版、按 fontMetrics 估算高度，每个气泡都少一截，
  流式输出时视口停在底部 → 被裁掉的正是**消息开头**。
  现在按**真实文档排版**算高度（`message_bubble._relayout`），
  量视口差值的探针必须 `show()` 一次才准（未显示时视口还是默认 640x480）。
  回归测试：`tests/ui/test_message_bubble_layout.py`（**带主题 QSS** 才算数）。
- **P0 · 旧库缺列导致关系/绑定静默失效** —— 已解决：
  v3/v4 的 schema 文件在迁移发布后被追加过列（`relationships.interactions`、
  `relationships.note`、`character_model_bindings.source`），
  而旧库早已把这两次迁移记为"已应用" → 写关系时
  `no column named interactions`。新增 **v5 迁移**做幂等补列
  （`Migration.apply_fn`：列不存在才补，语句写死不拼接）。
- **P1 · db 缺少工厂与默认路径** —— 已解决：服务层统一通过
  `core.config.get_app_paths()` 解析路径；`bootstrap` 用 `_database_singleton`
  保证全应用共用一份连接池，并把仓储注入各服务（`runtime/wiring.py`）。
- **P2 · 测试文件同名导致全量收集中断** —— 已解决：
  `pyproject` 的 `consider_namespace_packages` + 各目录 `__init__.py`。
- **P3 · settings 写真实用户目录** —— 已解决：跟随 `NEXUS_AI_HOME`。
- **P4 · 聊天假 HTTP 服务测试失败** —— 已解决：根因是**系统代理**
  （Windows 注册表代理设置）把本地请求绕到了代理上。
  新增 `core/net.should_bypass_proxy()`：本地与内网地址一律直连。
- **P5 · qasync 退出噪音** —— 仍在（低优先级）：解释器退出时偶发
  `qasync QEventLoop.__del__ → RuntimeError: Signal source has been deleted`，
  不影响功能与退出码。

### 新增观察

- **httpx.Client 创建耗时 1.8 秒**（Windows 加载系统证书库）。
  已改为进程内缓存 SSL 上下文（`core/net.cached_ssl_context()`），
  新建客户端降到约 0.08 秒；全量测试用时由 130s 降至 60s。
- **同一份数据类被定义了两遍**（`PersonaSpec`/`PromptContext`/`SimEvent`/`JournalEntry`），
  导致人格文本被 `str()` 成 repr、时间线与日记页崩溃。已统一到 `core.models`，
  服务侧改为 re-export 共享类。

### 导航与页面

7 个导航项全部可点、无灰色占位（仅「性能监控」仍是占位）：
对话 / 记忆 / 关系 / 日记 / 时间线 / 人格调试器 / 设置。

- **角色 → 模型绑定**已在聊天页接上（`ChatPage` 持有 `ModelRouter`，
  角色编辑器的模型下拉列出 Provider + 模型，保存即写
  `character_model_bindings` 表）。

## 四、接线说明

```python
from nexus_ai.runtime.lifecycle import AppLifecycle
from nexus_ai.runtime.qasync_loop import install_qasync
from nexus_ai.ui.app import create_application, create_main_window

app = create_application()
loop = install_qasync(app)
lifecycle = AppLifecycle()           # 内部会装配 11 个槽位并共享一份 Database
with loop:
    services = lifecycle.startup()
    window = create_main_window(services=services)
    window.show()
    loop.run_forever()               # 退出时（aboutToQuit）调用 lifecycle.shutdown()
```

- 服务槽位探测失败自动 Mock 兜底，**任何服务未交付都不会阻塞启动**。
- `AppLifecycle.shutdown()` 幂等、永不抛出；先停录音/生成/探活，再关真实服务，
  最后 LIFO 执行 cleanup 钩子（db 最后关闭）。
- 跨槽位依赖（聊天 ← 记忆/关系/人格/日记/虚拟时间）在装配完成后统一接线，
  见 `bootstrap._wire_cross_slot_dependencies` 与
  `ChatServiceImpl.attach_context_services`。
- **本地模型自动接入**在装配之后、后台线程里做
  （`bootstrap._auto_configure_local_provider`）：探测有网络超时，
  绝不能拖慢窗口显示；已有启用的 Provider 时不动用户配置。

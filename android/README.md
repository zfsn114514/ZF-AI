# ZF AI 安卓版

独立 App：聊天记录、角色、记忆都存在手机里，模型直连你自己填的接口，**不需要电脑**。

- 包名 `com.zfai.chat`，应用名 **ZF AI**
- minSdk 23（Android 6.0），targetSdk 34
- 纯 framework 实现，不依赖 AndroidX / Google Play 服务，APK 约 127 KB
- 只走 `POST /chat/completions`，OpenAI、DeepSeek、Kimi、通义、本地 Ollama/one-api 都能接
- 界面全部代码绘制（`res/drawable` 里只有 16 个自绘矢量图标），换配色只改 `Ui.java` 顶部常量
- 与桌面端同一套「极光玻璃」语言：近黑蓝底、薄荷/天蓝/淡紫渐变、半透明玻璃卡片、悬浮底部 dock
- API Key 和电脑版口令用 Android Keystore 加密，密文独立存放且排除在系统备份之外

## 两种用法

App 里有两套完全独立的东西，先想清楚要用哪一套：

| | 直连模型（对话页） | 电脑版（WebView） |
|---|---|---|
| 数据在哪 | 手机 SQLite | 电脑上的 ZF AI |
| 模型请求由谁发 | 手机 | 电脑 |
| 需要电脑开着 | 不需要 | 需要 |
| 有什么 | 角色、记忆、上下文、TTS | 桌面端全部能力（群聊、表情包、日记、时间线、关系值、主动消息） |
| 两边同步 | 不同步 | 不同步 |

**电脑版怎么用**：设置页「连接电脑（电脑版）」填电脑地址（默认 `192.168.0.100:8777`），
口令留空（除非桌面端设置里设了 `web.token`），点「打开电脑版」。
也可以在对话页右上角 `···` → 「打开电脑版（网页）」直接进。

前提：

1. 电脑上 ZF AI 正在运行，且设置里开了**允许局域网访问**（`settings.json` 的 `web.lan: true`）。
2. 手机和电脑连同一个 Wi-Fi。
3. 电脑防火墙放行 8777（已加规则 `ZF AI WebChat 8777`）。

## 目录

```
android/
├─ app/src/main/
│  ├─ AndroidManifest.xml
│  ├─ java/com/zfai/chat/
│  │  ├─ ZfApp.java            # Application：数据库 + 偏好
│  │  ├─ MainActivity.java     # 底部四页壳（悬浮玻璃 dock）
│  │  ├─ AuroraView.java       # 自绘极光背景
│  │  ├─ WebChatActivity.java  # 电脑版（WebView 连桌面端网页）
│  │  ├─ ChatView.java         # 对话（流式）
│  │  ├─ CharactersView.java   # 角色与人设
│  │  ├─ MemoryView.java       # 长期记忆
│  │  ├─ SettingsView.java     # 模型/聊天/数据 + 检查更新
│  │  ├─ UpdateChecker.java    # GitHub Releases 检查（API + atom 兜底）
│  │  ├─ ChatClient.java       # SSE 流式客户端
│  │  ├─ Store.java            # SQLite：角色/消息/记忆
│  │  ├─ SecretStore.java      # Keystore 加密 API Key / 电脑口令
│  │  ├─ ImageStore.java       # 聊天图片压缩、缩略图、清理
│  │  ├─ Speaker.java          # 系统 TTS / M5-TTS
│  │  └─ Ui.java               # 颜色与控件工厂
│  └─ res/                     # 名称、主题、图标、备份规则
├─ tools/make_icons.py         # 生成紫渐变 Z 图标
└─ build_apk.ps1               # 一键打包（aapt2 + javac + d8 + apksigner）
```

## 构建

需要 Android SDK（`platforms;android-34`、`build-tools;36.0.0`）和 JDK 21。
本机已装在 `C:\Android\sdk` 与 `C:\Program Files\Java\jdk-21`。

```powershell
pwsh -File android\build_apk.ps1 -VersionName 3.3.0 -VersionCode 9
# 产物：dist\android\ZF-AI-3.3.0.apk
```

> 构建脚本自动挑 `build-tools` 里最高的版本。34.0.0 自带的 d8（R8 8.2.2）处理
> JDK 21 编译出来的匿名类会崩（内部 NPE），必须用 35+。

## 检查更新（GitHub）

设置页「数据与关于」→「检查更新（GitHub）」请求
`api.github.com/repos/zfsn114514/ZF-AI/releases`，挑出 **tag 含 `android`**
的最新 Release（或任意带 `.apk` 资产的 Release），与本机 `versionName` 比较：

* 有新版本 → 「发现新版本 x.y.z」对话框，带更新说明和「去下载」按钮
  （有 apk 资产直接给 `browser_download_url` 下载，没有就打开发布页）。
* 已是最新 → 显示当前版本与数据来源。
* 仓库里只有桌面版 → 明确提示「GitHub 上还没有安卓安装包」并给发布页入口。
* API 被限流（无 token 时按 IP 计数，常见 403）自动退回 `releases.atom`
  （公开 feed，不占配额）；两条都不通才报错。

只做「发现 + 打开下载」，不自动安装：Android 静默更新需要额外权限，收益不大。

### 发版约定（重要）

1. 安卓 Release 的 tag 必须含 `android`，例如 `android-v3.3.0`。
   不要拿桌面版 tag（`v0.5.3`）发安卓包——两边版本号体系不同，
   直接比会把 `0.5.3` 判成比 `2.0.0` 旧，永远显示"已是最新"。
2. 资产里上传构建脚本产出的 `ZF-AI-x.y.z.apk`。
3. 同一份 keystore 签名才能覆盖安装，手机上的数据不会被清。

### 离线自检

```powershell
# 版本解析/比较 + GitHub 两种响应格式的解析规则（29 项）
$jdk="C:\Program Files\Java\jdk-21"; $aj="C:\Android\sdk\platforms\android-34\android.jar"
& "$jdk\bin\javac.exe" -encoding UTF-8 -source 8 -target 8 -cp "android\tools\lib\json.jar;android\build\classes" -d android\build\test android\tools\UpdateCheckerTest.java
& "$jdk\bin\java.exe" -cp "android\build\test;android\tools\lib\json.jar;android\build\classes;$aj" com.zfai.chat.UpdateCheckerTest
```

## 第一次打开

1. 进「设置」，填 **服务地址**、**API Key**、**模型名**。点「快速填入」可以套用
   DeepSeek / OpenAI / Kimi / Ollama 的默认地址。
2. 点「保存设置」。
3. 回「对话」直接聊。想换一种性格就进「角色」改人设。

## 功能

| 页面 | 能力 |
|---|---|
| 对话 | 流式逐字、Markdown（粗体/斜体/行内代码/代码块）、长按复制-朗读-删除、上下文条数可调、停止生成、错误就地显示在气泡里；极光空状态与玻璃输入卡；滑到顶部自动加载更早消息；选图、压缩、预览与多模态发送 |
| 角色 | 多角色；名字、签名、人设（system prompt）、开场白、M5-TTS 音色；新建/编辑/删除；点一下切过去聊；玻璃角色卡与当前角色胶囊 |
| 记忆 | 给当前角色攒"他记得的事"，每次请求自动拼进 system；编号玻璃条目与空状态 |
| 设置 | 服务地址、Key、模型、温度、上下文条数、最大 tokens、附加提示词、自动朗读、朗读引擎（系统 / M5-TTS）、M5 地址/模型/默认音色、清空记录、检查更新（GitHub）；分组玻璃卡与悬浮保存条 |

另外：系统 TTS / M5-TTS 朗读最近一条回复，系统语音识别填进输入框；图片消息需要所选模型支持视觉输入。

### M5-TTS 怎么接

手机不跑模型，只通过局域网调用电脑上的 OpenAI 兼容 `/audio/speech`：

1. 在电脑启动 M5-TTS（默认 `http://0.0.0.0:8891`，接口路径 `/v1/audio/speech`）。
2. 手机设置页「朗读」选 **M5-TTS**，地址填 `http://电脑局域网IP:8891/v1`，模型 `m5-tts`。
3. 想给角色不同声音，在角色编辑里填 M5 音色名；留空用设置页默认音色。
4. 连接失败会自动回退系统 TTS，不会让聊天卡住。

## 和桌面版的差别

- 没有群聊、表情包、日记、时间线、关系值、角色主动消息——这些依赖桌面端的素材库和后台调度。
- 数据只在本机，不跨设备同步；换手机不会跟过去。
- 图片消息已支持，但需要模型本身支持视觉；纯文本模型会返回服务端错误。
- API Key 和电脑版口令用系统 Keystore 加密，密文不进入系统备份；恢复或换机后需要重新填一次。

## 限制

- 未在真机 / 模拟器上跑过（这台机器 BIOS 关了 VT-x，起不了模拟器）；
  APK 已通过 aapt2 校验、apksigner 签名校验和 dex 结构检查。
- 升级必须用同一份 `keystore/zfai-release.jks` 签名，否则系统拒绝覆盖安装。
  **这个 keystore 别删也别外传。**

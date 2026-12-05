"""OpenAI 兼容 SSE 流式客户端。

**选型说明：httpx**
-------------------
* 原生支持连接超时（connect）与读取超时（read）分离 → 直接满足
  「连接 10s / 首字节 30s」的要求（read 超时贯穿全流：首字节等待与流中
  相邻数据间隔都受 30s 保护，比跨 socket 调超时更可靠）；
* ``stream()`` + ``iter_lines()`` 增量读取 SSE，不需要把响应整体载入内存；
* **取消 = 关闭 response/connection**（``close()``），底层 socket 立即断开，
  阻塞中的 ``iter_lines`` 随即抛出退出，取消延迟远小于 200ms；
* 语义化异常层次（``httpx.TimeoutException`` / ``TransportError``）
  便于在 service 层映射为中文可读错误。

协议实现
--------
``POST {base_url}/chat/completions``，``stream=true``，逐行解析
``data: {...}``，取 ``choices[0].delta.content`` 增量投递；
``data: [DONE]`` 结束。
"""
from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator

import httpx

from nexus_ai.core.net import cached_ssl_context, should_bypass_proxy

from .tools import ToolCallAccumulator


def _acquire_model_usage(
    request: "StreamRequest", holder: str, timeout: float
) -> object | None:
    """占用模型：同一个本地模型同一时刻只跑一个任务。

    为什么要这个闸门
    ----------------
    聊天窗口与**实时语音会话**共用同一个 ``ChatService``，也就共用同一条
    HTTP 客户端链路。本地模型（Ollama / LM Studio）同一时刻只能加载一份
    权重：两个任务同时跑会各加载一份，8GB 显存的机器直接显存不足。

    所以本地地址的并发上限是 1，后来者排队；云端地址基本不会排队。
    闸门是**同步**的（聊天/语音都跑在工作线程里），实现见
    ``nexus_ai.services.providers.resource.ModelUsageGate``。
    """
    from nexus_ai.services.providers.resource import ResourceBusyError, global_model_gate

    try:
        return global_model_gate().acquire(
            request.base_url,
            request.model_id,
            timeout=max(5.0, float(timeout)),
            holder=holder,
        )
    except ResourceBusyError as exc:
        raise StreamError(
            f"模型正被其它任务占用（本地模型同一时刻只能跑一个），请稍后重试：{exc}"
        ) from exc


def _release_model_usage(lease: object | None) -> None:
    """释放模型占用（幂等）。"""
    if lease is None:
        return
    from nexus_ai.services.providers.resource import global_model_gate

    global_model_gate().release(lease)  # type: ignore[arg-type]


class StreamError(Exception):
    """流式请求失败（已映射为中文可读信息的异常）。"""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class StreamCancelled(Exception):
    """生成被用户取消（内部信号）。"""


class StreamDegeneration(StreamError):
    """模型输出退化（复读 / 思考失控），本次生成被主动中止。

    与普通 :class:`StreamError` 的区别：这**不是**故障，模型确实还在说话，
    只是进入了"同一段内容反复吐"的退化状态。上层应当把它当作"正常结束 +
    截断"，而不是弹错误横幅。

    Attributes:
        text: 已生成并**去掉重复尾巴**的正文（可直接作为最终回复落库）。
        thinking: 已生成的思考内容（同样去掉重复尾巴）。
        reason: ``repeat``（正文复读）/ ``repeat_thinking``（思考复读）/
            ``thinking_timeout``（思考超时）。
    """

    def __init__(
        self,
        message: str,
        *,
        text: str = "",
        thinking: str = "",
        reason: str = "",
    ) -> None:
        super().__init__(message)
        self.text = text
        self.thinking = thinking
        self.reason = reason


class RepetitionGuard:
    """退化重复（复读机）检测。

    本地量化模型在温度偏高 / 上下文过长时常见"复读"：同一句或同一段连着
    吐三遍以上，直到 token 预算烧完（思考通道里也一样）。这里在增量文本上
    做轻量检测：维护最近 ``min_copies * max_period`` 个字符的窗口，只要窗口
    结尾是"同一段连续出现 N 次"（周期 4~240 字），就返回该重复段在**全文**
    中的起始位置。

    为什么要求"连续 3 次"而不是"出现 2 次"：正常回复里引用同一句话两次很
    常见（"你说'早上好'，我也说'早上好'"），但连续三次一模一样基本只有
    退化采样才会出现。特别短的块（<10 字，例如"对不起。"）要求 4 次——
    强调语气说三遍是正常表达；超长段落（>=96 字）允许只出现 2 次——整段
    复制两遍已经明显不正常。
    """

    def __init__(
        self,
        *,
        min_period: int = 4,
        max_period: int = 240,
        min_copies: int = 3,
        check_every: int = 12,
    ) -> None:
        self.min_period = max(1, int(min_period))
        self.max_period = max(self.min_period, int(max_period))
        self.min_copies = max(2, int(min_copies))
        self.check_every = max(1, int(check_every))
        self._window = ""
        self._total = 0
        self._pending = 0

    @property
    def total(self) -> int:
        """已经喂进来的字符总数（用于把重复起点换算成全文下标）。"""
        return self._total

    def feed(self, text: str) -> int | None:
        """喂入一段增量；检测到复读时返回重复段在全文中的起始下标。"""
        if not text:
            return None
        self._total += len(text)
        self._pending += len(text)
        window_size = self.max_period * self.min_copies
        self._window = (self._window + text)[-window_size:]
        if self._pending < self.check_every:
            return None
        self._pending = 0
        return self._find_loop()

    def _find_loop(self) -> int | None:
        window = self._window
        size = len(window)
        if size < self.min_period * self.min_copies:
            return None
        # 重复块必然以同一个字结尾：只在这些"同字位置"上反推周期，
        # 避免每个分片都把 4~240 全扫一遍（流式下每秒几十个分片）。
        last = window[-1]
        positions: list[int] = []
        found = window.find(last)
        while found >= 0:
            positions.append(found)
            found = window.find(last, found + 1)
        for position in reversed(positions):
            period = size - 1 - position
            if period < self.min_period or period > self.max_period:
                continue
            if period >= 96:
                copies = 2
            elif period < 10:
                copies = 4
            else:
                copies = self.min_copies
            if period * copies > size:
                continue
            block = window[size - period:]
            if all(
                window[size - k * period: size - (k - 1) * period] == block
                for k in range(2, copies + 1)
            ):
                return self._total - period * copies
        return None


@dataclass
class StreamOptions:
    """流式请求参数。

    Attributes:
        connect_timeout: 连接超时（秒）。
        first_byte_timeout: 首个 SSE 数据到达的超时（秒）；该值同时作为
            流式过程中相邻数据块的读取超时。
            默认 120 秒——**本地模型服务首次请求要把权重加载进显存**，
            实测 Ollama 冷加载 3B 模型耗时 33 秒，30 秒的默认值会直接
            把"模型正在加载"误判成"服务挂了"。
        total_timeout: 总时长上限（秒）；None 表示不限。默认 300 秒——
            没有上限时，退化模型可以一直吐重复内容，用户只能干等或手动停止。
        thinking_timeout: 深度思考阶段的最长持续时间（秒）；None 表示不限。
            思考阶段只说不答、或陷入复读时，超过该时长就中止并改为直接作答。
        anti_repeat: 是否开启重复保护（检测正文/思考里的"复读机"并截断）。
        max_retries: 连接类失败自动重试次数（不重试 HTTP 4xx/取消）。
    """

    connect_timeout: float = 10.0
    first_byte_timeout: float = 120.0
    total_timeout: float | None = 300.0
    thinking_timeout: float | None = 60.0
    anti_repeat: bool = True
    max_retries: int = 1
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class StreamOutcome:
    """一次流式请求的结果（除正文外，还可能带工具调用）。"""

    text: str = ""
    tool_calls: list = field(default_factory=list)


@dataclass
class StreamRequest:
    """一次流式补全请求。"""

    base_url: str
    api_key: str
    model_id: str
    messages: list[dict[str, str]]
    temperature: float = 0.7
    top_p: float = 1.0
    max_tokens: int = 2048
    extra_params: dict = field(default_factory=dict)
    #: 深度思考：请求模型输出推理过程（Ollama 用 ``think``，OpenAI 兼容用 ``reasoning_effort``）
    deep_thinking: bool = False
    #: 思考强度：low / medium / high（仅对支持的后端生效）
    thinking_effort: str = "medium"
    #: 随请求发给模型的工具声明（联网搜索）
    tools: list[dict] = field(default_factory=list)


def _is_local_endpoint(base_url: str) -> bool:
    """是否本机 / 内网端点。

    本机推理模型默认会先长篇思考（token 预算可能全被思考吃掉），所以
    「未开启深度思考」时对这类端点显式关掉推理；云端端点不动。
    """
    return should_bypass_proxy(base_url)


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    if not base.endswith("/v1"):
        # 常见容错：用户只填了 host，自动补 /v1
        base = base + "/v1"
    return f"{base}/chat/completions"


def stream_chat(
    request: StreamRequest,
    options: StreamOptions,
    on_chunk: Callable[[str], None],
    cancel_check: Callable[[], bool] | None = None,
    on_thinking: Callable[[str], None] | None = None,
    outcome: "StreamOutcome | None" = None,
) -> str:
    """同步执行一次流式补全，逐 delta 调用 ``on_chunk``。

    Args:
        on_thinking: 推理过程的回调（深度思考开启时用）。不传时思考内容
            会被 ``ThinkingFilter`` 丢弃（旧行为）。

    返回完整拼合的回复文本。

    Raises:
        StreamCancelled: cancel_check 返回 True。
        StreamError: 网络 / 超时 / HTTP 状态错误 / 响应格式非法（中文可读）。
    """
    attempts = options.max_retries + 1
    last_error: Exception | None = None

    for attempt in range(attempts):
        try:
            return _stream_once(
                request, options, on_chunk, cancel_check, on_thinking, outcome
            )
        except (StreamCancelled, StreamError):
            raise  # 取消与已映射的业务错误不重试
        except httpx.TransportError as exc:
            # 仅连接类错误（DNS/连接失败/连接超时）允许重试
            last_error = exc
            if attempt + 1 >= attempts:
                break

    if isinstance(last_error, httpx.ConnectTimeout):
        raise StreamError("连接超时：无法在规定时间内连接到模型服务，请检查网络或地址。")
    raise StreamError(
        f"连接失败：无法连接到模型服务（{type(last_error).__name__}）。"
    )


def _watch_cancel(cancel_event: threading.Event, response: httpx.Response) -> None:
    """取消监视线程：事件触发时立即关闭底层连接。

    关闭连接会让阻塞在 ``iter_lines`` 中的读取立刻抛出传输错误，
    从而把取消延迟收敛到远小于 200ms（即使服务器暂时没有数据）。
    """
    while True:
        if cancel_event.wait(0.05):
            break
    try:
        response.close()
    except Exception:
        pass


def _is_cancelled(cancel_check) -> bool:
    """取消检查：支持 threading.Event 或 Callable[[], bool]。"""
    if cancel_check is None:
        return False
    if isinstance(cancel_check, threading.Event):
        return cancel_check.is_set()
    return cancel_check()


def _build_payload(request: StreamRequest) -> dict:
    """组装请求体（流式与非流式共用）。"""
    payload = {
        "model": request.model_id,
        "messages": request.messages,
        "stream": True,
        "temperature": request.temperature,
        "top_p": request.top_p,
        "max_tokens": request.max_tokens,
        **request.extra_params,
    }
    # 深度思考：Ollama 用 think，OpenAI 兼容端点用 reasoning_effort。
    # 两个都发（后端会忽略不认识的参数）。
    if request.deep_thinking:
        payload["think"] = True
        if request.thinking_effort:
            payload["reasoning_effort"] = request.thinking_effort
    elif _is_local_endpoint(request.base_url):
        # 本机推理模型（Qwen3 / Qwen3.5 等）默认先长篇思考，token 预算会被
        # 思考吃光、正文为空（用户看到「请求失败」）。Ollama 的 /v1 不认
        # top-level think，但认 reasoning_effort="none"（实测同一条消息
        # 27 秒空回复 → 1.3 秒直接出正文）；本地其他后端会忽略该字段。
        payload["reasoning_effort"] = "none"
    # 工具（联网搜索）
    if request.tools:
        payload["tools"] = request.tools
    return payload


def complete_chat(request: StreamRequest, options: StreamOptions) -> dict:
    """**非流式**补全，返回服务端的 JSON 响应。

    联网搜索用它做第一步："模型要不要搜、搜什么"——拿到工具调用后
    执行搜索，再走正常的流式回答。
    """
    payload = _build_payload(request)
    payload["stream"] = False
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        **options.headers,
    }
    if request.api_key:
        headers["Authorization"] = f"Bearer {request.api_key}"
    timeout = httpx.Timeout(
        connect=options.connect_timeout,
        read=options.first_byte_timeout,
        write=options.connect_timeout,
        pool=options.connect_timeout,
    )
    try:
        lease = _acquire_model_usage(request, "search-probe", options.first_byte_timeout)
        try:
            with httpx.Client(
                timeout=timeout,
                trust_env=not should_bypass_proxy(request.base_url),
                verify=cached_ssl_context(),
            ) as client:
                response = client.post(
                    _endpoint(request.base_url), headers=headers, json=payload
                )
                if response.status_code >= 400:
                    body = _safe_read_body(response)
                    raise StreamError(
                        _status_message(response.status_code, body),
                        status_code=response.status_code,
                    )
                return response.json()
        finally:
            _release_model_usage(lease)
    except (StreamError, StreamCancelled):
        raise
    except httpx.TimeoutException as exc:
        raise StreamError(f"响应超时：{exc}") from exc
    except httpx.TransportError as exc:
        raise StreamError(f"连接失败：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise StreamError(f"响应格式错误：无法解析服务端返回的 JSON（{exc}）。") from exc


def _stream_once(
    request: StreamRequest,
    options: StreamOptions,
    on_chunk: Callable[[str], None],
    cancel_check: Callable[[], bool] | None,
    on_thinking: Callable[[str], None] | None = None,
    outcome: "StreamOutcome | None" = None,
) -> str:
    started = time.monotonic()
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        **options.headers,
    }
    if request.api_key:
        headers["Authorization"] = f"Bearer {request.api_key}"

    payload = {
        "model": request.model_id,
        "messages": request.messages,
        "stream": True,
        "temperature": request.temperature,
        "top_p": request.top_p,
        "max_tokens": request.max_tokens,
        **request.extra_params,
    }
    # 深度思考：Ollama 用 think，OpenAI 兼容端点用 reasoning_effort。
    # 两个都发（后端会忽略不认识的参数）。
    if request.deep_thinking:
        payload["think"] = True
        if request.thinking_effort:
            payload["reasoning_effort"] = request.thinking_effort
    elif _is_local_endpoint(request.base_url):
        payload["reasoning_effort"] = "none"  # 见 _build_payload 的说明
    # 工具（联网搜索）
    if request.tools:
        payload["tools"] = request.tools

    full_text_parts: list[str] = []

    timeout = httpx.Timeout(
        connect=options.connect_timeout,
        read=options.first_byte_timeout,
        write=options.connect_timeout,
        pool=options.connect_timeout,
    )

    # 占用模型（本地模型同一时刻只跑一个任务；聊天与实时语音共用这条链路）
    lease = _acquire_model_usage(request, "chat", options.first_byte_timeout)
    try:
        # 本地/内网地址直连（不走系统代理），其余尊重代理设置；
        # 复用缓存的 SSL 上下文——每次新建 httpx.Client 默认要现建 SSL 上下文
        # （Windows 上加载系统证书库约 1.8 秒），发一条消息不该等这么久。
        with httpx.Client(
            timeout=timeout,
            trust_env=not should_bypass_proxy(request.base_url),
            verify=cached_ssl_context(),
        ) as client:
            req = client.build_request(
                "POST", _endpoint(request.base_url), headers=headers, json=payload
            )
            response = client.send(req, stream=True)

            if response.status_code >= 400:
                body = _safe_read_body(response)
                raise StreamError(
                    _status_message(response.status_code, body),
                    status_code=response.status_code,
                )

            cancel_watcher: threading.Thread | None = None
            if isinstance(cancel_check, threading.Event):
                cancel_watcher = threading.Thread(
                    target=_watch_cancel,
                    args=(cancel_check, response),
                    daemon=True,
                    name="chat-cancel-watcher",
                )
                cancel_watcher.start()

            try:
                thinking = ThinkingFilter()
                accumulator = ToolCallAccumulator()
                # 重复保护：正文与思考各一个检测器（两边都会"复读"）
                content_guard = RepetitionGuard() if options.anti_repeat else None
                thought_guard = RepetitionGuard() if options.anti_repeat else None
                thought_parts: list[str] = []
                thinking_started: float | None = None
                content_started = False

                def _feed_thought(piece: str) -> None:
                    """思考内容的统一入口：展示、复读检测、思考时长上限。"""
                    nonlocal thinking_started
                    if not piece:
                        return
                    thought_parts.append(piece)
                    if thinking_started is None:
                        thinking_started = time.monotonic()
                    if on_thinking is not None:
                        on_thinking(piece)
                    if thought_guard is not None:
                        loop_at = thought_guard.feed(piece)
                        if loop_at is not None:
                            raise StreamDegeneration(
                                "模型的思考过程出现重复，已中止并改为直接作答。",
                                text="".join(full_text_parts),
                                thinking="".join(thought_parts)[:loop_at],
                                reason="repeat_thinking",
                            )
                    # 只想了没答：思考阶段超过上限就中止（上层会关掉推理重试）
                    if not content_started and options.thinking_timeout:
                        elapsed = time.monotonic() - thinking_started
                        if elapsed > float(options.thinking_timeout):
                            raise StreamDegeneration(
                                "思考时间超过上限，已中止并改为直接作答。",
                                text="".join(full_text_parts),
                                thinking="".join(thought_parts),
                                reason="thinking_timeout",
                            )

                for line in response.iter_lines():
                    if _is_cancelled(cancel_check):
                        raise StreamCancelled()

                    if options.total_timeout is not None:
                        if time.monotonic() - started > options.total_timeout:
                            raise StreamError("生成超时：模型响应总时长超过上限。")

                    parsed = _parse_sse_delta(line)
                    if parsed is None:
                        continue
                    # 推理过程（深度思考）：单独走 on_thinking，不混进正文
                    if parsed.reasoning:
                        _feed_thought(parsed.reasoning)
                        continue
                    # 工具调用分片：拼起来，最后交给上层执行
                    if parsed.tool_calls:
                        accumulator.add_delta(parsed.tool_calls)
                        continue
                    if not parsed.content:
                        continue
                    delta = parsed.content
                    if on_thinking is None:
                        # 推理模型把思考块写进正文 → 挡在正文之外（旧行为）
                        delta = thinking.feed(delta)
                    else:
                        # 深度思考模式：思考内容单独收集，正文照常显示
                        content, thought = thinking.feed_split(delta)
                        if thought:
                            _feed_thought(thought)
                        delta = content
                    if not delta:
                        continue
                    content_started = True
                    full_text_parts.append(delta)
                    if content_guard is not None:
                        loop_at = content_guard.feed(delta)
                        if loop_at is not None:
                            raise StreamDegeneration(
                                "模型的回复出现重复，已自动截断重复内容。",
                                text="".join(full_text_parts)[:loop_at],
                                thinking="".join(thought_parts),
                                reason="repeat",
                            )
                    on_chunk(delta)
                if accumulator.calls():
                    tool_calls = accumulator.calls()
                    if outcome is not None:
                        outcome.tool_calls = tool_calls
            except httpx.ReadTimeout:
                raise StreamError(
                    "响应超时：服务器长时间未返回数据（读取超时）。"
                )
            except Exception:
                # 连接被取消监视线程关闭 → 底层传输错误：若已取消则收敛为取消
                if _is_cancelled(cancel_check):
                    raise StreamCancelled()
                raise
            finally:
                response.close()

    except (StreamCancelled, StreamError):
        raise
    except httpx.ReadTimeout:
        raise StreamError(
            "响应超时：服务器在规定时间内未返回内容（首字节超时）。"
            "本地模型服务首次请求需要加载权重，可能较慢——"
            "可在「设置 → 聊天」里调大「首字节超时」。"
        )
    except httpx.ConnectTimeout:
        raise  # 交给外层重试逻辑统一映射
    except (httpx.TimeoutException, httpx.TransportError):
        raise  # 交给外层重试逻辑统一映射
    except json.JSONDecodeError as exc:
        raise StreamError(f"响应格式错误：无法解析服务端返回的 JSON（{exc}）。")
    finally:
        _release_model_usage(lease)

    return "".join(full_text_parts)


def _parse_sse_line(line: str) -> str | None:
    """解析一行 SSE。返回 delta 内容；非数据行/心跳返回 None；[DONE] 返回 ""。

    服务端在流中途报错时会发 ``event: error`` + ``data: {"error": {...}}``。
    这种行**必须抛错**：否则流会"正常结束"却一个字都没有，
    用户看到的是一条空回复（外加一句"什么都干不了"），而不是错误原因。
    """
    line = line.strip()
    if not line or line.startswith(":"):
        return None
    if not line.startswith("data:"):
        return None
    data = line[len("data:"):].strip()
    if data == "[DONE]":
        return ""
    if not data:
        return None
    event = json.loads(data)
    error = event.get("error") if isinstance(event, dict) else None
    if error:
        message = ""
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("type") or "")
        else:
            message = str(error)
        raise StreamError(f"模型服务返回错误：{message[:300]}")
    choices = event.get("choices") or []
    if not choices:
        return None
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    return content or ""


@dataclass
class StreamDelta:
    """一条 SSE 里可能带的东西：正文 / 推理过程 / 工具调用分片。"""

    content: str = ""
    reasoning: str = ""
    tool_calls: list = field(default_factory=list)


def _parse_sse_delta(line: str) -> StreamDelta | None:
    """解析一行 SSE，返回正文 + 推理 + 工具调用分片。

    * ``delta.reasoning``（Ollama）／``delta.reasoning_content``（OpenAI 约定）
      是**独立的推理通道**；
    * ``delta.tool_calls`` 是工具调用的**分片**，要按 index 拼起来
      （见 :mod:`nexus_ai.services.chat.tools`）。

    行级错误（``event: error``）在这里抛 :class:`StreamError`——
    否则流会"正常结束"却一个字都没有。
    """
    line = line.strip()
    if not line or line.startswith(":"):
        return None
    if not line.startswith("data:"):
        return None
    data = line[len("data:"):].strip()
    if data == "[DONE]":
        return StreamDelta()
    if not data:
        return None
    event = json.loads(data)
    error = event.get("error") if isinstance(event, dict) else None
    if error:
        message = ""
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("type") or "")
        else:
            message = str(error)
        raise StreamError(f"模型服务返回错误：{message[:300]}")
    choices = event.get("choices") or []
    if not choices:
        # Ollama 原生 /api/chat：message 里直接带 thinking / tool_calls
        message = event.get("message") or {}
        native = StreamDelta()
        if isinstance(message, dict):
            native.reasoning = str(
                message.get("thinking") or message.get("reasoning") or ""
            )
            native.content = str(message.get("content") or "")
            native.tool_calls = list(message.get("tool_calls") or [])
        return native
    delta = choices[0].get("delta") or {}
    if not isinstance(delta, dict):
        return StreamDelta()
    reasoning = delta.get("reasoning")
    if reasoning is None:
        reasoning = delta.get("reasoning_content")
    return StreamDelta(
        content=str(delta.get("content") or ""),
        reasoning=str(reasoning or ""),
        tool_calls=list(delta.get("tool_calls") or []),
    )


def _safe_read_body(response: httpx.Response) -> str:
    """读取错误响应体。

    **流式响应必须先 ``read()``**：``client.send(..., stream=True)`` 之后
    ``response.text`` 会抛异常（内容还没读），旧实现吞掉异常返回空串——
    于是用户只看到干巴巴的"服务器内部错误（500）"，完全不知道服务端说了什么
    （例如 Ollama 的"image input is not supported"）。
    """
    try:
        if not response.is_closed:
            response.read()
    except Exception:  # pragma: no cover - 极端情况：body 不可读
        pass
    try:
        return response.text[:500]
    except Exception:  # pragma: no cover - 极端情况：body 不可读
        return ""


class ThinkingFilter:
    """把模型吐出来的**思考块**挡在正文之外。

    很多本地推理模型（Qwen3 / DeepSeek-R1 系 / 各类 "thinking" 蒸馏模型）
    会把思考过程直接写进正文::

        <think>Let me analyze what's being asked here: ...</think>
        你好呀，今天过得怎么样？

    直接显示给用户就是一坨英文思考草稿——看起来像程序坏了。
    这里把思考块吞掉，只放行正文。

    两种形态都要处理：

    * 成对的 ``<think>...</think>``；
    * **孤立的结束标签**（开标签在 ``reasoning_content`` 通道里，
      正文只剩 ``</analysis>``）——标签本身要丢掉，否则正文第一行就是
      一串乱码。

    实现是一个小状态机：标签可能被拆到两个 delta 里（``<thin`` + ``king>``），
    因此未判定完整的前缀要留在缓冲区里等下一段。
    """

    _OPEN_TAGS = (
        "<thinking>",
        "<think>",
        "<reasoning>",
        "<analysis>",
        "<details>",
    )
    _CLOSE_TAGS = (
        "</thinking>",
        "</think>",
        "</reasoning>",
        "</analysis>",
        "</details>",
    )

    def __init__(self) -> None:
        self._pending = ""
        self._suppressing = False

    def feed(self, text: str) -> str:
        """喂入一段增量，返回**应当显示给用户**的部分。"""
        content, _thinking = self.feed_split(text)
        return content

    def feed_split(self, text: str) -> tuple[str, str]:
        """喂入一段增量，返回 ``(正文, 思考内容)``。

        深度思考开启时用这个：思考内容不是丢掉，而是交给界面单独展示。
        """
        data = self._pending + text
        self._pending = ""
        out: list[str] = []
        thought: list[str] = []
        while data:
            if self._suppressing:
                found = self._find(data, self._CLOSE_TAGS)
                if found is None:
                    # 可能是半个结束标签，留给下一段判断
                    self._pending = self._tail(data, self._CLOSE_TAGS)
                    thought.append(data[: len(data) - len(self._pending)])
                    break
                pos, tag = found
                # **只收思考块内部的内容**：这里必须截到结束标签为止。
                # 旧实现把"从开标签到本次分片末尾"整段塞进 thinking，
                # 于是 `思考</think>正文` 里的正文既进了思考气泡、又正常
                # 显示了一遍——用户看到的就是"同一段话重复两遍"。
                thought.append(data[:pos])
                data = data[pos + len(tag):]
                self._suppressing = False
                continue
            found = self._find(data, self._OPEN_TAGS + self._CLOSE_TAGS)
            if found is None:
                self._pending = self._tail(data, self._OPEN_TAGS + self._CLOSE_TAGS)
                out.append(data[: len(data) - len(self._pending)])
                break
            pos, tag = found
            if tag in self._CLOSE_TAGS:
                # 孤立结束标签：直接丢掉标签本身，继续正常显示正文
                data = data[pos + len(tag):]
                continue
            out.append(data[:pos])
            data = data[pos + len(tag):]
            self._suppressing = True
        return "".join(out), "".join(thought)

    @staticmethod
    def _find(data: str, tags: tuple[str, ...]) -> tuple[int, str] | None:
        best: tuple[int, str] | None = None
        for tag in tags:
            index = data.find(tag)
            if index >= 0 and (best is None or index < best[0]):
                best = (index, tag)
        return best

    @staticmethod
    def _tail(data: str, tags: tuple[str, ...]) -> str:
        """保留"可能是半个标签"的尾巴（最长匹配前缀）。"""
        keep = 0
        for tag in tags:
            for size in range(min(len(tag) - 1, len(data)), 0, -1):
                if data.endswith(tag[:size]):
                    keep = max(keep, size)
                    break
        return data[len(data) - keep:] if keep else ""


def _status_message(status_code: int, body: str) -> str:
    mapping = {
        401: "认证失败：API Key 无效或未授权（401）。",
        403: "访问被拒绝：无权访问该模型或资源（403）。",
        404: "接口不存在：请检查 Base URL 与模型 ID（404）。",
        429: "请求过于频繁：触发限流，请稍后再试（429）。",
        500: "服务器内部错误（500）。",
        502: "网关错误（502）：上游模型服务不可用。",
        503: "服务暂不可用（503）：请稍后再试。",
    }
    base = mapping.get(status_code, f"模型服务返回错误（HTTP {status_code}）。")
    lowered = (body or "").lower()
    # 多模态类错误给**可操作的**提示：换个支持视觉的模型即可
    if "image input is not supported" in lowered or "multimodal" in lowered:
        return (
            "当前模型不支持图片：请把角色的模型改成支持视觉的模型"
            "（例如 Ollama 的 qwen2.5vl / llava），或去掉图片只发文字。"
        )
    if "model not found" in lowered or "model \"\" not found" in lowered:
        return "模型不存在：请检查 Provider 里配置的模型 ID 是否与本地一致。"
    if body:
        snippet = body.strip().replace("\n", " ")[:200]
        base = f"{base} 响应片段：{snippet}"
    return base

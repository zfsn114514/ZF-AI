"""提示词拼装与上下文窗口管理（纯逻辑，无 I/O）。

设计要点
--------
* **人格由角色数据驱动**：引擎只接收 ``Character``（含 persona/greeting），
  在此拼装 system prompt，**绝不硬编码任何人格内容**。
* **上下文窗口管理**：history 超长时截断，始终保留 system 消息和最近 N 轮
  （一轮 = 一条 user + 一条 assistant）。
"""
from __future__ import annotations

from nexus_ai.core.models import ChatMessage, Character

from .attachments import attachment_data_url, normalise_attachments

# 默认保留的最近轮数（一轮 = user + assistant 两条消息）
DEFAULT_MAX_ROUNDS = 10
# 默认按字符数计的上下文预算（近似 token 的 2 倍）
DEFAULT_MAX_CHARS = 16000

ROLE_WEIGHTS = {"system": 0, "user": 1, "assistant": 2}


def build_system_prompt(
    character: Character | None,
    *,
    scene: str = "",
    extra_instructions: str = "",
) -> str:
    """根据角色数据拼装 system prompt。

    persona 为空时退化为一个中性最小提示，保证请求仍然可用。
    不注入任何与具体角色无关的硬编码人格。
    """
    sections: list[str] = []

    if character is not None:
        if character.name:
            sections.append(f"你扮演的角色是「{character.name}」。")
        if character.persona:
            sections.append(
                "【角色设定】\n"
                "你必须始终以该角色的身份、语气和习惯与用户对话，"
                "不要跳出角色，不要提及自己是 AI 模型。\n"
                f"{character.persona.strip()}"
            )
    else:
        sections.append("你是一个乐于助人的对话伙伴。")

    if scene:
        sections.append(f"【当前场景】\n{scene.strip()}")

    if extra_instructions:
        sections.append(f"【额外指令】\n{extra_instructions.strip()}")

    return "\n\n".join(sections)


def truncate_history(
    history: list[ChatMessage],
    *,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[ChatMessage]:
    """截断过长的 history：保留 system 消息与最近 N 轮。

    规则：
    1. 所有 ``system`` 消息无条件保留（不参与轮计数）。
    2. 其余消息按轮分组（user 开启新轮），从最近往前保留 ``max_rounds`` 轮。
    3. 若保留部分总字符超过 ``max_chars``，继续向前丢弃更早的轮，
       但至少保留最近一轮。
    4. 截断后保证首条非 system 消息是 user（避免以孤立 assistant 开头）。

    返回新列表，不修改入参。
    """
    system_msgs = [m for m in history if m.role == "system"]
    rest = [m for m in history if m.role != "system"]

    # 按轮分组：user 开启新轮
    rounds: list[list[ChatMessage]] = []
    for msg in rest:
        if msg.role == "user" or not rounds:
            rounds.append([msg])
        else:
            rounds[-1].append(msg)

    kept = rounds[-max_rounds:] if max_rounds > 0 else []

    # 字符预算裁剪（至少保留最近一轮）
    def _total(msgs: list[list[ChatMessage]]) -> int:
        return sum(len(m.content) for rnd in msgs for m in rnd)

    while len(kept) > 1 and _total(kept) > max_chars:
        kept = kept[1:]

    kept_msgs = [m for rnd in kept for m in rnd]

    # 保证对话以 user 开头
    while kept_msgs and kept_msgs[0].role != "user":
        kept_msgs = kept_msgs[1:]

    return system_msgs + kept_msgs


def _content_with_attachments(text: str, attachments: list | None) -> object:
    """把文字、文本文件和图片附件组装成 OpenAI 兼容的 content。

    * 没有附件 → 就是一个普通字符串（与之前的请求完全一致）；
    * 有附件 → `[{"type": "text"...}, {"type": "image_url"...}]`。

    只有含图片时才使用多模态 content parts；普通文本与文本文件保持纯字符串，
    兼容不支持视觉输入的模型。
    """
    items = normalise_attachments(attachments)
    if not items:
        return text
    parts: list[dict] = []
    text_chunks = [text.strip()] if text.strip() else []
    for attachment in items:
        if attachment.get("kind") == "text":
            text_chunks.append(
                f"[附件：{attachment.get('name', '文本文件')}]\n"
                f"{attachment.get('content', '')}\n[/附件]"
            )
        elif attachment.get("meme"):
            # 表情包只给文字说明，不把图片本身发给模型：文本模型看不懂
            # 图片会被直接报错，视觉模型也没必要反复吃同一张图。
            text_chunks.append(
                f"[表情包] {attachment.get('caption') or attachment.get('category') or '表情'}"
            )
    has_images = any(
        item.get("kind") == "image" and not item.get("meme") for item in items
    )
    if not has_images:
        return "\n\n".join(text_chunks) if text_chunks else text
    if text_chunks:
        parts.append({"type": "text", "text": "\n\n".join(text_chunks)})
    for attachment in items:
        data_url = attachment_data_url(attachment)
        if not data_url:
            continue
        parts.append({"type": "image_url", "image_url": {"url": data_url}})
    if not parts:
        return text
    return parts


def build_chat_payload_messages(
    character: Character | None,
    history: list[ChatMessage],
    text: str,
    *,
    scene: str = "",
    extra_instructions: str = "",
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    max_chars: int = DEFAULT_MAX_CHARS,
    system_content: str = "",
    attachments: list | None = None,
) -> list[dict]:
    """组装发送给 OpenAI 兼容接口的 messages 数组。

    **只发一条 system 消息**：人格 + 开场白 + 历史里的 system 段全部合并。
    多数 OpenAI 兼容后端（llama.cpp / LM Studio / Ollama / vLLM）的
    chat template 只处理一条 system，多条 system 会让模板渲染直接失败——
    服务端返回 500（``Engine protocol predict request returned 500``），
    表现就是"界面上一条字都出不来"。

    :param system_content: 已编译好的完整 System Prompt（V2 由
        :class:`~nexus_ai.services.chat.memory_context.ContextAssembler`
        产出，含人格 + 记忆 + 关系）。留空时退化为本模块的纯 persona prompt。
    """
    system_parts: list[str] = []

    system = system_content.strip() or build_system_prompt(
        character, scene=scene, extra_instructions=extra_instructions
    )
    if system:
        system_parts.append(system)

    if character is not None and character.greeting:
        system_parts.append(
            f"【开场白】你已经向用户说过：「{character.greeting.strip()}」"
            "（这句话只说过一次，后续回复不要再重复它，也不要每轮重新打招呼）"
        )

    messages: list[dict] = []
    history_list = list(truncate_history(history, max_rounds=max_rounds, max_chars=max_chars))
    # 历史里最后一条往往**就是本次要发的这条**（调用方把它一起传进来了），
    # 不去重的话模型会看到同一条用户消息两次——多烧 token，还会让模型
    # 误以为用户强调了两遍。
    if (
        history_list
        and text.strip()
        and history_list[-1].role == "user"
        and history_list[-1].content.strip() == text.strip()
    ):
        history_list = history_list[:-1]

    for msg in history_list:
        if msg.role == "system":
            # 历史里的 system 段同样并入唯一那条 system 消息
            if msg.content.strip():
                system_parts.append(msg.content.strip())
            continue
        if msg.role in ("user", "assistant") and msg.content.strip():
            messages.append(
                {
                    "role": msg.role,
                    "content": _content_with_attachments(
                        msg.content,
                        # 历史里的表情包图片不回传：既浪费上下文，也会让
                        # 不支持视觉的模型报错。用户自己发的表情仍带文字说明。
                        msg.attachments if msg.role == "user" else None,
                    ),
                }
            )

    if text.strip() or attachments:
        messages.append(
            {"role": "user", "content": _content_with_attachments(text, attachments)}
        )

    merged_system = "\n\n".join(system_parts)
    if merged_system:
        messages.insert(0, {"role": "system", "content": merged_system})
    return messages

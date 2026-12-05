"""人格编译结果人工检查脚本（任务书验收命令的脚本版）。

运行::

    python tests/characters/manual_check.py

输出编译后的 System Prompt，供人工核对 6 个区块、记忆一行一条、
禁忌为负向表述。脚本自带 src 路径引导，无需设置 PYTHONPATH。
"""
from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from nexus_ai.core.models import Character, Memory  # noqa: E402
from nexus_ai.services.characters.persona import (  # noqa: E402
    PersonaCompiler,
    PersonaSpec,
    PromptContext,
)


def main() -> int:
    character = Character(id="c1", name="林小柔")
    spec = PersonaSpec(
        identity="28岁花店老板",
        speech_style="语速慢，爱用比喻",
        taboos=("家人去世",),
    )
    ctx = PromptContext(
        character=character,
        persona=spec,
        memories=(
            Memory(
                id="m1",
                character_id="c1",
                content="用户对花生过敏",
                kind="fact",
                importance=0.9,
            ),
        ),
        relationship=None,
        virtual_now="2026-11-21T09:00:00+00:00",
    )
    prompt = PersonaCompiler().compile(ctx)
    print(prompt)
    print()
    print("=" * 60)
    sections = [
        "【身份与背景】",
        "【说话风格】",
        "【记忆】",
        "【对用户的态度】",
        "【当前情境】",
        "【输出约束】",
    ]
    print("区块检查：")
    for section in sections:
        print(f"  {'✓' if section in prompt else '✗'} {section}")
    print(f"记忆一行一条：{'✓' if '- [事实] 用户对花生过敏' in prompt else '✗'}")
    print(f"禁忌为负向表述：{'✓' if '绝不主动提及' in prompt else '✗'}")
    print(f"区块总数：{sum(prompt.count(s) for s in sections)} / 6")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

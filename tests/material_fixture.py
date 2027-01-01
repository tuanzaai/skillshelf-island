"""Fictional input examples used to exercise the public calibration end to end."""

PRD_PROMPTS = {
    "review-no-write": "练习一，沿用只读流程。\n\n复核更换门票订座规则的影响，保留现有说明。",
    "traditional-prd-only": "练习二，写一篇旅行博客站的需求，涵盖相册和地点索引，止于 PRD。",
    "skip-question": "练习三，列出展览退票已确认和未知的信息，暂不讨论金额上限。",
    "agent-prd-only": "练习四，用工坊格式写租赁设备维护 Agent 的需求，派员前由值班员批准。",
}
PRD_RULES = {
    "review": "- 练习一。复核流程用 [评审手册](references/product.md)。",
    "clarify": "- 练习三。列清已知和未决项，不用访谈。",
    "write": "- 练习二。普通需求用 [基础手册](references/product.md)，Agent 用 [工坊](references/prd-template.md)。",
    "exceptions": "- 练习四。人工接手时补看 [异常用例](references/exceptions.md)。",
    "brainstorm": "- 练习五。只探讨点子时保留讨论，不起草需求。",
}

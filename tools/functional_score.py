#!/usr/bin/env python3
"""基础功能 F 分：13 个 category 归并为 4 个大类，按通过率计分。

口径（2026-12-04 与姜老师确认的推荐方案）：

  F = 0.25 * 内存通过率
    + 0.25 * 文件系统通过率
    + 0.25 * 网络通过率
    + 0.25 * 接口兼容性通过率

  通过率 = 该类 result=pass 的用例数 / 该类用例总数。

F 数据来自阿里 rtos_func_v1（dataset functional_safety）。
原始 ES 只有 pass/fail，没有带宽、延迟、IOPS 实测值。
"""

from __future__ import annotations

from typing import Dict, Optional

GROUPS = {
    "memory": {
        "label": "内存",
        "categories": ["内存管理类"],
    },
    "filesystem": {
        "label": "文件系统",
        "categories": ["文件系统类", "标准 I/O 类"],
    },
    "network": {
        "label": "网络",
        "categories": ["网络类"],
    },
    "interface": {
        "label": "接口兼容性",
        "categories": [
            "信号类", "线程类", "消息队列类", "时间类", "信号量类",
            "数学与字符类", "字符串类", "进程与系统类", "终端控制类",
        ],
    },
}

GROUP_WEIGHTS = {key: 0.25 for key in GROUPS}


def _category_value(categories: Dict[str, dict], name: str, field: str) -> int:
    item = categories.get(name) or {}
    value = item.get(field)
    return int(value) if value is not None else 0


def compute_groups(functional: dict) -> Dict[str, dict]:
    """按 4 个大类汇总 total/pass/fail/pass_rate。"""
    categories = functional.get("categories") or {}
    groups = {}
    for key, spec in GROUPS.items():
        total = 0
        passed = 0
        for name in spec["categories"]:
            total += _category_value(categories, name, "total")
            passed += _category_value(categories, name, "pass")
        groups[key] = {
            "label": spec["label"],
            "total": total,
            "pass": passed,
            "fail": total - passed,
            "pass_rate": (passed / total) if total else None,
            "weight": GROUP_WEIGHTS[key],
        }
    return groups


def compute_f(functional: dict) -> Optional[float]:
    """返回 F 分；任一大类缺数据时返回 None。"""
    groups = compute_groups(functional)
    if any(g["pass_rate"] is None for g in groups.values()):
        return None
    return round(
        100.0 * sum(g["pass_rate"] * g["weight"] for g in groups.values()),
        4,
    )


def function_summary(functional: dict) -> dict:
    """给 scored sidecar / 展示用的 F 明细。"""
    groups = compute_groups(functional)
    f_score = compute_f(functional)
    return {
        "score": f_score,
        "source": "functional",
        "status": functional.get("status", "complete"),
        "note": functional.get("note", ""),
        "device": functional.get("device"),
        "history_id": functional.get("history_id"),
        "total": functional.get("total"),
        "pass": functional.get("pass"),
        "fail": functional.get("fail"),
        "overall_pass_rate": functional.get("overall_pass_rate"),
        "groups": groups,
        "categories": functional.get("categories", {}),
    }

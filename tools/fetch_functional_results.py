#!/usr/bin/env python3
"""从阿里 rtos_func_v1 拉取基础功能通过率，覆盖全部 SSOT 板卡。

规则（2026-12-04 姜老师确认）：
  - 每块板取文档数最多的一次 history（同数量取最大 history_id）。
  - 分母固定为 13 类的固定用例数，合计 1555。
  - ES 里缺的用例按 fail 计入。
  - 13 类归并为 4 个大类，按通过率算 F。
  - 没有 ES 数据的板卡也写一份 F=0 的结果，标记 missing。

用法：
  python3 tools/fetch_functional_results.py \
      --base-url http://192.168.137.101:30000 \
      --out docs/examples/final/functional/7load
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from functional_score import compute_f, compute_groups

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "http://192.168.137.101:30000"
DEFAULT_DATASET = "functional_safety"
REQUIRE_TOTAL = 1555

CATEGORY_TOTALS = {
    "信号类": 593,
    "线程类": 346,
    "消息队列类": 138,
    "时间类": 123,
    "内存管理类": 90,
    "信号量类": 79,
    "文件系统类": 46,
    "数学与字符类": 32,
    "字符串类": 28,
    "标准 I/O 类": 28,
    "网络类": 25,
    "进程与系统类": 17,
    "终端控制类": 10,
}

BOARD_MAP = [
    {"os_name": "SylixOS", "device": "192.168.137.203", "board": "翼辉-工控机",
     "ssot": "翼辉工控机", "board_model": "MIC-7700", "arch": "x86_64"},
    {"os_name": "SylixOS", "device": "192.168.137.207", "board": "翼辉-龙芯",
     "ssot": "翼辉_龙芯", "board_model": "LS2K1000LA", "arch": "loongarch64",
     "note": "ES arch=mips64/cpu=2K1000；暂按 LS2K1000LA 归口，待水中央确认"},
    {"os_name": "SylixOS", "device": "192.168.137.204", "board": "翼辉-飞腾",
     "ssot": "翼辉_飞腾", "board_model": "Phytium-Pi", "arch": "aarch64",
     "note": "ES 仅 1553 条，数据异常；缺失 2 条按 fail"},
    {"os_name": "SylixOS", "device": "192.168.137.201", "board": "翼辉-香橙派",
     "ssot": "翼辉_香橙派", "board_model": "Orange-Pi5", "arch": "aarch64",
     "note": "完整批待补；当前仅有 160 条/批，缺失按 fail"},
    {"os_name": "openEuler", "device": "192.168.137.113", "board": "欧拉-香橙派",
     "ssot": "openEuler_香橙派", "board_model": "Orange-Pi5", "arch": "aarch64",
     "note": "ES 1552 条，缺失 3 条按 fail"},
    {"os_name": "OneOS", "device": "192.168.137.211", "board": "OneOS-哪吒",
     "ssot": "OneOS_哪吒", "board_model": "DH-1", "arch": "riscv64",
     "note": "ES 1521 条，缺失 34 条按 fail"},
    {"os_name": "ReWorks", "device": "192.168.137.212", "board": "锐华-香橙派",
     "ssot": "锐华_香橙派_ReWorks_6_1_1_RK3588_8核_2400MHz_",
     "board_model": "Orange-Pi5", "arch": "aarch64",
     "note": "ES 1086 条，缺失 469 条按 fail"},
    {"os_name": "Intewell", "device": "192.168.137.60", "board": "东土-香橙派",
     "ssot": "东土_香橙派", "board_model": "Orange-Pi5", "arch": "aarch64",
     "note": "ES 1040 条，缺失 515 条按 fail"},

    {"os_name": "SylixOS", "device": None, "no_data": True, "board": "翼辉-哪吒",
     "ssot": "翼辉_哪吒", "board_model": "DH-1", "arch": "riscv64"},
    {"os_name": "Intewell", "device": None, "no_data": True, "board": "东土-工控机",
     "ssot": "东土_工控机", "board_model": "MIC-7700", "arch": "x86_64"},
    {"os_name": "Intewell", "device": None, "no_data": True, "board": "东土-飞腾",
     "ssot": "东土_飞腾", "board_model": "Phytium-Pi", "arch": "aarch64"},
    {"os_name": "ReWorks", "device": None, "no_data": True, "board": "锐华-飞腾",
     "ssot": "锐华_飞腾派_ReWorks_6_1_1_ARM_aarch64_4核_2000MHz_",
     "board_model": "Phytium-Pi", "arch": "aarch64"},
    {"os_name": "ReWorks", "device": None, "no_data": True, "board": "锐华-龙芯",
     "ssot": "锐华_龙芯派_ReWorks_6_1_1_LoongArch_2核_1000MHz_",
     "board_model": "LS2K1000LA", "arch": "loongarch64"},
    {"os_name": "OneOS", "device": None, "no_data": True, "board": "OneOS-飞腾",
     "ssot": "OneOS_飞腾", "board_model": "Phytium-Pi", "arch": "aarch64"},
    {"os_name": "OneOS", "device": None, "no_data": True, "board": "OneOS-香橙派",
     "ssot": "OneOS_香橙派", "board_model": "Orange-Pi5", "arch": "aarch64"},
    {"os_name": "OneOS", "device": None, "no_data": True, "board": "OneOS-龙芯",
     "ssot": "OneOS_龙芯", "board_model": "LS2K1000LA", "arch": "loongarch64"},
    {"os_name": "RT-Thread", "device": None, "no_data": True, "board": "RTT-飞腾",
     "ssot": "RTT_飞腾", "board_model": "Phytium-Pi", "arch": "aarch64"},
    {"os_name": "openEuler", "device": None, "no_data": True, "board": "欧拉-飞腾",
     "ssot": "openEuler_飞腾", "board_model": "Phytium-Pi", "arch": "aarch64"},
]


def load_dotenv():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def flatten_json(prefix, value, out):
    if value is None:
        return
    if isinstance(value, dict):
        for key, child in value.items():
            flatten_json(f"{prefix}.{key}" if prefix else str(key), child, out)
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            flatten_json(f"{prefix}[{index}]", child, out)
        return
    out[prefix] = "true" if value is True else "false" if value is False else str(value)


def build_string_to_sign(method, path, api_key, timestamp_ms, params):
    pieces = [f"apiKey={api_key}", f"timestamp={timestamp_ms}"]
    for key in sorted(params):
        pieces.append(f"{key}={params[key]}")
    return f"{method}\n{path}\n" + "&".join(pieces)


def generate_signature(method, path, params, api_key, secret_key, timestamp_ms):
    string_to_sign = build_string_to_sign(method, path, api_key, timestamp_ms, params)
    return hmac.new(
        secret_key.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class FunctionalClient:
    def __init__(self, base_url, dataset, api_key, secret_key, timeout=20):
        self.base_url = base_url.rstrip("/")
        self.dataset = dataset
        self.api_key = api_key
        self.secret_key = secret_key
        self.timeout = timeout
        self.path = f"/data/api/v1/{dataset}/search"

    def search(self, body):
        params = {}
        flatten_json("", body, params)
        ts = int(time.time() * 1000)
        signature = generate_signature(
            "POST", self.path, params, self.api_key, self.secret_key, ts
        )
        request = urllib.request.Request(
            self.base_url + self.path,
            data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
            headers={
                "X-API-Key": self.api_key,
                "X-Timestamp": str(ts),
                "X-Signature": signature,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {exc.code}: {body[:300]}") from exc

    @staticmethod
    def _must(os_name, device, history_id=None):
        must = [
            {"term": {"os_type.keyword": os_name}},
            {"term": {"device.keyword": device}},
        ]
        if history_id is not None:
            must.append({"term": {"history_id": history_id}})
        return {"bool": {"must": must}}

    def history_buckets(self, os_name, device):
        body = {
            "size": 0,
            "query": self._must(os_name, device),
            "aggs": {
                "hist": {
                    "terms": {
                        "field": "history_id",
                        "size": 50,
                        "order": {"_count": "desc"},
                    }
                }
            },
        }
        data = self.search(body)
        return data.get("aggregations", {}).get("hist", {}).get("buckets", [])

    def category_result_counts(self, os_name, device, history_id, category):
        body = {
            "size": 0,
            "query": {
                "bool": {
                    "must": [
                        {"term": {"os_type.keyword": os_name}},
                        {"term": {"device.keyword": device}},
                        {"term": {"history_id": history_id}},
                        {"term": {"category.keyword": category}},
                    ]
                }
            },
            "aggs": {"res": {"terms": {"field": "result.keyword", "size": 10}}},
        }
        data = self.search(body)
        return {
            bucket["key"]: bucket["doc_count"]
            for bucket in data.get("aggregations", {}).get("res", {}).get("buckets", [])
        }


def write_functional(out_dir, info, device, history_id, doc_count, pass_counts, status):
    categories = {}
    for category, total in CATEGORY_TOTALS.items():
        passed = int(pass_counts.get(category, 0))
        categories[category] = {
            "total": total,
            "pass": passed,
            "fail": total - passed,
        }
    total = sum(CATEGORY_TOTALS.values())
    passed = sum(item["pass"] for item in categories.values())
    functional = {
        "schema": "rtbench.functional.v1",
        "board": info["board"],
        "board_model": info["board_model"],
        "os_name": info["os_name"],
        "arch": info["arch"],
        "device": device,
        "history_id": history_id,
        "doc_count": doc_count,
        "status": status,
        "total": total,
        "pass": passed,
        "fail": total - passed,
        "overall_pass_rate": round(passed / total, 6) if total else None,
        "categories": categories,
        "source": "rtos_func_v1",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "note": info.get("note", ""),
    }
    functional["groups"] = compute_groups(functional)
    functional["f_score"] = compute_f(functional)
    (out_dir / f"{info['ssot']}.json").write_text(
        json.dumps(functional, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return functional


def main():
    ap = argparse.ArgumentParser(description="拉取 rtos_func_v1 基础功能通过率")
    ap.add_argument("--base-url", default=os.environ.get("RTBENCH_FUNCTIONAL_BASE_URL")
                    or os.environ.get("RTBENCH_DATA_PROCESS_BASE_URL")
                    or DEFAULT_BASE_URL)
    ap.add_argument("--dataset", default=DEFAULT_DATASET)
    ap.add_argument("--out", default=str(ROOT / "docs/examples/final/functional/7load"))
    ap.add_argument("--require-total", type=int, default=REQUIRE_TOTAL)
    ap.add_argument("--timeout", type=int, default=20)
    args = ap.parse_args()

    load_dotenv()
    api_key = os.environ.get("RTBENCH_DATA_PROCESS_API_KEY") or os.environ.get("RTBENCH_FLOW_API_KEY")
    secret_key = os.environ.get("RTBENCH_DATA_PROCESS_SECRET_KEY") or os.environ.get("RTBENCH_FLOW_SECRET_KEY")
    if not api_key or not secret_key:
        raise SystemExit("missing RTBENCH_DATA_PROCESS_API_KEY / RTBENCH_FLOW_API_KEY")

    client = FunctionalClient(args.base_url, args.dataset, api_key, secret_key, args.timeout)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    coverage = []

    for info in BOARD_MAP:
        entry = {
            "board": info["board"],
            "ssot": info["ssot"],
            "os_name": info["os_name"],
            "device": info.get("device"),
            "history_id": None,
            "doc_count": 0,
            "status": "missing",
            "note": info.get("note", ""),
        }
        if info.get("no_data"):
            functional = write_functional(out_dir, info, None, None, 0, {}, "missing")
            entry["f_score"] = functional["f_score"]
            coverage.append(entry)
            print(f"{info['board']}: no ES data -> F=0")
            continue

        os_name = info["os_name"]
        device = info["device"]
        try:
            histories = client.history_buckets(os_name, device)
            if not histories:
                functional = write_functional(out_dir, info, device, None, 0, {}, "missing")
                entry["f_score"] = functional["f_score"]
                coverage.append(entry)
                print(f"{info['board']}: no history -> F=0")
                continue

            chosen = max(histories, key=lambda h: (h["doc_count"], h["key"]))
            history_id = chosen["key"]
            doc_count = chosen["doc_count"]
            entry["history_id"] = history_id
            entry["doc_count"] = doc_count
            status = "complete" if doc_count >= args.require_total else "partial"
            entry["status"] = status

            pass_counts = {}
            for category in CATEGORY_TOTALS:
                counts = client.category_result_counts(os_name, device, history_id, category)
                pass_counts[category] = int(counts.get("pass", 0))

            functional = write_functional(
                out_dir, info, device, history_id, doc_count, pass_counts, status
            )
            entry["f_score"] = functional["f_score"]
            coverage.append(entry)
            print(
                f"{info['board']}: {status} history={history_id} "
                f"docs={doc_count} F={functional['f_score']}"
            )
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)[:300]
            coverage.append(entry)
            print(f"{info['board']}: ERROR {exc}")

    (out_dir / "coverage.json").write_text(
        json.dumps(coverage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"coverage -> {out_dir / 'coverage.json'}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""一条命令：SSOT → 算分 → 分数层 → 报告 + Excel。

用法：
  python3 tools/pipeline.py

默认就是 7 负载路径。需要覆盖时再显式传参：
  python3 tools/pipeline.py --version 7load \
      --ssot docs/examples/final/ssot/7load \
      --scored docs/examples/final/scored/7load \
      --out docs/examples/final/outputs/7load
"""

import argparse
import copy
import csv
import glob
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


conv = load("conv", "ssot_to_score_json.py")
scorer = load("scorer", "score_caculate.py")
reports = load("reports", "build_reports.py")
display = load("display", "build_display_workbook.py")
functional_score = load("functional_score", "functional_score.py")


def flat_scores(result):
    s = result["scores"]
    return {
        "base_rt": s["realtime"]["details"]["base_realtime"]["score"],
        "sched": s["realtime"]["details"]["schedulability"]["score"],
        "RT": s["realtime"]["score"],
        "T": s["workload"]["score"],
        "P": s["power"]["score"],
        "F": s["function"]["score"],
        "total": result["total_score"],
        "categories": {k: v["score"] for k, v in s["workload"]["details"].items()},
    }


def load_functional(directory):
    result = {}
    if not os.path.isdir(directory):
        return result
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        if path.endswith("coverage.json"):
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("f_score") is None:
            continue
        stem = os.path.splitext(os.path.basename(path))[0]
        result[stem] = data
    return result


def load_coverage(directory):
    path = os.path.join(directory, "coverage.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {item["ssot"]: item for item in data}


def _log_value(value):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def build_detail_section(board, os_name, result, scores, function_meta):
    lines = [f"===== {board} / {os_name} ====="]
    source = function_meta.get("source")
    if not function_meta.get("groups"):
        lines.append("F: 无 F 数据，本次不出总分")
        lines.append(
            f"RT={_log_value(scores.get('RT'))} T={_log_value(scores.get('T'))} "
            f"P={_log_value(scores.get('P'))} 总分=不出总分"
        )
        return "\n".join(lines)

    lines.append(f"F={_log_value(scores.get('F'))} source={source}")
    if function_meta.get("note"):
        lines.append(f"F 备注: {function_meta['note']}")
    groups = function_meta.get("groups") or {}
    for group_key in ("memory", "filesystem", "network", "interface"):
        group = groups.get(group_key) or {}
        rate = group.get("pass_rate")
        contribution = (
            round(rate * group.get("weight", 0.25) * 100, 4)
            if rate is not None else None
        )
        lines.append(
            f"[F/{group.get('label', group_key)}] total={_log_value(group.get('total'))} "
            f"pass={_log_value(group.get('pass'))} fail={_log_value(group.get('fail'))} "
            f"rate={f'{rate * 100:.2f}%' if rate is not None else '-'} "
            f"weight={_log_value(group.get('weight'))} contribution={_log_value(contribution)}"
        )

    details = (result.get("scores") or {})
    lines.append(
        f"RT: base_rt={_log_value(scores.get('base_rt'))} "
        f"sched={_log_value(scores.get('sched'))} RT={_log_value(scores.get('RT'))}"
    )
    rt_details = (details.get("realtime") or {}).get("details") or {}
    for sub, items in ((rt_details.get("base_realtime") or {}).get("items") or {}).items():
        for key, item in (items or {}).items():
            lines.append(
                f"[RT/{sub}] {key}: raw={_log_value(item.get('raw'))} "
                f"baseline={_log_value(item.get('baseline'))} R={_log_value(item.get('R'))} "
                f"S={_log_value(item.get('score'))} status={item.get('status')}"
            )
    sched = rt_details.get("schedulability") or {}
    lines.append(
        f"[RT/schedulability] average_mr={_log_value(sched.get('average_mr'))} "
        f"S={_log_value(sched.get('score'))}"
    )

    lines.append(f"T={_log_value(scores.get('T'))}")
    for category, info in ((details.get("workload") or {}).get("details") or {}).items():
        lines.append(f"[T/{category}] score={_log_value(info.get('score'))}")
        for key, item in (info.get("items") or {}).items():
            lines.append(
                f"  {key}: raw={_log_value(item.get('raw'))} "
                f"baseline={_log_value(item.get('baseline'))} R={_log_value(item.get('R'))} "
                f"S={_log_value(item.get('score'))} status={item.get('status')}"
            )

    lines.append(f"P={_log_value(scores.get('P'))}")
    for pf, items in ((details.get("power") or {}).get("details") or {}).items():
        for key, item in (items or {}).items():
            lines.append(
                f"[P/{pf}] {key}: raw={_log_value(item.get('raw'))} "
                f"baseline={_log_value(item.get('baseline'))} R={_log_value(item.get('R'))} "
                f"S={_log_value(item.get('score'))} status={item.get('status')}"
            )
    lines.append(f"总分={_log_value(scores.get('total'))}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="SSOT 算分与产物生成")
    ap.add_argument("--version", default="7load")
    ap.add_argument("--ssot", default="docs/examples/final/ssot/7load")
    ap.add_argument("--scored", default="docs/examples/final/scored/7load")
    ap.add_argument("--out", default="docs/examples/final/outputs/7load")
    ap.add_argument(
        "--functional",
        default=os.path.join(ROOT, "docs/examples/final/functional/7load"),
        help="基础功能通过率目录；存在 <ssot-stem>.json 时覆盖 F",
    )
    ap.add_argument("--baseline", default=os.path.join(ROOT, "docs/examples/final/baseline/LS2K1000LA_SylixOS.json"))
    ap.add_argument("--template", default=os.path.join(ROOT, "docs/examples/final/template/display_1103.xlsx"))
    args = ap.parse_args()

    log_lines = []

    def emit(message):
        print(message)
        log_lines.append(message)

    emit("RTOS-Bench 算分日志")
    emit(f"版本: {args.version}")
    emit(f"SSOT: {args.ssot}")
    emit(f"Scored: {args.scored}")
    emit(f"Output: {args.out}")
    functional_display = (
        os.path.relpath(args.functional, ROOT)
        if os.path.isabs(args.functional) else args.functional
    )
    emit(f"基础功能目录: {functional_display}")

    os.makedirs(args.scored, exist_ok=True)
    os.makedirs(os.path.join(args.out, "reports"), exist_ok=True)
    functional = load_functional(args.functional)
    coverage = load_coverage(args.functional)
    complete = sum(1 for item in functional.values() if item.get("status") == "complete")
    partial = sum(1 for item in functional.values() if item.get("status") == "partial")
    missing = sum(1 for item in functional.values() if item.get("status") == "missing")
    emit(f"[1/4] 加载基础功能 F 数据: complete={complete}, partial={partial}, missing={missing}")
    emit("基础功能口径: 4 大类各 0.25; 按 ES 用例通过率计算; 缺失用例按 fail")

    tmp = tempfile.mkdtemp(prefix="rtbench-score-")
    try:
        shutil.copy(args.baseline, os.path.join(tmp, "baseline.json"))
        sources = {}
        for path in sorted(glob.glob(os.path.join(args.ssot, "*.json"))):
            if path.endswith("index.json"):
                continue
            doc = json.load(open(path, encoding="utf-8"))
            converted = conv.convert(copy.deepcopy(doc))
            name = os.path.basename(path)
            json.dump(converted, open(os.path.join(tmp, name), "w", encoding="utf-8"), ensure_ascii=False)
            sources[name] = (doc, converted)

        conn = scorer.init_db(os.path.join(tmp, "scores.db"))
        scorer.ingest_json_files(os.path.join(tmp, "*.json"), conn)
        scorer.recompute_all_scores(conn)

        rows = []
        board_logs = []
        detail_sections = []
        for name, (doc, converted) in sources.items():
            env = converted["env"]
            result = scorer.export_results(env["board"], env["os_name"], env["cpu_type"], conn)
            scores = flat_scores(result)
            stem = os.path.splitext(name)[0]
            func = functional.get(stem)
            if func:
                f_score = float(func["f_score"])
                scores["F"] = f_score
                if all(scores.get(k) is not None for k in ("RT", "T", "P")):
                    scores["total"] = round(
                        0.2 * f_score
                        + 0.3 * scores["RT"]
                        + 0.4 * scores["T"]
                        + 0.1 * scores["P"],
                        4,
                    )
                else:
                    scores["total"] = None
                function_meta = functional_score.function_summary(func)
                status = func.get("status", "complete")
                if status == "complete":
                    function_meta["source"] = "functional"
                elif status == "partial":
                    function_meta["source"] = "functional_partial"
                else:
                    function_meta["source"] = "functional_missing"
            else:
                cov = coverage.get(stem, {})
                note = cov.get("note") or "无 F 数据，不出总分"
                scores["F"] = None
                scores["total"] = None
                function_meta = {
                    "score": None,
                    "source": "no_functional_data",
                    "note": note,
                }
            board_logs.append((
                doc["env"].get("board"),
                env["os_name"],
                scores,
                function_meta,
            ))
            detail_sections.append(build_detail_section(
                doc["env"].get("board"), env["os_name"], result, scores, function_meta
            ))
            sidecar = {
                "schema": "rtbench.scores.v1",
                "board": env["board"],
                "os_name": env["os_name"],
                "arch": env["cpu_type"],
                "source": f"ssot/{args.version}/{name}",
                "algorithm": {"curve": "saturation", "a": 0.25, "baseline": "LS2K1000LA/SylixOS"},
                "scores": scores,
                "function": function_meta,
            }
            sidecar_path = os.path.join(args.scored, name.replace(".json", ".scores.json"))
            json.dump(sidecar, open(sidecar_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

            blocks = reports.build_narrative(doc, scores, function_meta=function_meta)
            base = os.path.splitext(name)[0]
            open(os.path.join(args.out, "reports", base + ".md"), "w", encoding="utf-8").write(
                reports.blocks_to_markdown(blocks))
            reports.write_docx(blocks, os.path.join(args.out, "reports", base + ".docx"))

            c = scores["categories"]
            rows.append([doc["env"].get("board"), env["os_name"], env["cpu_type"],
                         scores["base_rt"], scores["sched"], scores["RT"],
                         c.get("realtime_control"), c.get("perception"),
                         c.get("communication"), c.get("monitoring"),
                         scores["T"], scores["P"], scores["F"], scores["total"]])

        def fmt(value):
            return "-" if value is None else f"{value:.2f}"

        emit("[2/4] 计算 RT/T/P/F 和总分:")
        for board, os_name, scores, function_meta in board_logs:
            note = f" | {function_meta['note']}" if function_meta.get("note") else ""
            emit(
                f"{board} / {os_name}: F={fmt(scores.get('F'))} "
                f"({function_meta.get('source')}) RT={fmt(scores.get('RT'))} "
                f"T={fmt(scores.get('T'))} P={fmt(scores.get('P'))} "
                f"总分={fmt(scores.get('total'))}{note}"
            )

        emit("[3/4] 生成报告、CSV、Excel:")
        csv_path = os.path.join(args.out, "scores.csv")
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["板卡", "OS", "架构", "基础实时", "调度", "RT", "实时控制", "感知",
                        "通信", "运维", "T", "P", "F", "总分"])
            w.writerows(rows)

        data = display.load_ssot(args.ssot)
        for func in functional.values():
            key = (
                display.board_type(func.get("board", "")),
                display.vendor(func.get("board", ""), func.get("os_name")),
            )
            if key in data:
                data[key]["functional"] = func
        wb = openpyxl.load_workbook(args.template)
        display.prepare_function_columns(wb["基准测试结果"])
        filled, skipped = display.fill_summary(wb["基准测试结果"], data)
        score_rows = display.fill_score_sheet(wb, args.scored)
        functional_rows = display.fill_functional_sheet(wb, args.scored)
        xlsx_path = os.path.join(args.out, f"display_{args.version}.xlsx")
        wb.save(xlsx_path)

        reverse = [n for n, (doc, _) in sources.items()
                   if doc.get("meta", {}).get("source") == "excel_reverse"]
        if reverse:
            print(f"warning: {len(reverse)} boards are excel_reverse: " + ", ".join(reverse))
        print(f"scored {len(rows)} boards -> {args.scored}")
        print(f"reports -> {os.path.join(args.out, 'reports')}")
        print(f"csv -> {csv_path}")
        print(f"excel -> {xlsx_path} (filled {filled}, skipped {skipped}, score rows {score_rows})")
        emit(f"[4/4] 输出完成: {xlsx_path}")
        score_log_path = os.path.join(args.out, "score.log")
        with open(score_log_path, "w", encoding="utf-8") as log_file:
            log_file.write(f"生成时间: {datetime.now().isoformat(timespec='seconds')}\n")
            log_file.write("\n".join(log_lines) + "\n")
            log_file.write("\n\n详细算分过程\n")
            log_file.write(
                "F 四类映射: 内存=内存管理类；文件系统=文件系统类+标准 I/O 类；"
                "网络=网络类；接口兼容性=其余 9 类\n"
            )
            log_file.write(
                "F = 0.25×内存通过率 + 0.25×文件系统通过率 + "
                "0.25×网络通过率 + 0.25×接口兼容性通过率\n"
            )
            log_file.write(
                "子项得分 S = 100×R/(0.25+R)；延迟类 R=基准/实测，"
                "带宽类 R=实测/基准，功耗类 R=基准/实测\n\n"
            )
            log_file.write("\n\n".join(detail_sections) + "\n")
        print(f"score log -> {score_log_path}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

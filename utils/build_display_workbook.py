#!/usr/bin/env python3
"""生成「基准测试数据-展示统计」工作簿。

以 1103 模板为样式基准，只更新汇总页的数据单元格，样式、合并单元格、
列宽、行高保持不变。

用法：
  python3 utils/build_display_workbook.py \
      --template docs/examples/display/template_1103.xlsx \
      --ssot docs/examples/final/ssot/7load \
      -o docs/examples/display/基准测试数据-展示统计.xlsx
"""

import argparse
import json
import os
import re

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BOARD_TYPES = ["工控机", "香橙派", "哪吒", "龙芯", "飞腾"]
VENDOR_PREFIX = [("翼辉", "翼辉"), ("东土", "东土"), ("锐华", "锐华"),
                 ("OneOS", "中移"), ("欧拉", "欧拉"), ("RTT", "RTT")]
CANON_BOARD = {"MIC-7700": "工控机", "Orange-Pi5": "香橙派", "DH-1": "哪吒",
               "LS2K1000LA": "龙芯", "Phytium-Pi": "飞腾",
               "Phytium Pi / E2000Q": "飞腾", "Orange Pi / RK3588": "香橙派"}
OS_VENDOR = {"SylixOS": "翼辉", "Intewell": "东土", "intewell": "东土",
             "ReWorks": "锐华", "rede": "锐华", "OneOS": "中移",
             "openEuler": "欧拉", "openEuler/Linux": "欧拉", "RT-Thread": "RTT"}

# (板卡类型, 厂商) -> 汇总页行号
ROW_MAP = {
    ("香橙派", "翼辉"): 7, ("香橙派", "东土"): 8, ("香橙派", "锐华"): 9, ("香橙派", "中移"): 10,
    ("飞腾", "翼辉"): 14, ("飞腾", "东土"): 15, ("飞腾", "锐华"): 16, ("飞腾", "中移"): 17,
    ("香橙派", "欧拉"): 11, ("飞腾", "欧拉"): 18,
    ("飞腾", "RTT"): 19,
    ("工控机", "翼辉"): 22, ("工控机", "东土"): 23,
    ("哪吒", "翼辉"): 26, ("哪吒", "中移"): 27,
    ("龙芯", "翼辉"): 29, ("龙芯", "锐华"): 30, ("龙芯", "中移"): 31,
}

WORKLOAD_COLS = {
    "pid": "J", "ekf": "K", "fast": "L", "icp": "M", "epnp": "N",
    "modbus": "O", "mqtt": "P", "ewma": "Q", "cusum": "R",
}
POWER_COLS = {"static": "V", "cpu": "W", "memory": "X", "file": "Y"}

SCORE_VENDORS = {
    "SylixOS": "翼辉", "Intewell": "东土", "intewell": "东土",
    "ReWorks": "锐华", "rede": "锐华", "OneOS": "中移物联",
    "RT-Thread": "RTT", "openEuler": "欧拉", "openEuler/Linux": "欧拉",
}
SCORE_HEADERS = ["厂商", "板卡", "板卡族", "基础实时", "调度", "RT得分",
                 "实时控制", "感知", "通信", "运维", "T得分", "P得分",
                 "F得分", "总分", "备注"]
SCORE_ROW_ORDER = [
    ("翼辉", "工控机"), ("翼辉", "香橙派"), ("翼辉", "哪吒"), ("翼辉", "龙芯"), ("翼辉", "飞腾"),
    ("东土", "工控机"), ("东土", "香橙派"), ("东土", "飞腾"),
    ("锐华", "香橙派"), ("锐华", "飞腾"), ("锐华", "龙芯"),
    ("中移物联", "飞腾"), ("中移物联", "香橙派"), ("中移物联", "哪吒"), ("中移物联", "龙芯"),
    ("RTT", "飞腾"),
    ("欧拉", "香橙派"), ("欧拉", "飞腾"),
]


def board_type(name):
    for key in BOARD_TYPES:
        if key in name:
            return key
    return CANON_BOARD.get(name)


def vendor(name, os_name=None):
    for prefix, label in VENDOR_PREFIX:
        if name.startswith(prefix):
            return label
    return OS_VENDOR.get(os_name)


def load_ssot(directory):
    data = {}
    for path in sorted(os.listdir(directory)):
        if not path.endswith(".json") or path == "index.json":
            continue
        with open(os.path.join(directory, path), encoding="utf-8") as f:
            doc = json.load(f)
        name = doc.get("env", {}).get("board", "")
        key = (board_type(name), vendor(name, doc.get("env", {}).get("os_name")))
        if key[0] and key[1]:
            data[key] = doc
    return data


def workload_ms(doc):
    out = {}
    for item in doc.get("modules", {}).get("typical-workload", {}).get("workloads", []):
        value = item.get("avg_time_ms")
        if value is None:
            value = item.get("exec_time_ms")
        out[item.get("name")] = value
    return out


def prepare_function_columns(ws):
    """把第一页基础功能区块从 6 项实测+POSIX 改成 4 大类。"""
    ws["C5"] = "内存"
    ws["D5"] = "文件系统"
    ws["E5"] = "网络"
    ws["F5"] = "接口兼容性"
    for col in ("C", "D", "E", "F"):
        ws[f"{col}6"] = "通过率"
    for col in ("G", "H", "I"):
        ws[f"{col}5"] = None
        ws[f"{col}6"] = None
    for name in ("F5:I5", "F6:I6"):
        for merged in list(ws.merged_cells.ranges):
            if str(merged) == name:
                ws.unmerge_cells(name)
    ws.merge_cells("F5:I5")
    ws.merge_cells("F6:I6")


def fill_summary(ws, data):
    filled = 0
    skipped = []
    for key, row in ROW_MAP.items():
        doc = data.get(key)
        if not doc:
            continue
        filled += 1
        rt = doc.get("modules", {}).get("test-realtime", {}).get("single_core", {})
        schedule = doc.get("modules", {}).get("test-schedule", {})
        power = {item.get("item"): item.get("energy_j")
                 for item in doc.get("power", {}).get("items", [])}

        loads = workload_ms(doc)
        for name, col in WORKLOAD_COLS.items():
            cell = ws[f"{col}{row}"]
            value = loads.get(name)
            cell.value = value if value is not None else "——"

        ws[f"S{row}"] = rt.get("context_switch", {}).get("avg_us")
        ws[f"T{row}"] = rt.get("interrupt", {}).get("avg_us")
        miss = schedule.get("summary", {}).get("average_miss_rate")
        ws[f"U{row}"] = None if miss is None else round(miss, 3)

        for item, col in POWER_COLS.items():
            ws[f"{col}{row}"] = power.get(item)

        func = doc.get("functional") or {}
        groups = func.get("groups") or {}
        for col, group_key in (
            ("C", "memory"), ("D", "filesystem"),
            ("E", "network"), ("F", "interface"),
        ):
            group = groups.get(group_key) or {}
            rate = group.get("pass_rate")
            if rate is not None:
                cell = ws[f"{col}{row}"]
                cell.value = rate
                cell.number_format = "0.00%"
    for key in data:
        if key not in ROW_MAP:
            skipped.append(f"{key[1]}-{key[0]}")
    return filled, skipped


def load_scores(directory):
    data = {}
    for path in sorted(os.listdir(directory)):
        if not path.endswith(".scores.json"):
            continue
        with open(os.path.join(directory, path), encoding="utf-8") as f:
            doc = json.load(f)
        key = (SCORE_VENDORS.get(doc.get("os_name")), board_type(doc.get("board", "")))
        if key[0] and key[1]:
            data[key] = doc
    return data


def score_board_label(vendor, family):
    prefix = "OneOS" if vendor == "中移物联" else vendor
    suffix = "飞腾派" if vendor == "RTT" and family == "飞腾" else family
    return f"{prefix}-{suffix}"


def fill_score_sheet(wb, scored_dir):
    data = load_scores(scored_dir)
    if "分数表" in wb.sheetnames:
        del wb["分数表"]
    ws = wb.create_sheet("分数表")

    header_fill = PatternFill("solid", fgColor="4472C4")
    header_font = Font(bold=True, color="FFFFFF")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    ws.append(SCORE_HEADERS)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
        cell.border = border
    ws.row_dimensions[1].height = 24

    keys = [key for key in SCORE_ROW_ORDER if key in data]
    keys.extend(sorted(key for key in data if key not in SCORE_ROW_ORDER))
    has_rtt = ("RTT", "飞腾") in data
    for key in keys:
        vendor, family = key
        scores = data[key].get("scores", {})
        cats = scores.get("categories", {})
        func = data[key].get("function") or {}
        remark_parts = []
        if has_rtt and family == "飞腾" and vendor != "RTT":
            remark_parts.append("含RTT族")
        if func.get("source") == "functional":
            remark_parts.append("F 新口径")
        elif func.get("source") == "functional_partial":
            remark_parts.append(func.get("note") or "F 部分缺失按 fail")
        elif func.get("source") == "functional_missing":
            remark_parts.append(func.get("note") or "F 缺失按 fail")
        elif func.get("source") == "no_functional_data":
            remark_parts.append(func.get("note") or "无 F 数据，不出总分")
        remark = "；".join(remark_parts) or None
        ws.append([
            vendor,
            score_board_label(vendor, family),
            family,
            scores.get("base_rt"),
            scores.get("sched"),
            scores.get("RT"),
            cats.get("realtime_control"),
            cats.get("perception"),
            cats.get("communication"),
            cats.get("monitoring"),
            scores.get("T"),
            scores.get("P"),
            scores.get("F"),
            scores.get("total"),
            remark,
        ])

    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(SCORE_HEADERS)):
        for cell in row:
            cell.border = border
            cell.alignment = center
        for cell in row[3:14]:
            cell.number_format = "0.##"

    for index, width in enumerate([12, 22, 10] + [12] * 11 + [12], 1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(SCORE_HEADERS))}{ws.max_row}"
    return len(keys)


FUNCTIONAL_HEADERS = ["板卡", "OS", "大类", "用例数", "pass", "fail",
                      "通过率", "权重", "F贡献", "备注"]
FUNCTIONAL_GROUP_ORDER = ["memory", "filesystem", "network", "interface"]


def fill_functional_sheet(wb, scored_dir):
    data = load_scores(scored_dir)
    if "基础功能" in wb.sheetnames:
        del wb["基础功能"]
    ws = wb.create_sheet("基础功能")

    header_fill = PatternFill("solid", fgColor="4472C4")
    header_font = Font(bold=True, color="FFFFFF")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    ws.append(FUNCTIONAL_HEADERS)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
        cell.border = border
    ws.row_dimensions[1].height = 24

    keys = [key for key in SCORE_ROW_ORDER if key in data]
    keys.extend(sorted(key for key in data if key not in SCORE_ROW_ORDER))
    complete = 0
    for key in keys:
        vendor, family = key
        doc = data[key]
        label = score_board_label(vendor, family)
        os_name = doc.get("os_name", "")
        func = doc.get("function") or {}
        if func.get("source") in ("functional", "functional_partial", "functional_missing"):
            complete += 1
            groups = func.get("groups") or {}
            status_note = func.get("note") or {
                "functional": "",
                "functional_partial": "ES 部分数据，缺失按 fail",
                "functional_missing": "ES 无数据，按 fail",
            }.get(func.get("source"), "")
            for group_key in FUNCTIONAL_GROUP_ORDER:
                group = groups.get(group_key) or {}
                rate = group.get("pass_rate")
                ws.append([
                    label,
                    os_name,
                    group.get("label", group_key),
                    group.get("total"),
                    group.get("pass"),
                    group.get("fail"),
                    f"{rate * 100:.2f}%" if rate is not None else "——",
                    group.get("weight"),
                    round(rate * group.get("weight", 0.25) * 100, 4)
                    if rate is not None else None,
                    status_note,
                ])
            ws.append([
                label, os_name, "F 合计",
                func.get("total"), func.get("pass"), func.get("fail"),
                "", 1.0, func.get("score"),
                f"history={func.get('history_id')}" if func.get("history_id") else status_note,
            ])
        else:
            ws.append([
                label, os_name, "无 F 数据", "", "", "", "", "",
                None, func.get("note") or "不出总分",
            ])

    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(FUNCTIONAL_HEADERS)):
        for cell in row:
            cell.border = border
            cell.alignment = center
        row[7].number_format = "0.##"
        row[8].number_format = "0.##"

    for index, width in enumerate([22, 14, 10, 10, 8, 8, 10, 8, 10, 28], 1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(FUNCTIONAL_HEADERS))}{ws.max_row}"
    return complete


def main():
    parser = argparse.ArgumentParser(description="生成展示统计工作簿")
    parser.add_argument("--template", required=True)
    parser.add_argument("--ssot", required=True)
    parser.add_argument("--scored", help="*.scores.json 目录；提供后追加“分数表”")
    parser.add_argument("-o", "--output", required=True)
    args = parser.parse_args()

    data = load_ssot(args.ssot)
    wb = openpyxl.load_workbook(args.template)
    prepare_function_columns(wb["基准测试结果"])
    filled, skipped = fill_summary(wb["基准测试结果"], data)
    score_rows = fill_score_sheet(wb, args.scored) if args.scored else 0
    wb.save(args.output)
    print(f"filled {filled} boards -> {args.output}")
    if args.scored:
        print(f"score sheet filled {score_rows} boards")
    if skipped:
        print("no row in template, skipped: " + ", ".join(skipped))


if __name__ == "__main__":
    main()

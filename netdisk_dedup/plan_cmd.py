import re
import json
from pathlib import Path
from typing import List, Optional
import click

from .models import FileStatus, ScanResult, Plan, PlanAction, UserDecision
from .scan_cmd import build_scan_cache_path, load_scan_results, load_scan_meta
from .utils import format_size, confirm_action, safe_print


def _extract_course_year(name: str, path: str) -> dict:
    info = {"course": None, "year": None}
    text = f"{name} {path}"
    year_m = re.search(r"(20\d{2})", text)
    if year_m:
        info["year"] = year_m.group(1)
    course_patterns = [
        r"(第[一二三四五六七八九十]+学期)",
        r"((?:高数|英语|计算机|数据结构|算法|操作系统|网络|数据库|线代|概率|物理|化学|数学|软件工程|人工智能|机器学习|深度学习|编译原理|离散数学)\w*)",
    ]
    for pat in course_patterns:
        m = re.search(pat, text)
        if m:
            info["course"] = m.group(1)
            break
    if not info["course"]:
        stem = Path(name).stem
        if len(stem) >= 2:
            info["course"] = stem
    return info


def _group_by_course_year(results: List[ScanResult]) -> dict:
    groups = {}
    for r in results:
        info = _extract_course_year(r.local_file.name, str(r.local_file.path))
        key = (info.get("course") or "未分类", info.get("year") or "未知年份")
        groups.setdefault(key, []).append(r)
    return groups


def _effective_cloud_path(r: ScanResult) -> str:
    if r.final_cloud_path:
        return r.final_cloud_path
    return r.target_cloud_path or ""


def build_upload_plan(results: List[ScanResult]) -> Plan:
    plan = Plan()
    for r in results:
        decision = r.user_decision
        if decision == UserDecision.SKIP:
            continue
        if decision == UserDecision.RENAME:
            plan.actions.append(PlanAction(
                action_type="UPLOAD_RENAME",
                description=f"改名上传 {r.local_file.name} ({format_size(r.local_file.size)})",
                local_path=str(r.local_file.path),
                cloud_path=_effective_cloud_path(r),
                reason=r.decision_note or "用户选择改名后上传",
            ))
        elif decision == UserDecision.OVERWRITE:
            plan.actions.append(PlanAction(
                action_type="UPLOAD_OVERWRITE",
                description=f"覆盖建议上传 {r.local_file.name} ({format_size(r.local_file.size)})",
                local_path=str(r.local_file.path),
                cloud_path=_effective_cloud_path(r),
                reason=r.decision_note or "用户选择覆盖网盘同名文件",
            ))
        elif decision == UserDecision.MANUAL:
            plan.actions.append(PlanAction(
                action_type="MANUAL_REVIEW",
                description=f"人工处理 {r.local_file.name} ({format_size(r.local_file.size)})",
                local_path=str(r.local_file.path),
                cloud_path=_effective_cloud_path(r),
                reason=r.decision_note or "用户标记需人工处理",
            ))
        elif decision == UserDecision.UPLOAD:
            plan.actions.append(PlanAction(
                action_type="UPLOAD",
                description=f"上传 {r.local_file.name} ({format_size(r.local_file.size)})",
                local_path=str(r.local_file.path),
                cloud_path=_effective_cloud_path(r),
                reason=r.decision_note or "用户确认上传",
            ))
        elif decision is None:
            if r.status == FileStatus.NEED_UPLOAD:
                plan.actions.append(PlanAction(
                    action_type="UPLOAD",
                    description=f"上传 {r.local_file.name} ({format_size(r.local_file.size)})",
                    local_path=str(r.local_file.path),
                    cloud_path=_effective_cloud_path(r),
                    reason="需要上传 (未人工决策)",
                ))
            elif r.status == FileStatus.NAME_CONFLICT:
                plan.actions.append(PlanAction(
                    action_type="UPLOAD_RENAME",
                    description=f"处理冲突并上传 {r.local_file.name} ({format_size(r.local_file.size)})",
                    local_path=str(r.local_file.path),
                    cloud_path=_effective_cloud_path(r),
                    reason=f"命名冲突 (网盘已有同名文件: {r.conflict_cloud.path if r.conflict_cloud else ''})",
                ))
    return plan


def build_delete_suggestions(results: List[ScanResult]) -> Plan:
    plan = Plan()
    for r in results:
        if r.status == FileStatus.INSTANT_UPLOAD and r.matched_cloud:
            if r.user_decision == UserDecision.SKIP or r.user_decision is None:
                plan.actions.append(PlanAction(
                    action_type="SUGGEST_DELETE",
                    description=f"建议删除本地 {r.local_file.name}",
                    local_path=str(r.local_file.path),
                    cloud_path=r.matched_cloud.path,
                    reason="网盘已存在完全相同的文件, 可释放本地空间",
                ))
        elif r.status == FileStatus.SUSPECTED_DUPLICATE and r.matched_cloud:
            if r.user_decision == UserDecision.SKIP or r.user_decision == UserDecision.MANUAL:
                plan.actions.append(PlanAction(
                    action_type="SUGGEST_REVIEW",
                    description=f"人工比对后决定是否删除 {r.local_file.name}",
                    local_path=str(r.local_file.path),
                    cloud_path=r.matched_cloud.path,
                    reason="疑似重复但需人工确认内容一致",
                ))
    return plan


def build_reorganize_plan(results: List[ScanResult]) -> Plan:
    groups = _group_by_course_year(results)
    plan = Plan()
    for (course, year), items in sorted(groups.items()):
        plan.actions.append(PlanAction(
            action_type="CATEGORY",
            description=f"--- {course} / {year} (共 {len(items)} 个文件) ---",
            reason="自动分类",
        ))
        for r in items:
            decision_tag = f"[{r.user_decision.value}]" if r.user_decision else f"[{r.status.value}]"
            plan.actions.append(PlanAction(
                action_type="MOVE_SUGGEST",
                description=f"  {decision_tag} {r.local_file.name}",
                local_path=str(r.local_file.path),
                cloud_path=_effective_cloud_path(r),
                reason=f"建议移动到: {year}/{course}/",
            ))
    return plan


def _save_script(plan: Plan, output_path: Path, fmt: str) -> None:
    if fmt == "sh":
        lines = ["#!/bin/bash", "# 生成的操作脚本 - 请仔细审查后再执行", "set -e", ""]
        for a in plan.actions:
            if a.action_type in ("UPLOAD", "UPLOAD_RENAME", "UPLOAD_OVERWRITE"):
                lines.append(f"# {a.description}")
                if a.cloud_path:
                    lines.append(f"# netdisk upload \"{a.local_path}\" \"{a.cloud_path}\"")
                else:
                    lines.append(f"# netdisk upload \"{a.local_path}\"")
                if a.action_type == "UPLOAD_OVERWRITE":
                    lines.append("#   注意: 该操作将覆盖网盘同名文件")
                if a.action_type == "UPLOAD_RENAME":
                    lines.append(f"#   注意: {a.reason}")
                lines.append("")
            elif a.action_type == "MANUAL_REVIEW":
                lines.append(f"# [人工处理] {a.description}")
                if a.cloud_path:
                    lines.append(f"#   建议路径: {a.cloud_path}")
                lines.append(f"#   原因: {a.reason}")
                lines.append("")
            elif a.action_type == "SUGGEST_DELETE":
                lines.append(f"# 建议删除: {a.description}")
                lines.append(f"# rm -v \"{a.local_path}\"  # 请确认后再删除!")
                lines.append("")
            elif a.action_type == "SUGGEST_REVIEW":
                lines.append(f"# {a.description}")
                lines.append(f"#   原因: {a.reason}")
                lines.append("")
            elif a.action_type == "MOVE_SUGGEST":
                lines.append(f"# {a.description}")
                lines.append(f"# {a.reason}")
                if a.cloud_path:
                    lines.append(f"#   网盘目标: {a.cloud_path}")
                lines.append("")
            else:
                lines.append(f"# {a.description}")
                if a.reason:
                    lines.append(f"#   原因: {a.reason}")
                lines.append("")
        output_path.write_text("\n".join(lines), encoding="utf-8")
    elif fmt == "bat":
        lines = ["@echo off", "REM 生成的操作脚本 - 请仔细审查后再执行", ""]
        for a in plan.actions:
            if a.action_type in ("UPLOAD", "UPLOAD_RENAME", "UPLOAD_OVERWRITE"):
                lines.append(f"REM {a.description}")
                if a.cloud_path:
                    lines.append(f"REM netdisk upload \"{a.local_path}\" \"{a.cloud_path}\"")
                else:
                    lines.append(f"REM netdisk upload \"{a.local_path}\"")
                if a.action_type == "UPLOAD_OVERWRITE":
                    lines.append("REM   注意: 该操作将覆盖网盘同名文件")
                if a.action_type == "UPLOAD_RENAME":
                    lines.append(f"REM   注意: {a.reason}")
                lines.append("")
            elif a.action_type == "MANUAL_REVIEW":
                lines.append(f"REM [人工处理] {a.description}")
                if a.cloud_path:
                    lines.append(f"REM   建议路径: {a.cloud_path}")
                lines.append(f"REM   原因: {a.reason}")
                lines.append("")
            elif a.action_type == "SUGGEST_DELETE":
                lines.append(f"REM 建议删除: {a.description}")
                lines.append(f"REM del \"{a.local_path}\"  REM 请确认后再删除!")
                lines.append("")
            elif a.action_type == "SUGGEST_REVIEW":
                lines.append(f"REM {a.description}")
                lines.append(f"REM   原因: {a.reason}")
                lines.append("")
            elif a.action_type == "MOVE_SUGGEST":
                lines.append(f"REM {a.description}")
                lines.append(f"REM {a.reason}")
                if a.cloud_path:
                    lines.append(f"REM   网盘目标: {a.cloud_path}")
                lines.append("")
            else:
                lines.append(f"REM {a.description}")
                if a.reason:
                    lines.append(f"REM   原因: {a.reason}")
                lines.append("")
        output_path.write_text("\n".join(lines), encoding="utf-8")
    elif fmt == "json":
        data = [
            {
                "action_type": a.action_type,
                "description": a.description,
                "local_path": a.local_path,
                "cloud_path": a.cloud_path,
                "reason": a.reason,
            }
            for a in plan.actions
        ]
        output_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        lines = []
        for a in plan.actions:
            lines.append(f"[{a.action_type}] {a.description}")
            if a.local_path:
                lines.append(f"  本地: {a.local_path}")
            if a.cloud_path:
                lines.append(f"  网盘: {a.cloud_path}")
            if a.reason:
                lines.append(f"  原因: {a.reason}")
            lines.append("")
        output_path.write_text("\n".join(lines), encoding="utf-8")


def _dry_run_plan(local_dir: Path, plan_type: str, output_path: Optional[Path], fmt: str, cache_path: Path) -> None:
    cache_exists = cache_path.exists()
    meta = load_scan_meta(cache_path) if cache_exists else {}
    target_dir = meta.get("target_cloud_dir", "")
    safe_print("")
    safe_print("========== 预演模式 (DRY-RUN) ==========", color="yellow")
    safe_print("  以下操作将被执行但不会落盘:", color="yellow")
    safe_print("")
    if cache_exists:
        safe_print(f"  [读取] 扫描缓存:   {cache_path}", color="blue")
    else:
        safe_print(f"  [读取] 扫描缓存:   {cache_path} (暂不存在, 执行前请先运行 scan)", color="red")
    if target_dir:
        safe_print(f"  [关联] 目标网盘:   {target_dir}", color="blue")
    safe_print(f"  [参数] 方案类型:   {plan_type}", color="blue")
    safe_print(f"  [参数] 输出格式:   {fmt}", color="blue")
    safe_print("")
    safe_print("  将生成的方案:", color="cyan")
    type_desc = {
        "upload": "待上传清单 (基于人工决策: 含改名/覆盖/跳过/上传, 仅含需处理文件)",
        "delete": "重复文件删除建议 (仅建议, 不自动删除)",
        "reorganize": "按课程/年份重新归类建议",
        "all": "全部三类方案",
    }
    safe_print(f"    {type_desc.get(plan_type, plan_type)}")
    if output_path:
        if plan_type == "all":
            for pname in ("upload", "delete", "reorganize"):
                op = Path(output_path)
                out = op.with_name(f"{op.stem}_{pname}{op.suffix if op.suffix else '.' + fmt}")
                safe_print(f"  [写入] {out}", color="green")
        else:
            safe_print(f"  [写入] {output_path}", color="green")
    else:
        if plan_type == "all":
            for pname in ("upload", "delete", "reorganize"):
                safe_print(f"  [写入] {Path.cwd() / f'plan_{pname}.{fmt}'}", color="green")
        else:
            safe_print(f"  [写入] {Path.cwd() / f'plan_{plan_type}.{fmt}'}", color="green")
    safe_print("")
    safe_print("  不会修改、删除或上传任何文件。", color="yellow")
    safe_print("==========================================", color="yellow")


@click.command()
@click.option("--local", "-l", "local_dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True, help="本地目录 (用于定位扫描缓存)")
@click.option("--type", "-t", "plan_type", type=click.Choice(["upload", "delete", "reorganize", "all"]), default="upload", show_default=True, help="方案类型")
@click.option("--output", "-o", "output_path", type=click.Path(path_type=Path), help="输出文件路径")
@click.option("--format", "-f", "fmt", type=click.Choice(["txt", "json", "sh", "bat"]), default="txt", show_default=True, help="输出格式")
@click.option("--yes", "-y", "assume_yes", is_flag=True, help="跳过交互确认")
@click.option("--dry-run", is_flag=True, help="预演模式: 只显示将生成的方案, 不落盘")
def plan(local_dir: Path, plan_type: str, output_path: Path, fmt: str, assume_yes: bool, dry_run: bool) -> None:
    """根据扫描结果生成操作方案 (上传/删除建议/重归类)"""
    cache_path = build_scan_cache_path(local_dir)

    if dry_run:
        _dry_run_plan(local_dir, plan_type, output_path, fmt, cache_path)
        return

    if not cache_path.exists():
        safe_print(f"未找到扫描缓存: {cache_path}", color="red")
        safe_print("请先执行 'netdisk-dedup scan' 命令。", color="yellow")
        return

    safe_print(f"加载扫描结果: {cache_path}", color="blue")
    results = load_scan_results(cache_path)
    meta = load_scan_meta(cache_path)
    target_dir = meta.get("target_cloud_dir", "")
    safe_print(f"共 {len(results)} 条记录")
    if target_dir:
        safe_print(f"目标网盘: {target_dir}", color="blue")

    plans = {}
    if plan_type in ("upload", "all"):
        plans["upload"] = build_upload_plan(results)
    if plan_type in ("delete", "all"):
        plans["delete"] = build_delete_suggestions(results)
    if plan_type in ("reorganize", "all"):
        plans["reorganize"] = build_reorganize_plan(results)

    for pname, p in plans.items():
        safe_print("")
        safe_print(f"========== 方案: {pname} ==========", color="cyan")
        if not p.actions:
            safe_print("  (无相关操作)", color="yellow")
        for a in p.actions:
            safe_print(f"  [{a.action_type}] {a.description}")
            if a.cloud_path and a.action_type in ("UPLOAD", "UPLOAD_RENAME", "UPLOAD_OVERWRITE", "MANUAL_REVIEW", "MOVE_SUGGEST"):
                safe_print(f"    -> 网盘: {a.cloud_path}", color="blue")
            if a.reason and a.action_type != "CATEGORY":
                safe_print(f"    原因: {a.reason}", color="yellow")
        action_count = len([a for a in p.actions if a.action_type != "CATEGORY"])
        safe_print(f"  共 {action_count} 条操作")

    if not assume_yes:
        if not confirm_action("是否导出方案到文件?", default=True):
            safe_print("已取消。", color="yellow")
            return

    for pname, p in plans.items():
        if output_path is None:
            default_name = f"plan_{pname}.{fmt}"
            out = Path.cwd() / default_name
        else:
            op = Path(output_path)
            if len(plans) > 1:
                out = op.with_name(f"{op.stem}_{pname}{op.suffix if op.suffix else '.' + fmt}")
            else:
                out = op
                if out.suffix.lstrip(".") != fmt:
                    out = out.with_suffix("." + fmt)
        _save_script(p, out, fmt)
        safe_print(f"已导出 [{pname}] 到: {out}", color="green")

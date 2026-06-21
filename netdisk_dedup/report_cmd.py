import csv
import json
from pathlib import Path
from typing import List, Optional
from collections import defaultdict
import click

from .models import FileStatus, ScanResult
from .scan_cmd import build_scan_cache_path, load_scan_results, load_scan_meta, summarize
from .plan_cmd import _group_by_course_year, _effective_cloud_path
from .utils import format_size, confirm_action, safe_print


def _write_csv(path: Path, headers, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def _export_upload_list(results: List[ScanResult], out: Path, fmt: str) -> None:
    upload_items = [r for r in results if r.status in (FileStatus.NEED_UPLOAD, FileStatus.NAME_CONFLICT)]
    if not upload_items:
        safe_print("  没有需要上传的文件。", color="yellow")
        return
    rows = []
    for r in upload_items:
        rows.append([
            str(r.local_file.path),
            r.local_file.name,
            r.local_file.size,
            format_size(r.local_file.size),
            r.local_file.hash_sha256 or "",
            r.status.value,
            _effective_cloud_path(r),
            r.target_cloud_path or "",
            r.conflict_cloud.path if r.conflict_cloud else "",
            r.user_decision.value if r.user_decision else "",
            r.decision_note or "",
        ])
    headers = ["完整路径", "文件名", "字节数", "大小", "SHA256", "状态", "最终网盘路径", "原目标路径", "冲突网盘路径", "用户决策", "决策备注"]
    if fmt == "csv":
        _write_csv(out, headers, rows)
    else:
        data = [dict(zip(headers, row)) for row in rows]
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    safe_print(f"  导出 {len(rows)} 条待上传记录 -> {out}", color="green")


def _export_duplicates(results: List[ScanResult], out: Path, fmt: str) -> None:
    dup_items = [r for r in results if r.status in (FileStatus.INSTANT_UPLOAD, FileStatus.SUSPECTED_DUPLICATE)]
    if not dup_items:
        safe_print("  没有重复文件。", color="yellow")
        return
    rows = []
    for r in dup_items:
        rows.append([
            str(r.local_file.path),
            r.local_file.name,
            r.local_file.size,
            format_size(r.local_file.size),
            r.local_file.hash_sha256 or "",
            r.status.value,
            r.matched_cloud.path if r.matched_cloud else "",
            r.matched_cloud.size if r.matched_cloud else "",
            _effective_cloud_path(r),
        ])
    headers = ["本地路径", "文件名", "字节数", "大小", "SHA256", "状态", "匹配网盘路径", "网盘大小", "最终网盘路径"]
    if fmt == "csv":
        _write_csv(out, headers, rows)
    else:
        data = [dict(zip(headers, row)) for row in rows]
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    safe_print(f"  导出 {len(rows)} 条重复记录 -> {out}", color="green")


def _export_reorganized(results: List[ScanResult], out: Path, fmt: str) -> None:
    groups = _group_by_course_year(results)
    rows = []
    for (course, year), items in sorted(groups.items()):
        for r in items:
            rows.append([
                year,
                course,
                str(r.local_file.path),
                r.local_file.name,
                r.local_file.size,
                format_size(r.local_file.size),
                r.status.value,
                r.local_file.hash_sha256 or "",
                _effective_cloud_path(r),
                r.user_decision.value if r.user_decision else "",
            ])
    headers = ["年份", "课程/分类", "完整路径", "文件名", "字节数", "大小", "状态", "SHA256", "最终网盘路径", "用户决策"]
    if fmt == "csv":
        _write_csv(out, headers, rows)
    else:
        data = [dict(zip(headers, row)) for row in rows]
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    safe_print(f"  导出 {len(rows)} 条按课程/年份归类记录 -> {out}", color="green")


def _export_full(results: List[ScanResult], out: Path, fmt: str, target_dir: Optional[str] = None) -> None:
    s = summarize(results)
    rows = []
    for r in results:
        rows.append([
            str(r.local_file.path),
            r.local_file.name,
            r.local_file.size,
            format_size(r.local_file.size),
            r.local_file.hash_sha256 or "",
            r.local_file.hash_md5 or "",
            r.status.value,
            _effective_cloud_path(r),
            r.target_cloud_path or "",
            r.matched_cloud.path if r.matched_cloud else "",
            r.matched_cloud.hash_sha256 if r.matched_cloud else "",
            r.conflict_cloud.path if r.conflict_cloud else "",
            r.user_decision.value if r.user_decision else "",
            r.decision_note or "",
        ])
    headers = ["路径", "文件名", "字节数", "大小", "SHA256", "MD5", "状态", "最终网盘路径", "原目标路径", "匹配网盘路径", "匹配哈希", "冲突网盘路径", "用户决策", "决策备注"]
    summary = {
        "total_files": s.total_files,
        "total_size": s.total_size,
        "total_size_human": format_size(s.total_size),
        "target_cloud_dir": target_dir or "",
        "instant_upload": s.instant_upload,
        "suspected_duplicate": s.suspected_duplicate,
        "need_upload": s.need_upload,
        "name_conflict": s.name_conflict,
    }
    if fmt == "csv":
        _write_csv(out, headers, rows)
    else:
        data = {"summary": summary, "files": [dict(zip(headers, row)) for row in rows]}
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    safe_print(f"  导出完整报告 ({len(rows)} 条) -> {out}", color="green")


def _compute_group_stats(results: List[ScanResult], group_by: str) -> dict:
    groups = _group_by_course_year(results)
    stats = {}
    for (course, year), items in groups.items():
        key = f"{year}/{course}" if group_by == "course_year" else (course if group_by == "course" else year)
        bucket = stats.setdefault(key, {
            "可秒传": 0, "疑似重复": 0, "需要上传": 0, "命名冲突": 0,
            "总文件数": 0, "总大小": 0,
        })
        for r in items:
            bucket[r.status.value] += 1
            bucket["总文件数"] += 1
            bucket["总大小"] += r.local_file.size
    return stats


def _export_summary(results: List[ScanResult], out: Path, fmt: str, target_dir: Optional[str] = None) -> None:
    s = summarize(results)
    overall = {
        "可秒传": s.instant_upload,
        "疑似重复": s.suspected_duplicate,
        "需要上传": s.need_upload,
        "命名冲突": s.name_conflict,
    }
    by_course = _compute_group_stats(results, "course")
    by_year = _compute_group_stats(results, "year")

    if fmt == "md":
        lines = []
        lines.append("# 网盘查重整理汇总报告")
        lines.append("")
        lines.append(f"- **总文件数**: {s.total_files}")
        lines.append(f"- **总大小**: {format_size(s.total_size)}")
        if target_dir:
            lines.append(f"- **目标网盘目录**: `{target_dir}`")
        lines.append("")
        lines.append("## 整体情况")
        lines.append("")
        lines.append("| 状态 | 文件数 |")
        lines.append("|------|--------|")
        for name, count in overall.items():
            lines.append(f"| {name} | {count} |")
        lines.append("")
        lines.append("## 按年份统计")
        lines.append("")
        lines.append("| 年份 | 可秒传 | 疑似重复 | 需要上传 | 命名冲突 | 总计 | 总大小 |")
        lines.append("|------|--------|----------|----------|----------|------|--------|")
        for year in sorted(by_year.keys()):
            b = by_year[year]
            lines.append(f"| {year} | {b['可秒传']} | {b['疑似重复']} | {b['需要上传']} | {b['命名冲突']} | {b['总文件数']} | {format_size(b['总大小'])} |")
        lines.append("")
        lines.append("## 按课程统计")
        lines.append("")
        lines.append("| 课程 | 可秒传 | 疑似重复 | 需要上传 | 命名冲突 | 总计 | 总大小 |")
        lines.append("|------|--------|----------|----------|----------|------|--------|")
        for course in sorted(by_course.keys()):
            b = by_course[course]
            lines.append(f"| {course} | {b['可秒传']} | {b['疑似重复']} | {b['需要上传']} | {b['命名冲突']} | {b['总文件数']} | {format_size(b['总大小'])} |")
        lines.append("")
        lines.append("## 整理建议")
        lines.append("")
        if s.need_upload + s.name_conflict > 0:
            lines.append(f"- ⬆️ 共需处理 **{s.need_upload + s.name_conflict}** 个待上传/冲突文件")
        if s.instant_upload > 0:
            lines.append(f"- ✅ {s.instant_upload} 个文件可秒传，无需重复上传")
        if s.suspected_duplicate > 0:
            lines.append(f"- ⚠️ {s.suspected_duplicate} 个文件疑似重复，建议人工核对")
        if s.name_conflict > 0:
            lines.append(f"- ❗ {s.name_conflict} 个文件存在命名冲突，已在整理流程中标记处理方式")
        out.write_text("\n".join(lines), encoding="utf-8")
        safe_print(f"  导出 Markdown 汇总报告 -> {out}", color="green")
    elif fmt == "csv":
        rows = []
        for year in sorted(by_year.keys()):
            b = by_year[year]
            rows.append(["年份", year, b["可秒传"], b["疑似重复"], b["需要上传"], b["命名冲突"], b["总文件数"], format_size(b["总大小"])])
        for course in sorted(by_course.keys()):
            b = by_course[course]
            rows.append(["课程", course, b["可秒传"], b["疑似重复"], b["需要上传"], b["命名冲突"], b["总文件数"], format_size(b["总大小"])])
        _write_csv(out, ["分组类型", "分组名称", "可秒传", "疑似重复", "需要上传", "命名冲突", "总计", "总大小"], rows)
        safe_print(f"  导出 CSV 汇总报告 -> {out}", color="green")
    else:
        data = {
            "target_cloud_dir": target_dir or "",
            "overall": overall,
            "by_year": {y: {**d, "总大小_human": format_size(d["总大小"])} for y, d in by_year.items()},
            "by_course": {c: {**d, "总大小_human": format_size(d["总大小"])} for c, d in by_course.items()},
            "total_files": s.total_files,
            "total_size_human": format_size(s.total_size),
        }
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        safe_print(f"  导出 JSON 汇总报告 -> {out}", color="green")


def _dry_run_report(local_dir: Path, report_type: str, output_dir: Path, fmt: str, cache_path: Path) -> None:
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
    safe_print(f"  [参数] 报告类型:   {report_type}", color="blue")
    safe_print(f"  [参数] 导出格式:   {fmt}", color="blue")
    safe_print(f"  [参数] 输出目录:   {output_dir}", color="blue")
    safe_print("")
    safe_print("  将生成的报告:", color="cyan")
    type_desc = {
        "upload": "待上传清单 (仅需要上传和命名冲突的文件)",
        "duplicate": "重复文件清单 (可秒传 + 疑似重复)",
        "reorganize": "按课程/年份归类清单",
        "full": "完整报告 (含摘要和全部文件)",
        "summary": "社团汇总版 (按课程/年份统计 + Markdown 说明)",
        "all": "全部报告 (含汇总)",
    }
    safe_print(f"    {type_desc.get(report_type, report_type)}")
    all_types = ["upload", "duplicate", "reorganize", "full", "summary"] if report_type == "all" else [report_type]
    for name in all_types:
        if name == "summary" and fmt in ("csv", "json"):
            suffix = fmt
        elif name == "summary":
            suffix = "md"
        else:
            suffix = fmt if fmt != "md" else "csv"
        safe_print(f"  [写入] {output_dir / f'report_{name}.{suffix}'}", color="green")
    safe_print("")
    safe_print("  不会修改、删除或上传任何文件。", color="yellow")
    safe_print("==========================================", color="yellow")


@click.command()
@click.option("--local", "-l", "local_dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True, help="本地目录 (用于定位扫描缓存)")
@click.option("--type", "-t", "report_type", type=click.Choice(["upload", "duplicate", "reorganize", "full", "summary", "all"]), default="full", show_default=True, help="报告类型")
@click.option("--output-dir", "-o", "output_dir", type=click.Path(file_okay=False, path_type=Path), default=Path.cwd(), show_default=True, help="输出目录")
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json", "md"]), default="csv", show_default=True, help="导出格式 (summary 类型默认 md)")
@click.option("--yes", "-y", "assume_yes", is_flag=True, help="跳过交互确认")
@click.option("--dry-run", is_flag=True, help="预演模式: 只显示将生成的报告, 不落盘")
def report(local_dir: Path, report_type: str, output_dir: Path, fmt: str, assume_yes: bool, dry_run: bool) -> None:
    """导出各类报告 (待上传/重复/分类/完整/汇总)"""
    cache_path = build_scan_cache_path(local_dir)

    if dry_run:
        _dry_run_report(local_dir, report_type, output_dir, fmt, cache_path)
        return

    if not cache_path.exists():
        safe_print(f"未找到扫描缓存: {cache_path}", color="red")
        safe_print("请先执行 'netdisk-dedup scan' 命令。", color="yellow")
        return

    safe_print(f"加载扫描结果: {cache_path}", color="blue")
    results = load_scan_results(cache_path)
    meta = load_scan_meta(cache_path)
    target_dir = meta.get("target_cloud_dir", "")
    summary = summarize(results)
    safe_print(f"共 {len(results)} 条记录")
    if target_dir:
        safe_print(f"目标网盘: {target_dir}", color="blue")

    safe_print("")
    safe_print("========== 扫描摘要 ==========", color="cyan")
    safe_print(f"  总数:       {summary.total_files}")
    safe_print(f"  总大小:     {format_size(summary.total_size)}")
    if target_dir:
        safe_print(f"  目标网盘:   {target_dir}", color="blue")
    safe_print(f"  可秒传:     {summary.instant_upload}")
    safe_print(f"  疑似重复:   {summary.suspected_duplicate}", color="yellow")
    safe_print(f"  需要上传:   {summary.need_upload}", color="green")
    safe_print(f"  命名冲突:   {summary.name_conflict}", color="red")
    safe_print("================================", color="cyan")

    if not assume_yes:
        if not confirm_action(f"是否导出 {report_type} 报告?", default=True):
            safe_print("已取消。", color="yellow")
            return

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    def _exporter_for(name):
        if name == "upload":
            return lambda o: _export_upload_list(results, o, fmt if fmt != "md" else "csv")
        if name == "duplicate":
            return lambda o: _export_duplicates(results, o, fmt if fmt != "md" else "csv")
        if name == "reorganize":
            return lambda o: _export_reorganized(results, o, fmt if fmt != "md" else "csv")
        if name == "full":
            return lambda o: _export_full(results, o, fmt if fmt != "md" else "csv", target_dir)
        if name == "summary":
            return lambda o: _export_summary(results, o, fmt if fmt != "md" else "md", target_dir)

    if report_type == "all":
        for name in ("upload", "duplicate", "reorganize", "full", "summary"):
            suffix = fmt
            if name == "summary" and fmt == "md":
                suffix = "md"
            elif name == "summary":
                suffix = fmt if fmt in ("csv", "json") else "csv"
            elif fmt == "md":
                suffix = "csv"
            _exporter_for(name)(output_dir / f"report_{name}.{suffix}")
    else:
        name = report_type
        suffix = fmt
        if name == "summary":
            suffix = fmt if fmt in ("csv", "json", "md") else "md"
        elif fmt == "md":
            suffix = "csv"
        _exporter_for(name)(output_dir / f"report_{name}.{suffix}")

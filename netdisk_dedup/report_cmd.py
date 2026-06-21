import csv
import json
from pathlib import Path
from typing import List
import click
from tabulate import tabulate

from .models import FileStatus, ScanResult
from .scan_cmd import build_scan_cache_path, load_scan_results, summarize
from .plan_cmd import _group_by_course_year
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
            r.conflict_cloud.path if r.conflict_cloud else "",
        ])
    headers = ["完整路径", "文件名", "字节数", "大小", "SHA256", "状态", "冲突网盘路径"]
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
        ])
    headers = ["本地路径", "文件名", "字节数", "大小", "SHA256", "状态", "匹配网盘路径", "网盘大小"]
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
            ])
    headers = ["年份", "课程/分类", "完整路径", "文件名", "字节数", "大小", "状态", "SHA256"]
    if fmt == "csv":
        _write_csv(out, headers, rows)
    else:
        data = [dict(zip(headers, row)) for row in rows]
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    safe_print(f"  导出 {len(rows)} 条按课程/年份归类记录 -> {out}", color="green")


def _export_full(results: List[ScanResult], out: Path, fmt: str) -> None:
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
            r.matched_cloud.path if r.matched_cloud else "",
            r.matched_cloud.hash_sha256 if r.matched_cloud else "",
            r.conflict_cloud.path if r.conflict_cloud else "",
        ])
    headers = ["路径", "文件名", "字节数", "大小", "SHA256", "MD5", "状态", "匹配网盘路径", "匹配哈希", "冲突网盘路径"]
    summary = {
        "total_files": s.total_files,
        "total_size": s.total_size,
        "total_size_human": format_size(s.total_size),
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


@click.command()
@click.option("--local", "-l", "local_dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True, help="本地目录 (用于定位扫描缓存)")
@click.option("--type", "-t", "report_type", type=click.Choice(["upload", "duplicate", "reorganize", "full", "all"]), default="full", show_default=True, help="报告类型")
@click.option("--output-dir", "-o", "output_dir", type=click.Path(file_okay=False, path_type=Path), default=Path.cwd(), show_default=True, help="输出目录")
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json"]), default="csv", show_default=True, help="导出格式")
@click.option("--yes", "-y", "assume_yes", is_flag=True, help="跳过交互确认")
def report(local_dir: Path, report_type: str, output_dir: Path, fmt: str, assume_yes: bool) -> None:
    """导出各类报告 (待上传/重复/分类/完整)"""
    cache_path = build_scan_cache_path(local_dir)
    if not cache_path.exists():
        safe_print(f"未找到扫描缓存: {cache_path}", color="red")
        safe_print("请先执行 'netdisk-dedup scan' 命令。", color="yellow")
        return

    safe_print(f"加载扫描结果: {cache_path}", color="blue")
    results = load_scan_results(cache_path)
    summary = summarize(results)
    safe_print(f"共 {len(results)} 条记录")

    safe_print("")
    safe_print("========== 扫描摘要 ==========", color="cyan")
    safe_print(f"  总数:       {summary.total_files}")
    safe_print(f"  总大小:     {format_size(summary.total_size)}")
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

    exporters = {
        "upload": lambda o: _export_upload_list(results, o, fmt),
        "duplicate": lambda o: _export_duplicates(results, o, fmt),
        "reorganize": lambda o: _export_reorganized(results, o, fmt),
        "full": lambda o: _export_full(results, o, fmt),
    }

    if report_type == "all":
        for name, fn in exporters.items():
            fn(output_dir / f"report_{name}.{fmt}")
    else:
        exporters[report_type](output_dir / f"report_{report_type}.{fmt}")

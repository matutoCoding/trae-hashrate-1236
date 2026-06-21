import csv
import json
from pathlib import Path
from typing import List, Optional
import click

from .models import FileStatus, ScanResult
from .scan_cmd import build_scan_cache_path, load_scan_results, load_scan_meta, summarize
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
            r.target_cloud_path or "",
            r.conflict_cloud.path if r.conflict_cloud else "",
        ])
    headers = ["完整路径", "文件名", "字节数", "大小", "SHA256", "状态", "目标网盘路径", "冲突网盘路径"]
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
            r.target_cloud_path or "",
        ])
    headers = ["本地路径", "文件名", "字节数", "大小", "SHA256", "状态", "匹配网盘路径", "网盘大小", "目标网盘路径"]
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
                r.target_cloud_path or "",
            ])
    headers = ["年份", "课程/分类", "完整路径", "文件名", "字节数", "大小", "状态", "SHA256", "目标网盘路径"]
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
            r.target_cloud_path or "",
            r.matched_cloud.path if r.matched_cloud else "",
            r.matched_cloud.hash_sha256 if r.matched_cloud else "",
            r.conflict_cloud.path if r.conflict_cloud else "",
        ])
    headers = ["路径", "文件名", "字节数", "大小", "SHA256", "MD5", "状态", "目标网盘路径", "匹配网盘路径", "匹配哈希", "冲突网盘路径"]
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


def _dry_run_report(local_dir: Path, report_type: str, output_dir: Path, fmt: str, cache_path: Path) -> None:
    meta = load_scan_meta(cache_path) if cache_path.exists() else {}
    target_dir = meta.get("target_cloud_dir", "")
    safe_print("")
    safe_print("========== 预演模式 (DRY-RUN) ==========", color="yellow")
    safe_print("  以下操作将被执行但不会落盘:", color="yellow")
    safe_print("")
    safe_print(f"  [读取] 扫描缓存:   {cache_path}", color="blue")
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
        "all": "全部四类报告",
    }
    safe_print(f"    {type_desc.get(report_type, report_type)}")
    if report_type == "all":
        for name in ("upload", "duplicate", "reorganize", "full"):
            safe_print(f"  [写入] {output_dir / f'report_{name}.{fmt}'}", color="green")
    else:
        safe_print(f"  [写入] {output_dir / f'report_{report_type}.{fmt}'}", color="green")
    safe_print("")
    safe_print("  不会修改、删除或上传任何文件。", color="yellow")
    safe_print("==========================================", color="yellow")


@click.command()
@click.option("--local", "-l", "local_dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True, help="本地目录 (用于定位扫描缓存)")
@click.option("--type", "-t", "report_type", type=click.Choice(["upload", "duplicate", "reorganize", "full", "all"]), default="full", show_default=True, help="报告类型")
@click.option("--output-dir", "-o", "output_dir", type=click.Path(file_okay=False, path_type=Path), default=Path.cwd(), show_default=True, help="输出目录")
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json"]), default="csv", show_default=True, help="导出格式")
@click.option("--yes", "-y", "assume_yes", is_flag=True, help="跳过交互确认")
@click.option("--dry-run", is_flag=True, help="预演模式: 只显示将生成的报告, 不落盘")
def report(local_dir: Path, report_type: str, output_dir: Path, fmt: str, assume_yes: bool, dry_run: bool) -> None:
    """导出各类报告 (待上传/重复/分类/完整)"""
    cache_path = build_scan_cache_path(local_dir)
    if not cache_path.exists():
        safe_print(f"未找到扫描缓存: {cache_path}", color="red")
        safe_print("请先执行 'netdisk-dedup scan' 命令。", color="yellow")
        return

    if dry_run:
        _dry_run_report(local_dir, report_type, output_dir, fmt, cache_path)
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

    exporters = {
        "upload": lambda o: _export_upload_list(results, o, fmt),
        "duplicate": lambda o: _export_duplicates(results, o, fmt),
        "reorganize": lambda o: _export_reorganized(results, o, fmt),
        "full": lambda o: _export_full(results, o, fmt, target_dir),
    }

    if report_type == "all":
        for name, fn in exporters.items():
            fn(output_dir / f"report_{name}.{fmt}")
    else:
        exporters[report_type](output_dir / f"report_{report_type}.{fmt}")

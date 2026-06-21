import json
from pathlib import Path
from typing import List, Optional
import click
from tabulate import tabulate

from .models import FileStatus, ScanResult, ScanSummary
from .scanner import scan_local_files, compute_hashes
from .cloud import CloudIndex, match_all
from .utils import format_size, format_duration, estimate_time, confirm_action, safe_print


def build_scan_cache_path(local_dir: Path) -> Path:
    local_dir = Path(local_dir).resolve()
    safe_name = local_dir.name or "root"
    return Path.cwd() / f".dedup_scan_{safe_name}.json"


def _compute_target_path(local_dir: Path, file_path: Path, target_dir: str) -> str:
    try:
        rel = file_path.relative_to(local_dir)
    except ValueError:
        rel = Path(file_path.name)
    target = target_dir.rstrip("/") + "/" + str(rel).replace("\\", "/")
    return target


def save_scan_results(results: List[ScanResult], cache_path: Path, local_dir: Path, target_dir: Optional[str] = None) -> None:
    local_dir = Path(local_dir).resolve()
    meta = {
        "local_dir": str(local_dir),
        "target_cloud_dir": target_dir or "",
    }
    data = []
    for r in results:
        lf = r.local_file
        entry = {
            "local_path": str(lf.path),
            "name": lf.name,
            "size": lf.size,
            "hash_sha256": lf.hash_sha256,
            "hash_md5": lf.hash_md5,
            "status": r.status.name,
            "target_cloud_path": r.target_cloud_path or "",
        }
        if r.matched_cloud:
            entry["matched_cloud"] = {
                "path": r.matched_cloud.path,
                "name": r.matched_cloud.name,
                "size": r.matched_cloud.size,
                "hash_sha256": r.matched_cloud.hash_sha256,
            }
        if r.conflict_cloud:
            entry["conflict_cloud"] = {
                "path": r.conflict_cloud.path,
                "name": r.conflict_cloud.name,
                "size": r.conflict_cloud.size,
                "hash_sha256": r.conflict_cloud.hash_sha256,
            }
        data.append(entry)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "results": data}, f, ensure_ascii=False, indent=2)


def load_scan_results(cache_path: Path) -> List[ScanResult]:
    from .models import LocalFile, CloudRecord
    with open(cache_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, dict) and "results" in raw:
        data = raw["results"]
    else:
        data = raw
    results = []
    for item in data:
        lf = LocalFile(
            path=Path(item["local_path"]),
            size=item["size"],
            name=item["name"],
            hash_sha256=item.get("hash_sha256"),
            hash_md5=item.get("hash_md5"),
        )
        status = FileStatus[item["status"]]
        matched = None
        if "matched_cloud" in item:
            mc = item["matched_cloud"]
            matched = CloudRecord(path=mc["path"], name=mc["name"], size=mc["size"], hash_sha256=mc["hash_sha256"])
        conflict = None
        if "conflict_cloud" in item:
            cc = item["conflict_cloud"]
            conflict = CloudRecord(path=cc["path"], name=cc["name"], size=cc["size"], hash_sha256=cc["hash_sha256"])
        target_cp = item.get("target_cloud_path") or None
        results.append(ScanResult(local_file=lf, status=status, matched_cloud=matched, conflict_cloud=conflict, target_cloud_path=target_cp))
    return results


def load_scan_meta(cache_path: Path) -> dict:
    with open(cache_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, dict) and "meta" in raw:
        return raw["meta"]
    return {}


def summarize(results: List[ScanResult]) -> ScanSummary:
    s = ScanSummary()
    for r in results:
        s.total_files += 1
        s.total_size += r.local_file.size
        if r.status == FileStatus.INSTANT_UPLOAD:
            s.instant_upload += 1
        elif r.status == FileStatus.SUSPECTED_DUPLICATE:
            s.suspected_duplicate += 1
        elif r.status == FileStatus.NEED_UPLOAD:
            s.need_upload += 1
        elif r.status == FileStatus.NAME_CONFLICT:
            s.name_conflict += 1
    return s


def _print_summary(s: ScanSummary, est_seconds: float = 0.0, target_dir: Optional[str] = None) -> None:
    safe_print("")
    safe_print("========== 扫描摘要 ==========", color="cyan")
    safe_print(f"  文件总数:   {s.total_files}")
    safe_print(f"  总大小:     {format_size(s.total_size)}")
    safe_print(f"  预计耗时:   {format_duration(est_seconds)}")
    if target_dir:
        safe_print(f"  目标网盘:   {target_dir}", color="blue")
    safe_print(f"  可秒传:     {s.instant_upload}")
    safe_print(f"  疑似重复:   {s.suspected_duplicate}", color="yellow")
    safe_print(f"  需要上传:   {s.need_upload}", color="green")
    safe_print(f"  命名冲突:   {s.name_conflict}", color="red")
    safe_print("================================", color="cyan")
    safe_print("")


def _print_table(results: List[ScanResult], local_dir: Path) -> None:
    local_dir = Path(local_dir).resolve()
    rows = []
    for idx, r in enumerate(results, 1):
        try:
            rel = r.local_file.path.relative_to(local_dir)
        except ValueError:
            rel = r.local_file.path.name
        extra = ""
        if r.matched_cloud:
            extra = f"匹配: {r.matched_cloud.path}"
        if r.conflict_cloud:
            if extra:
                extra += " | "
            extra += f"同名: {r.conflict_cloud.path}"
        target = r.target_cloud_path or ""
        rows.append([
            idx,
            str(rel),
            format_size(r.local_file.size),
            r.status.value,
            target,
            extra,
        ])
    headers = ["#", "文件", "大小", "状态", "目标网盘路径", "备注"]
    table = tabulate(rows, headers=headers, tablefmt="simple", showindex=False)
    safe_print(table)
    safe_print("")


def _dry_run_scan(local_dir: Path, cloud_index_path: Path, target_dir: Optional[str], speed: float) -> None:
    safe_print("")
    safe_print("========== 预演模式 (DRY-RUN) ==========", color="yellow")
    safe_print("  以下操作将被执行但不会落盘:", color="yellow")
    safe_print("")
    safe_print(f"  [读取] 本地目录:     {local_dir}", color="blue")
    safe_print(f"  [读取] 网盘索引:     {cloud_index_path}", color="blue")
    if target_dir:
        safe_print(f"  [关联] 目标网盘目录: {target_dir}", color="blue")
    else:
        safe_print(f"  [关联] 目标网盘目录: (未指定)", color="yellow")
    safe_print(f"  [参数] 哈希速度:     {speed} MB/s", color="blue")
    cache_path = build_scan_cache_path(local_dir)
    safe_print(f"  [写入] 扫描缓存:     {cache_path}", color="green")
    safe_print("")
    safe_print("  扫描流程:", color="cyan")
    safe_print("    1. 遍历本地目录所有文件")
    safe_print("    2. 加载网盘索引记录")
    safe_print("    3. 计算每个文件的 SHA256 + MD5 哈希")
    safe_print("    4. 比对哈希与文件名, 输出查重表格")
    safe_print(f"    5. 保存扫描结果缓存到 {cache_path.name}")
    safe_print("")
    safe_print("  不会修改、删除或上传任何文件。", color="yellow")
    safe_print("==========================================", color="yellow")


@click.command()
@click.option("--local", "-l", "local_dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True, help="本地待扫描目录")
@click.option("--cloud-index", "-c", "cloud_index_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True, help="网盘文件索引 (JSON 或 CSV)")
@click.option("--target", "-t", "target_dir", type=str, default=None, help="目标网盘目录路径 (如 /社团资料/2024春季)")
@click.option("--speed", type=float, default=150.0, help="预估哈希计算速度 (MB/s), 默认 150; 填 0 或负数则不估算耗时")
@click.option("--no-progress", is_flag=True, help="关闭进度条")
@click.option("--yes", "-y", "assume_yes", is_flag=True, help="跳过交互确认")
@click.option("--dry-run", is_flag=True, help="预演模式: 只显示将执行的操作, 不实际计算和落盘")
def scan(local_dir: Path, cloud_index_path: Path, target_dir: Optional[str], speed: float, no_progress: bool, assume_yes: bool, dry_run: bool) -> None:
    """扫描本地目录并与网盘索引比对查重"""
    show_progress = not no_progress
    local_dir = Path(local_dir).resolve()
    cache_path = build_scan_cache_path(local_dir)

    if dry_run:
        _dry_run_scan(local_dir, cloud_index_path, target_dir, speed)
        return

    safe_print(f"本地目录:    {local_dir}", color="blue")
    safe_print(f"网盘索引:    {cloud_index_path}", color="blue")
    if target_dir:
        safe_print(f"目标网盘:    {target_dir}", color="blue")

    safe_print("\n[步骤 1/4] 扫描本地文件...", color="cyan")
    local_files = scan_local_files(local_dir, show_progress=show_progress)
    total_size = sum(f.size for f in local_files)
    est = estimate_time(total_size, speed_mbps=speed)
    safe_print(f"  发现 {len(local_files)} 个文件, 总大小 {format_size(total_size)}, 预计耗时约 {format_duration(est)}")

    if len(local_files) == 0:
        safe_print("  没有文件可扫描。", color="yellow")
        return

    if not assume_yes:
        if not confirm_action("是否继续计算哈希指纹并比对?", default=True):
            safe_print("已取消。", color="yellow")
            return

    safe_print("\n[步骤 2/4] 加载网盘索引...", color="cyan")
    index = CloudIndex()
    index.load(cloud_index_path)
    safe_print(f"  已加载 {len(index.records)} 条网盘记录")

    safe_print("\n[步骤 3/4] 计算哈希指纹...", color="cyan")
    compute_hashes(local_files, show_progress=show_progress)

    safe_print("\n[步骤 4/4] 比对查重...", color="cyan")
    results = match_all(local_files, index)

    if target_dir:
        for r in results:
            r.target_cloud_path = _compute_target_path(local_dir, r.local_file.path, target_dir)

    summary = summarize(results)
    _print_summary(summary, est_seconds=est, target_dir=target_dir)
    _print_table(results, local_dir)

    if not assume_yes:
        if confirm_action(f"是否保存扫描结果到 {cache_path.name}?", default=True):
            save_scan_results(results, cache_path, local_dir, target_dir)
            safe_print(f"已保存: {cache_path}", color="green")
    else:
        save_scan_results(results, cache_path, local_dir, target_dir)
        safe_print(f"已保存: {cache_path}", color="green")

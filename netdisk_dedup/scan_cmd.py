import json
from pathlib import Path
from typing import List, Optional
import click
from tabulate import tabulate

from .models import FileStatus, ScanResult, ScanSummary, UserDecision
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


def _decision_from_str(s: Optional[str]) -> Optional[UserDecision]:
    if not s:
        return None
    try:
        return UserDecision[s]
    except KeyError:
        return None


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
            "user_decision": r.user_decision.name if r.user_decision else "",
            "final_cloud_path": r.final_cloud_path or "",
            "decision_note": r.decision_note or "",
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
        decision = _decision_from_str(item.get("user_decision"))
        final_cp = item.get("final_cloud_path") or None
        note = item.get("decision_note") or None
        results.append(ScanResult(
            local_file=lf, status=status,
            matched_cloud=matched, conflict_cloud=conflict,
            target_cloud_path=target_cp, user_decision=decision,
            final_cloud_path=final_cp, decision_note=note,
        ))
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
        if r.user_decision:
            if extra:
                extra += " | "
            extra += f"决策: {r.user_decision.value}"
            if r.final_cloud_path:
                extra += f" -> {r.final_cloud_path}"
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


def _prompt_choice(prompt: str, options: List[tuple], default: Optional[str] = None) -> str:
    while True:
        safe_print(prompt)
        for key, desc in options:
            safe_print(f"    {key}) {desc}")
        default_display = f" [{default}]" if default else ""
        click.echo(f"请选择{default_display}: ", nl=False)
        try:
            ans = input().strip().lower()
        except EOFError:
            ans = ""
        if not ans and default:
            return default
        valid_keys = [k for k, _ in options]
        if ans in valid_keys:
            return ans
        safe_print(f"  无效输入, 请选择: {', '.join(valid_keys)}", color="yellow")


def _interactive_review(results: List[ScanResult], local_dir: Path, target_dir: Optional[str]) -> None:
    local_dir = Path(local_dir).resolve()
    status_order = [FileStatus.NAME_CONFLICT, FileStatus.SUSPECTED_DUPLICATE, FileStatus.NEED_UPLOAD, FileStatus.INSTANT_UPLOAD]
    total_need = sum(1 for r in results if r.status != FileStatus.INSTANT_UPLOAD)
    if total_need == 0:
        safe_print("\n所有文件均可秒传, 无需人工整理。", color="green")
        return

    if not confirm_action(f"是否进入交互式整理? 共 {total_need} 个文件需要处理", default=True):
        safe_print("已跳过交互式整理。", color="yellow")
        return

    for status in status_order:
        group = [r for r in results if r.status == status]
        if not group:
            continue
        safe_print("")
        safe_print(f"--- 状态: {status.value} (共 {len(group)} 个文件) ---", color="cyan")
        for idx, r in enumerate(group, 1):
            try:
                rel = r.local_file.path.relative_to(local_dir)
            except ValueError:
                rel = r.local_file.path.name
            safe_print(f"\n  [{idx}/{len(group)}] {rel}  ({format_size(r.local_file.size)})", color="blue")
            safe_print(f"    目标路径: {r.target_cloud_path or '(未指定)'}")
            if r.matched_cloud:
                safe_print(f"    匹配网盘: {r.matched_cloud.path} ({format_size(r.matched_cloud.size)})")
            if r.conflict_cloud:
                safe_print(f"    冲突网盘: {r.conflict_cloud.path} ({format_size(r.conflict_cloud.size)})", color="red")

            if status == FileStatus.NAME_CONFLICT:
                choice = _prompt_choice(
                    "  请选择处理方式:",
                    [
                        ("r", "改名后上传 (建议)"),
                        ("o", "保留原名覆盖建议"),
                        ("s", "跳过, 不上传"),
                        ("m", "标记人工处理"),
                    ],
                    default="r",
                )
                if choice == "r":
                    click.echo("    请输入新文件名 (留空则在原文件名前加 new_): ", nl=False)
                    new_name = input().strip()
                    if not new_name:
                        p = Path(r.local_file.name)
                        new_name = f"new_{p.stem}{p.suffix}"
                    r.user_decision = UserDecision.RENAME
                    if r.target_cloud_path:
                        parent = "/".join(r.target_cloud_path.rstrip("/").split("/")[:-1])
                        r.final_cloud_path = f"{parent}/{new_name}" if parent else f"/{new_name}"
                    else:
                        r.final_cloud_path = new_name
                    r.decision_note = f"改名为 {new_name}"
                    safe_print(f"    -> 已设为改名后上传: {r.final_cloud_path}", color="green")
                elif choice == "o":
                    r.user_decision = UserDecision.OVERWRITE
                    r.final_cloud_path = r.target_cloud_path
                    r.decision_note = "用户选择覆盖网盘同名文件"
                    safe_print("    -> 已标记覆盖建议", color="green")
                elif choice == "s":
                    r.user_decision = UserDecision.SKIP
                    r.decision_note = "用户选择跳过"
                    safe_print("    -> 已标记跳过", color="yellow")
                else:
                    r.user_decision = UserDecision.MANUAL
                    r.decision_note = "用户标记需人工处理"
                    safe_print("    -> 已标记人工处理", color="yellow")
            else:
                if status == FileStatus.NEED_UPLOAD:
                    default_opt = "u"
                    options = [
                        ("u", "上传 (默认)"),
                        ("s", "跳过"),
                        ("m", "标记人工处理"),
                    ]
                elif status == FileStatus.SUSPECTED_DUPLICATE:
                    default_opt = "m"
                    options = [
                        ("m", "标记人工处理 (默认)"),
                        ("u", "确认上传"),
                        ("s", "跳过"),
                    ]
                else:
                    default_opt = "s"
                    options = [
                        ("s", "跳过, 可秒传 (默认)"),
                        ("u", "仍然上传"),
                    ]
                choice = _prompt_choice("  请选择处理方式:", options, default=default_opt)
                if choice == "u":
                    r.user_decision = UserDecision.UPLOAD
                    r.final_cloud_path = r.target_cloud_path
                    safe_print(f"    -> 已标记上传: {r.final_cloud_path or r.target_cloud_path}", color="green")
                elif choice == "s":
                    r.user_decision = UserDecision.SKIP
                    r.decision_note = "用户选择跳过"
                    safe_print("    -> 已标记跳过", color="yellow")
                else:
                    r.user_decision = UserDecision.MANUAL
                    r.decision_note = "用户标记需人工处理"
                    safe_print("    -> 已标记人工处理", color="yellow")

    safe_print("\n交互式整理完成。", color="cyan")


def _dry_run_scan(local_dir: Path, cloud_index_path: Path, target_dir: Optional[str], speed: float, interactive: bool) -> None:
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
    safe_print(f"  [参数] 交互整理:     {'开启' if interactive else '关闭'}", color="blue")
    cache_path = build_scan_cache_path(local_dir)
    safe_print(f"  [写入] 扫描缓存:     {cache_path}", color="green")
    safe_print("")
    safe_print("  扫描流程:", color="cyan")
    safe_print("    1. 遍历本地目录所有文件, 显示文件数/总大小/预计耗时")
    safe_print("    2. 加载网盘索引记录")
    safe_print("    3. 计算每个文件的 SHA256 + MD5 哈希")
    safe_print("    4. 比对哈希与文件名, 输出查重表格 (四种状态)")
    if interactive:
        safe_print("    5. 按状态分组逐项交互询问: 命名冲突->改名/覆盖/跳过/人工, 其余->上传/跳过/人工")
        safe_print(f"    6. 保存扫描结果与人工决策到 {cache_path.name}")
    else:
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
@click.option("--review/--no-review", default=True, show_default=True, help="扫描后是否进入交互式整理")
@click.option("--yes", "-y", "assume_yes", is_flag=True, help="跳过交互确认")
@click.option("--dry-run", is_flag=True, help="预演模式: 只显示将执行的操作, 不实际计算和落盘")
def scan(local_dir: Path, cloud_index_path: Path, target_dir: Optional[str], speed: float, no_progress: bool, review: bool, assume_yes: bool, dry_run: bool) -> None:
    """扫描本地目录并与网盘索引比对查重"""
    show_progress = not no_progress
    local_dir = Path(local_dir).resolve()
    cache_path = build_scan_cache_path(local_dir)

    if dry_run:
        _dry_run_scan(local_dir, cloud_index_path, target_dir, speed, review)
        return

    safe_print(f"本地目录:    {local_dir}", color="blue")
    safe_print(f"网盘索引:    {cloud_index_path}", color="blue")
    if target_dir:
        safe_print(f"目标网盘:    {target_dir}", color="blue")

    safe_print("\n[步骤 1/5] 扫描本地文件...", color="cyan")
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

    safe_print("\n[步骤 2/5] 加载网盘索引...", color="cyan")
    index = CloudIndex()
    index.load(cloud_index_path)
    safe_print(f"  已加载 {len(index.records)} 条网盘记录")

    safe_print("\n[步骤 3/5] 计算哈希指纹...", color="cyan")
    compute_hashes(local_files, show_progress=show_progress)

    safe_print("\n[步骤 4/5] 比对查重...", color="cyan")
    results = match_all(local_files, index)

    if target_dir:
        for r in results:
            r.target_cloud_path = _compute_target_path(local_dir, r.local_file.path, target_dir)

    summary = summarize(results)
    _print_summary(summary, est_seconds=est, target_dir=target_dir)
    _print_table(results, local_dir)

    if review and not assume_yes:
        safe_print("\n[步骤 5/5] 交互式整理...", color="cyan")
        _interactive_review(results, local_dir, target_dir)
        _print_table(results, local_dir)
    elif assume_yes:
        safe_print("\n[步骤 5/5] -y 模式已跳过交互式整理。", color="yellow")
    else:
        safe_print("\n[步骤 5/5] 已跳过交互式整理。", color="yellow")

    if not assume_yes:
        if confirm_action(f"是否保存扫描结果到 {cache_path.name}?", default=True):
            save_scan_results(results, cache_path, local_dir, target_dir)
            safe_print(f"已保存: {cache_path}", color="green")
    else:
        save_scan_results(results, cache_path, local_dir, target_dir)
        safe_print(f"已保存: {cache_path}", color="green")

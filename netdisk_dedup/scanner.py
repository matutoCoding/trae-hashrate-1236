import os
from pathlib import Path
from typing import List
from tqdm import tqdm
from .models import LocalFile
from .hashing import compute_dual_hash


def scan_local_files(directory: Path, show_progress: bool = True) -> List[LocalFile]:
    directory = Path(directory).resolve()
    all_paths = []
    for root, _, files in os.walk(directory):
        for name in files:
            all_paths.append(Path(root) / name)

    local_files: List[LocalFile] = []
    iterator = tqdm(all_paths, desc="扫描文件", unit="个", disable=not show_progress)
    for p in iterator:
        try:
            st = p.stat()
            local_files.append(LocalFile(path=p, size=st.st_size, name=p.name))
        except OSError:
            continue
    return local_files


def compute_hashes(files: List[LocalFile], show_progress: bool = True) -> None:
    iterator = tqdm(files, desc="计算哈希", unit="个", disable=not show_progress)
    for f in iterator:
        try:
            sha, md5 = compute_dual_hash(f.path)
            f.hash_sha256 = sha
            f.hash_md5 = md5
        except (OSError, IOError):
            continue

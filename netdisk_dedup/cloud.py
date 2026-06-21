import json
import csv
from pathlib import Path
from typing import List, Dict, Optional
from .models import CloudRecord, LocalFile, FileStatus, ScanResult


class CloudIndex:
    def __init__(self):
        self.records: List[CloudRecord] = []
        self._by_sha256: Dict[str, List[CloudRecord]] = {}
        self._by_name: Dict[str, List[CloudRecord]] = {}

    def add_record(self, record: CloudRecord) -> None:
        self.records.append(record)
        if record.hash_sha256:
            self._by_sha256.setdefault(record.hash_sha256, []).append(record)
        if record.name:
            self._by_name.setdefault(record.name, []).append(record)

    def find_by_sha256(self, sha: str) -> List[CloudRecord]:
        return self._by_sha256.get(sha, [])

    def find_by_name(self, name: str) -> List[CloudRecord]:
        return self._by_name.get(name, [])

    def load_from_json(self, path: Path) -> None:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        for item in data:
            self.add_record(CloudRecord(
                path=item.get("path", ""),
                name=item.get("name", ""),
                size=int(item.get("size", 0)),
                hash_sha256=item.get("hash_sha256", ""),
                hash_md5=item.get("hash_md5"),
            ))

    def load_from_csv(self, path: Path) -> None:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                self.add_record(CloudRecord(
                    path=row.get("path", ""),
                    name=row.get("name", ""),
                    size=int(row.get("size", 0) or 0),
                    hash_sha256=row.get("hash_sha256", ""),
                    hash_md5=row.get("hash_md5") or None,
                ))

    def load(self, path: Path) -> None:
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix == ".json":
            self.load_from_json(path)
        elif suffix in (".csv", ".txt"):
            self.load_from_csv(path)
        else:
            raise ValueError(f"不支持的网盘索引文件格式: {suffix}")


def match_file(local: LocalFile, index: CloudIndex) -> ScanResult:
    matched_cloud = None
    conflict_cloud = None
    status = FileStatus.NEED_UPLOAD

    if local.hash_sha256:
        matches = index.find_by_sha256(local.hash_sha256)
        for m in matches:
            if m.size == local.size:
                matched_cloud = m
                status = FileStatus.INSTANT_UPLOAD
                break
        if not matched_cloud:
            for m in matches:
                matched_cloud = m
                status = FileStatus.SUSPECTED_DUPLICATE
                break

    name_matches = index.find_by_name(local.name)
    for nm in name_matches:
        if matched_cloud is not None and nm.hash_sha256 == matched_cloud.hash_sha256:
            continue
        if matched_cloud is None or nm.hash_sha256 != local.hash_sha256:
            conflict_cloud = nm
            if status == FileStatus.NEED_UPLOAD:
                status = FileStatus.NAME_CONFLICT
            break

    return ScanResult(local_file=local, status=status, matched_cloud=matched_cloud, conflict_cloud=conflict_cloud)


def match_all(local_files: List[LocalFile], index: CloudIndex) -> List[ScanResult]:
    return [match_file(f, index) for f in local_files]

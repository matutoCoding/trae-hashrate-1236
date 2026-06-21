from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List
from pathlib import Path


class FileStatus(Enum):
    INSTANT_UPLOAD = "可秒传"
    SUSPECTED_DUPLICATE = "疑似重复"
    NEED_UPLOAD = "需要上传"
    NAME_CONFLICT = "命名冲突"


class UserDecision(Enum):
    PENDING = "待处理"
    UPLOAD = "上传"
    SKIP = "跳过"
    RENAME = "改名后上传"
    OVERWRITE = "覆盖建议"
    MANUAL = "人工处理"


@dataclass
class LocalFile:
    path: Path
    size: int
    name: str
    hash_sha256: Optional[str] = None
    hash_md5: Optional[str] = None


@dataclass
class CloudRecord:
    path: str
    name: str
    size: int
    hash_sha256: str
    hash_md5: Optional[str] = None


@dataclass
class ScanResult:
    local_file: LocalFile
    status: FileStatus
    matched_cloud: Optional[CloudRecord] = None
    conflict_cloud: Optional[CloudRecord] = None
    target_cloud_path: Optional[str] = None
    user_decision: Optional[UserDecision] = None
    final_cloud_path: Optional[str] = None
    decision_note: Optional[str] = None


@dataclass
class ScanSummary:
    total_files: int = 0
    total_size: int = 0
    instant_upload: int = 0
    suspected_duplicate: int = 0
    need_upload: int = 0
    name_conflict: int = 0


@dataclass
class PlanAction:
    action_type: str
    description: str
    local_path: Optional[str] = None
    cloud_path: Optional[str] = None
    reason: str = ""


@dataclass
class Plan:
    actions: List[PlanAction] = field(default_factory=list)

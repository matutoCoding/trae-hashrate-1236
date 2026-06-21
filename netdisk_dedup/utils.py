import sys
import click


def format_size(size_bytes: int) -> str:
    if size_bytes < 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    i = 0
    size = float(size_bytes)
    while size >= 1024.0 and i < len(units) - 1:
        size /= 1024.0
        i += 1
    if i == 0:
        return f"{int(size)} {units[i]}"
    return f"{size:.2f} {units[i]}"


def format_duration(seconds: float) -> str:
    if seconds <= 0:
        return "无法估算"
    if seconds < 60:
        return f"{int(seconds)} 秒"
    elif seconds < 3600:
        return f"{int(seconds // 60)} 分 {int(seconds % 60)} 秒"
    else:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return f"{hours} 时 {minutes} 分"


def estimate_time(total_size_bytes: int, speed_mbps: float = 150.0) -> float:
    if speed_mbps <= 0 or total_size_bytes <= 0:
        return 0.0
    speed_bytes_per_sec = speed_mbps * 1024 * 1024
    return total_size_bytes / speed_bytes_per_sec


def confirm_action(prompt: str, default: bool = False) -> bool:
    suffix = " [Y/n]: " if default else " [y/N]: "
    while True:
        click.echo(prompt + suffix, nl=False)
        try:
            ans = input().strip().lower()
        except EOFError:
            return False
        if not ans:
            return default
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        click.echo("  请输入 y 或 n。")


def safe_print(msg: str, color: str = None):
    if color and sys.stdout.isatty():
        try:
            import colorama
            colorama.init()
            colors = {
                "red": "\033[31m",
                "green": "\033[32m",
                "yellow": "\033[33m",
                "blue": "\033[34m",
                "cyan": "\033[36m",
                "reset": "\033[0m",
            }
            click.echo(f"{colors.get(color, '')}{msg}{colors.get('reset', '')}")
            return
        except ImportError:
            pass
    click.echo(msg)

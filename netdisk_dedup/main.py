import click
from . import __version__
from .scan_cmd import scan
from .plan_cmd import plan
from .report_cmd import report


@click.group(help="网盘哈希查重命令行工具 - 服务学生社团资料管理员和课程资料共享者")
@click.version_option(__version__, "-V", "--version", prog_name="netdisk-dedup")
def cli() -> None:
    pass


cli.add_command(scan)
cli.add_command(plan)
cli.add_command(report)


def main() -> None:
    cli()


if __name__ == "__main__":
    main()

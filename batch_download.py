"""低频批量下载小红书作品（适合一次性下载收藏夹）

用法：
    uv run batch_download.py links.txt
    uv run batch_download.py links.txt --limit 60      # 本次最多处理 60 个，剩余的下次继续
    uv run batch_download.py links.txt --delay 20      # 更保守的请求间隔

links.txt：每行一个或多个作品链接（需要携带 xsec_token），# 开头的行会被忽略。
Cookie 等参数读取自 Volume/settings.json；已下载的作品会自动跳过，可随时中断后重新运行。
"""

from argparse import ArgumentParser
from asyncio import run, sleep
from pathlib import Path
from random import uniform
from re import compile

from source import XHS, Settings

LINK = compile(r"https?://\S+")
NOTE_ID = compile(r"/(?:explore|item|user/profile/[a-z0-9]+)/([0-9a-z]+)")


def read_links(path: Path) -> list[str]:
    links, seen = [], set()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.lstrip().startswith("#"):
            continue
        for link in LINK.findall(line):
            key = m.group(1) if (m := NOTE_ID.search(link)) else link
            if key not in seen:
                seen.add(key)
                links.append(link)
    return links


def note_id(link: str) -> str:
    return m.group(1) if (m := NOTE_ID.search(link)) else ""


async def main(args) -> int:
    links = read_links(args.file)
    if not links:
        print(f"{args.file} 中没有找到作品链接")
        return 1
    if missing := sum("xsec_token=" not in i and "xhslink." not in i for i in links):
        print(f"提醒：有 {missing} 个链接缺少 xsec_token，这类链接大概率获取数据失败")

    settings = Settings().run() | {
        "avg_delay": args.delay,
        "max_retry": 1,  # 失败后不反复重试，避免短时间内密集请求
        "folder_mode": True,  # 每个作品单独文件夹：图片/视频 + 作品信息
        "download_record": True,  # 记录已下载作品，重新运行时自动跳过
        "record_data": True,  # 标题、正文等数据同时写入 Volume/Download/ExploreData.db
    }
    if not settings.get("note_format"):
        settings["note_format"] = "md"  # 标题、正文保存为 Markdown 文件
    if not settings.get("cookie"):
        print("提醒：未配置 Cookie（Volume/settings.json），视频只能下载低分辨率文件")

    failed_file = args.file.with_name(f"{args.file.stem}_failed.txt")
    done = skipped = requested = streak = 0
    failed: list[str] = []
    stopped = False
    print(f"共 {len(links)} 个作品，平均请求间隔约 {args.delay + 5:.0f} 秒，每 {args.batch} 个休息 {args.rest:.0f} 秒左右")

    async with XHS(**settings) as xhs:
        for number, link in enumerate(links, start=1):
            if args.limit and requested >= args.limit:
                print(f"已达到本次处理上限 {args.limit} 个，剩余作品下次运行时继续")
                break
            if (i := note_id(link)) and await xhs.has_download_record(i):
                skipped += 1
                continue
            print(f"\n[{number}/{len(links)}] {link}")
            stats = {}
            await xhs.extract(link, download=True, result_callback=stats.update)
            requested += 1
            if stats.get("skip"):
                skipped += 1
                continue
            if stats.get("success"):
                done += 1
                streak = 0
            else:
                failed.append(link)
                streak += 1
                if streak >= args.max_fail:
                    stopped = True
                    print(
                        f"\n连续 {streak} 个作品失败，已自动停止，避免继续请求加重风控。\n"
                        "请在浏览器打开小红书确认是否需要验证 / Cookie 是否失效，"
                        "间隔一段时间（建议数小时）后重新运行本命令，已下载的作品会自动跳过。"
                    )
                    break
            if number == len(links):
                break
            if requested % args.batch == 0:
                rest = uniform(args.rest * 0.7, args.rest * 1.5)
                print(f"已处理 {requested} 个，休息 {rest:.0f} 秒...")
                await sleep(rest)
            else:
                await sleep(uniform(2, 8))  # 在程序自带的随机间隔之外再加一点抖动

    if failed:
        failed_file.write_text("\n".join(failed) + "\n", encoding="utf-8")
    elif failed_file.exists():
        failed_file.unlink()
    print(f"\n完成：下载成功 {done} 个，已存在跳过 {skipped} 个，失败 {len(failed)} 个")
    if failed:
        print(f"失败链接已写入 {failed_file}（链接失效 / 作品被删除也会失败），重新运行本命令即可重试")
    return 2 if stopped else 0


if __name__ == "__main__":
    parser = ArgumentParser(description="低频批量下载小红书作品")
    parser.add_argument("file", type=Path, nargs="?", default=Path("links.txt"), help="作品链接文件")
    parser.add_argument("--delay", type=float, default=12.0, help="请求间隔均值（秒），默认 12")
    parser.add_argument("--batch", type=int, default=20, help="每处理多少个作品长休息一次，默认 20")
    parser.add_argument("--rest", type=float, default=180.0, help="长休息时长（秒），默认 180")
    parser.add_argument("--max-fail", type=int, default=3, help="连续失败多少个后自动停止，默认 3")
    parser.add_argument("--limit", type=int, default=0, help="本次最多处理多少个作品，默认不限制")
    try:
        raise SystemExit(run(main(parser.parse_args())))
    except KeyboardInterrupt:
        print("\n已中断，重新运行本命令可继续下载")

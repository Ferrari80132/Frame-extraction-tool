#!/usr/bin/env python3
"""视频抽帧工具：把 data/unprocessed/ 下的视频按固定时间间隔截图，保存到 frames/。

图片按 1.jpg, 2.jpg, ... 连续编号，接在 frames/ 中已有的最大编号之后。
处理成功的视频会被移动到 data/processed/。
可用 --width / --height 指定输出图片大小（等比缩小，不拉伸、不加黑边、不裁剪）；
如果需要放大才能达到指定大小，程序在截图前直接终止。
可用 --rotate-percent 让一定比例的图片随机逆时针旋转 90/180/270 度（在缩放之后进行，旋转后不再缩小）。
"""

from __future__ import annotations

import argparse
import math
import random
import shutil
import struct
import sys
from pathlib import Path

import cv2

PROJECT_DIR = Path(__file__).resolve().parent
PENDING_DIR = PROJECT_DIR / "data" / "unprocessed"
DONE_DIR = PROJECT_DIR / "data" / "processed"
FRAMES_DIR = PROJECT_DIR / "frames"
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".flv", ".wmv", ".m4v", ".webm", ".mpg", ".mpeg", ".ts"}
JPG_QUALITY = 95


def ensure_inside_project(path: Path) -> Path:
    """确认路径（解析符号链接后）位于项目目录内，否则退出。"""
    resolved = path.resolve()
    if resolved != PROJECT_DIR and PROJECT_DIR not in resolved.parents:
        sys.exit(f"错误：路径 {resolved} 不在项目目录 {PROJECT_DIR} 内，已拒绝操作。")
    return resolved


def max_existing_index() -> int:
    """frames/ 中已有的最大数字文件名，新图片从它的下一个编号开始。"""
    nums = [int(p.stem) for p in FRAMES_DIR.glob("*.jpg") if p.stem.isdigit()]
    return max(nums, default=0)


def move_to_done(video: Path) -> Path:
    """把视频移到 processed 文件夹；重名时加 _1、_2 后缀，不覆盖已有文件。"""
    dest = DONE_DIR / video.name
    k = 1
    while dest.exists():
        dest = DONE_DIR / f"{video.stem}_{k}{video.suffix}"
        k += 1
    shutil.move(str(video), str(dest))
    return dest


MP4_EXTS = {".mp4", ".m4v", ".mov"}
ROTATE_CODES = {
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


def _iter_boxes(f, start: int, end: int):
    """遍历 [start, end) 范围内的 MP4 box，产出 (类型, 内容起点, 内容终点)。"""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        size, kind = struct.unpack(">I4s", f.read(8))
        header = 8
        if size == 1:  # 64 位长度
            size = struct.unpack(">Q", f.read(8))[0]
            header = 16
        elif size == 0:  # 一直到末尾
            size = end - pos
        if size < header:
            return
        yield kind, pos + header, min(pos + size, end)
        pos += size


def _find_box(f, start: int, end: int, kind: bytes):
    for k, s, e in _iter_boxes(f, start, end):
        if k == kind:
            return s, e
    return None


def read_rotation(video_path: Path) -> int | None:
    """读出 MP4/MOV 视频要顺时针转多少度才是正的（0/90/180/270）；读不出来时返回 None。

    手机竖拍的视频实际存的是横向画面，靠文件里的显示矩阵(tkhd)告诉播放器怎么转。
    这里自己读取，不用 OpenCV 自带的自动转正：它在部分版本里方向是反的（4.6.0 会多转 180°）。
    """
    if video_path.suffix.lower() not in MP4_EXTS:
        return None
    try:
        with open(video_path, "rb") as f:
            moov = _find_box(f, 0, video_path.stat().st_size, b"moov")
            if not moov:
                return None
            for kind, s, e in _iter_boxes(f, *moov):
                if kind != b"trak":
                    continue
                mdia = _find_box(f, s, e, b"mdia")
                hdlr = _find_box(f, *mdia, b"hdlr") if mdia else None
                if not hdlr:
                    continue
                f.seek(hdlr[0] + 8)  # 跳过 version/flags 和 pre_defined
                if f.read(4) != b"vide":
                    continue
                tkhd = _find_box(f, s, e, b"tkhd")
                if not tkhd:
                    return None
                f.seek(tkhd[0])
                version = f.read(1)[0]
                f.seek(tkhd[0] + 4 + (36 if version == 0 else 48))  # 到显示矩阵
                a, b = struct.unpack(">ii", f.read(8))  # 矩阵前两项，定点数，只需要比例
                if a == 0 and b == 0:
                    return None
                return round(math.degrees(math.atan2(b, a)) / 90) * 90 % 360
    except (OSError, struct.error, IndexError, ValueError):
        pass
    return None


def open_video(video_path: Path) -> tuple[cv2.VideoCapture, int]:
    """打开视频，返回 (cap, 需要顺时针转的角度)。

    能自己读出旋转角度的 MP4/MOV：关闭 OpenCV 的自动转正，由我们转。
    其他情况（mkv/webm 等，或读取失败）：保持 OpenCV 默认行为，角度记为 0。
    """
    cap = cv2.VideoCapture(str(video_path))
    rotation = read_rotation(video_path)
    if rotation is None:
        return cap, 0
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 0)
    return cap, rotation


def apply_rotation(frame, rotation: int):
    return cv2.rotate(frame, ROTATE_CODES[rotation]) if rotation in ROTATE_CODES else frame


def compute_output_size(src_w: int, src_h: int, width: int | None, height: int | None) -> tuple[int, int]:
    """根据用户指定的宽/高算出输出尺寸，始终保持视频原比例。

    只给一边：另一边按比例算。两边都给：当作一个框，在框内尽量放大，所以有一边可能比指定值小。
    都不给：保持原尺寸。结果可能比原尺寸大（需要放大），由调用方决定如何处理。
    """
    if width is None and height is None:
        return src_w, src_h
    if height is None:
        return width, max(1, round(src_h * width / src_w))
    if width is None:
        return max(1, round(src_w * height / src_h)), height
    if width * src_h <= height * src_w:  # 宽度是限制边
        return width, max(1, round(src_h * width / src_w))
    return max(1, round(src_w * height / src_h)), height


def probe_size(video_path: Path) -> tuple[int, int] | None:
    """读第一帧得到实际画面的 (宽, 高)；打不开或读不到时返回 None，留给正式处理时报错。"""
    cap, rotation = open_video(video_path)
    try:
        ok, frame = cap.read()
        if not ok:
            return None
        h, w = apply_rotation(frame, rotation).shape[:2]
        return w, h
    except cv2.error:
        return None
    finally:
        cap.release()


def find_upscale_videos(videos: list[Path], width: int | None, height: int | None) -> list[str]:
    """返回所有需要放大才能达到指定尺寸的视频的说明文字（空列表表示都没问题）。"""
    problems = []
    for video in videos:
        size = probe_size(video)
        if size is None:
            continue
        src_w, src_h = size
        out_w, out_h = compute_output_size(src_w, src_h, width, height)
        if out_w > src_w or out_h > src_h:
            problems.append(f"{video.name}：原尺寸 {src_w}x{src_h}，需要放大到 {out_w}x{out_h}")
    return problems


# 逆时针旋转角度 -> OpenCV 旋转代码（OpenCV 只提供顺时针/逆时针 90°，所以逆时针 270° 用顺时针 90°）
CCW_CODES = {
    90: cv2.ROTATE_90_COUNTERCLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_CLOCKWISE,
}


def rotate_random(paths: list[Path], percent: float) -> int:
    """从 paths 里随机挑 percent% 的图片，各自随机逆时针转 90/180/270°，直接替换原文件。返回转了几张。

    数量按四舍五入取整（不用 Python 的 round，它对 .5 是取偶数）。写入失败时抛 RuntimeError。
    """
    k = min(len(paths), math.floor(len(paths) * percent / 100 + 0.5 + 1e-9))
    for p in random.sample(paths, k):
        img = cv2.imread(str(p))
        if img is None:
            raise RuntimeError(f"读取图片失败：{p}")
        img = cv2.rotate(img, CCW_CODES[random.choice(list(CCW_CODES))])
        if not cv2.imwrite(str(p), img, [cv2.IMWRITE_JPEG_QUALITY, JPG_QUALITY]):
            raise RuntimeError(f"写入图片失败：{p}")
    return k


def extract_video(
    video_path: Path,
    interval: float,
    start_index: int,
    width: int | None,
    height: int | None,
    rotate_percent: float = 0.0,
) -> tuple[int, tuple[int, int], int]:
    """抽取单个视频的帧，返回（保存的图片数量，缩放后的输出尺寸，随机旋转的张数）。

    失败或被中断时，删除这次已写入的图片（包括已经旋转过的）。
    """
    cap, rotation = open_video(video_path)
    if not cap.isOpened():
        raise RuntimeError("无法打开视频")

    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0:
        cap.release()
        raise RuntimeError("无法读取视频帧率")
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total_frames / fps if total_frames > 0 else 0

    resizing = width is not None or height is not None
    out_size = None  # 由第一张要保存的帧确定
    rotated = 0
    written = []
    frame_idx = 0
    next_time = 0.0
    try:
        # 顺序读取：grab() 只解码不转换，需要保存时才 retrieve()，比逐帧 seek 准确
        while cap.grab():
            t = frame_idx / fps
            if t + 1e-6 >= next_time:
                ok, frame = cap.retrieve()
                if ok:
                    frame = apply_rotation(frame, rotation)
                    if out_size is None:
                        src_h, src_w = frame.shape[:2]
                        out_size = compute_output_size(src_w, src_h, width, height)
                        if out_size[0] > src_w or out_size[1] > src_h:  # 正常情况下启动前已检查过
                            raise RuntimeError(f"需要放大才能达到指定尺寸（原尺寸 {src_w}x{src_h}）")
                    if resizing and (frame.shape[1], frame.shape[0]) != out_size:
                        frame = cv2.resize(frame, out_size, interpolation=cv2.INTER_AREA)
                    out = FRAMES_DIR / f"{start_index + len(written)}.jpg"
                    if not cv2.imwrite(str(out), frame, [cv2.IMWRITE_JPEG_QUALITY, JPG_QUALITY]):
                        raise RuntimeError(f"写入图片失败：{out}")
                    written.append(out)
                    print(f"\r  进度 {t:7.1f}s / {duration:.1f}s，已截 {len(written)} 张", end="", flush=True)
                next_time += interval
                while next_time <= t:  # 防止帧率异常时堆积
                    next_time += interval
            frame_idx += 1
        if not written:
            raise RuntimeError("没有读到任何帧")
        # 数量要等所有帧都截完才知道，所以最后统一挑选并旋转
        if rotate_percent > 0:
            rotated = rotate_random(written, rotate_percent)
    except BaseException:
        for p in written:
            p.unlink(missing_ok=True)
        raise
    finally:
        cap.release()
        print()
    return len(written), out_size, rotated


def main() -> None:
    parser = argparse.ArgumentParser(description="按时间间隔从 data/unprocessed/ 中的视频抽帧，保存到 frames/")
    parser.add_argument("--interval", type=float, default=1.0, help="抽帧间隔（秒），默认 1")
    parser.add_argument("--width", type=int, default=None, help="输出图片宽度（像素）；只给一边时另一边按视频比例自动算")
    parser.add_argument("--height", type=int, default=None, help="输出图片高度（像素）；两边都给时在该框内等比缩放")
    parser.add_argument(
        "--rotate-percent",
        type=float,
        default=0.0,
        help="随机选取这个百分比（0~100）的图片，各自随机逆时针旋转 90/180/270 度；默认 0（不旋转）",
    )
    args = parser.parse_args()

    if args.interval <= 0:
        sys.exit("错误：--interval 必须大于 0")
    if args.width is not None and args.width <= 0:
        sys.exit("错误：--width 必须大于 0")
    if args.height is not None and args.height <= 0:
        sys.exit("错误：--height 必须大于 0")
    if not 0 <= args.rotate_percent <= 100:  # 写成这样也能挡住 nan
        sys.exit("错误：--rotate-percent 必须在 0 到 100 之间")

    for d in (PENDING_DIR, DONE_DIR, FRAMES_DIR):
        ensure_inside_project(d)  # 先检查再创建，防止通过符号链接写到项目外
        d.mkdir(parents=True, exist_ok=True)
        ensure_inside_project(d)

    videos = sorted(p for p in PENDING_DIR.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)
    if not videos:
        print(f"{PENDING_DIR} 中没有待处理的视频，请把视频放进这个文件夹后再运行。")
        return

    # 先检查所有视频：只要有一个需要放大，就整体终止，不截任何图、不移动任何视频
    if args.width is not None or args.height is not None:
        problems = find_upscale_videos(videos, args.width, args.height)
        if problems:
            lines = "\n".join(f"  {p}" for p in problems)
            sys.exit(
                f"错误：以下视频比指定尺寸小，需要放大才能达到，程序已终止（没有截图，视频也没有移动）：\n{lines}\n"
                "请调小 --width / --height，或把这些视频移出 unprocessed 后再运行。"
            )

    next_index = max_existing_index() + 1
    summary = []
    for n, video in enumerate(videos, 1):
        print(f"[{n}/{len(videos)}] {video.name}")
        try:
            count, (out_w, out_h), rotated = extract_video(
                video, args.interval, next_index, args.width, args.height, args.rotate_percent
            )
        except (RuntimeError, cv2.error) as e:
            print(f"  出错：{e}，该视频保留在 unprocessed 文件夹")
            summary.append((video.name, "失败", 0))
            continue

        note = f"，其中 {rotated} 张已随机旋转（转 90°/270° 的图宽高互换）" if rotated else ""
        print(f"  完成：{next_index}.jpg ~ {next_index + count - 1}.jpg，共 {count} 张，尺寸 {out_w}x{out_h}{note}")
        next_index += count
        try:
            dest = move_to_done(video)
            print(f"  视频已移动到 {dest.relative_to(PROJECT_DIR)}")
        except OSError as e:
            print(f"  警告：截图已保存，但移动视频失败（{e}），下次运行会重复处理该视频")
        summary.append((video.name, "完成", count))

    print("\n===== 汇总 =====")
    for name, status, count in summary:
        print(f"  {status}  {name}  {count} 张")
    print(f"本次操作一共生成图片：{sum(count for _, _, count in summary)} 张")
    print(f"图片保存在：{FRAMES_DIR}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""视频抽帧工具：把 data/unprocessed/ 下的视频按固定时间间隔截图，保存到 frames/。

图片按 1.jpg, 2.jpg, ... 连续编号，接在 frames/ 中已有的最大编号之后。
处理成功的视频会被移动到 data/processed/。
"""

import argparse
import shutil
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


def extract_video(video_path: Path, interval: float, start_index: int) -> int:
    """抽取单个视频的帧，返回保存的图片数量。失败或被中断时，删除这次已写入的图片。"""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError("无法打开视频")

    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0:
        cap.release()
        raise RuntimeError("无法读取视频帧率")
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total_frames / fps if total_frames > 0 else 0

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
    except BaseException:
        for p in written:
            p.unlink(missing_ok=True)
        raise
    finally:
        cap.release()
        print()
    return len(written)


def main() -> None:
    parser = argparse.ArgumentParser(description="按时间间隔从 data/unprocessed/ 中的视频抽帧，保存到 frames/")
    parser.add_argument("--interval", type=float, default=1.0, help="抽帧间隔（秒），默认 1")
    args = parser.parse_args()

    if args.interval <= 0:
        sys.exit("错误：--interval 必须大于 0")

    for d in (PENDING_DIR, DONE_DIR, FRAMES_DIR):
        ensure_inside_project(d)  # 先检查再创建，防止通过符号链接写到项目外
        d.mkdir(parents=True, exist_ok=True)
        ensure_inside_project(d)

    videos = sorted(p for p in PENDING_DIR.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)
    if not videos:
        print(f"{PENDING_DIR} 中没有待处理的视频，请把视频放进这个文件夹后再运行。")
        return

    next_index = max_existing_index() + 1
    summary = []
    for n, video in enumerate(videos, 1):
        print(f"[{n}/{len(videos)}] {video.name}")
        try:
            count = extract_video(video, args.interval, next_index)
        except (RuntimeError, cv2.error) as e:
            print(f"  出错：{e}，该视频保留在 unprocessed 文件夹")
            summary.append((video.name, "失败", 0))
            continue

        print(f"  完成：{next_index}.jpg ~ {next_index + count - 1}.jpg，共 {count} 张")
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
    print(f"图片保存在：{FRAMES_DIR}")


if __name__ == "__main__":
    main()

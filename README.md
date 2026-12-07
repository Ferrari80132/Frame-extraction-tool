# 视频抽帧工具

把 `data/unprocessed/` 里的视频按固定时间间隔截图，图片保存到 `frames/`。处理完的视频会自动移动到 `data/processed/`。

## 目录结构

```
Frame extraction tool/
├── extract_frames.py
├── data/
│   ├── unprocessed/    把要处理的视频放这里
│   └── processed/      处理成功的视频会被移到这里
└── frames/             截出来的图片 1.jpg、2.jpg ...
```

## 用法

```bash
python3 extract_frames.py                 # 每 1 秒截一张，保持视频原始大小
python3 extract_frames.py --interval 0.5  # 每 0.5 秒截一张
python3 extract_frames.py --width 640     # 输出宽 640，高度按视频比例自动算
python3 extract_frames.py --height 480    # 输出高 480，宽度按视频比例自动算
python3 extract_frames.py --width 640 --height 640  # 图片放进 640x640 的框里，保持比例
```

依赖：Python 3 和 OpenCV（`pip install opencv-python`）。

## 输出图片大小

- 不写 `--width` 和 `--height`：图片保持视频原始大小。
- 只写一个：另一边按视频比例自动算。例如 1920x1080 的视频加 `--width 640`，输出 640x360。
- 两个都写：相当于一个“框”，图片在框里按视频比例尽量放大，**不拉伸、不加黑边、不裁剪**，所以有一边可能比你写的小。例如 1920x1080 的视频加 `--width 640 --height 640`，输出 640x360。
- 不会放大图片：如果某个视频需要放大才能达到你指定的大小，程序会列出这些视频并**直接终止**，不截任何图，也不移动任何视频。请调小尺寸，或把这些视频移出 `unprocessed` 后再运行。只有真的需要放大才算，缩小后能放进框里的视频正常处理。

## 说明

- 图片命名为 `1.jpg`、`2.jpg`……，编号接在 `frames/` 里已有的最大编号之后，所以多个视频、多次运行都会连续编号，不会覆盖旧图片。
- 视频是否处理过，只看它在哪个文件夹：在 `unprocessed` 就会被处理，在 `processed` 就不会。想重新处理某个视频，把它移回 `unprocessed` 即可（新截图会接在已有图片后面，旧图片不会被删除）。
- `processed` 文件夹里有同名视频时，新移入的视频会改名为 `名字_1.mp4`、`名字_2.mp4`，不会覆盖。
- 打不开的视频会提示后跳过，并保留在 `unprocessed`，不影响其他视频。处理中途出错或按 Ctrl+C 中断时，这个视频这次已截的图片会被删除。
- 手机竖拍的视频（mp4、m4v、mov）会按文件里的旋转信息自动转正，截出来的图方向和你播放时看到的一致；`--width` / `--height` 也是按转正后的画面计算。
- 支持格式：mp4、avi、mov、mkv、flv、wmv、m4v、webm、mpg、mpeg、ts。
- 工具只会在本目录下的 `data/` 和 `frames/` 里创建、移动文件。

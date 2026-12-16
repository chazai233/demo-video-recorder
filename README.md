# demo-video-recorder

为网页 / Web 应用录制 Screen Studio 风格的产品演示视频的技能（skill）。

用 Playwright 按场景配置自动操作页面，在 Linux 虚拟显示（Xvfb）上用 ffmpeg 录屏，后期加上运镜缩放、平滑光标、点击波纹、渐变背景加圆角窗口和阴影、中文字幕、手机外壳，并可选加上 edge-tts 中文配音和背景音乐，输出 1920×1080 60fps 的 MP4。

操作步骤、镜头、字幕和配音都写在一个场景配置 JSON 里，换一个项目只需要换配置。

## 用法

详细说明见 [SKILL.md](SKILL.md)。

```bash
cd scripts && npm install && npx playwright install chromium && cd ..
scripts/demo.sh examples/sample-site/scenario.json
```

需要 Node.js 18+、ffmpeg、Xvfb、Python 3（numpy、opencv-python、pillow），配音另需 edge-tts，字幕需要中文字体。目前只支持 Linux（或带 Xvfb 的容器 / WSL）。

## 示例

`examples/sample-site/` 是一个本地待办清单页面和它的场景配置，`expected-output/` 里是用本技能生成的成片。

`examples/meeting-room-booking.scenario.json` 是一个会议室预约系统演示的参考配置，尚未实际运行验证。

## 背景音乐

`assets/music_advertime_cc0.mp3` 是 Rafael Krux 的 “Advertime”，授权记录为 CC0 1.0，见 `assets/MUSIC_LICENSE.txt`。

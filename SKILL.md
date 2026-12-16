---
name: demo-video-recorder
description: 为网页/Web 应用录制 Screen-Studio 风格的产品演示视频（Playwright 自动操作 + 虚拟显示录屏 + 后期运镜缩放、平滑光标、点击波纹、渐变背景圆角窗口、中文字幕、手机外壳，可选 edge-tts 中文配音和背景音乐）。当用户要求“录演示视频”“做产品 demo 视频”“录屏演示”“给项目做宣传/介绍视频”“重录 demo”时使用。操作步骤、镜头缩放、字幕和配音都写在一个场景配置 JSON 里，换项目只需换配置。
---

# demo-video-recorder：网页产品演示视频录制

把一个网页按场景配置自动操作一遍，录下来，再做后期：自动运镜缩放、平滑曲线光标、点击波纹、渐变背景 + 圆角窗口 + 阴影、字幕条、手机外壳（手机段），最后可选加上 edge-tts 配音和背景音乐，输出 1920x1080 60fps 的 MP4。

这套流程来自会议室预约项目的自写演示流水线，已改成通用版本：项目相关的地址、账号、选择器、步骤、镜头、字幕、配音全部放进场景配置文件。

## 目录

```
demo-video-recorder/
├── SKILL.md
├── scripts/
│   ├── demo.sh          一条命令入口
│   ├── pipeline.py      调度：录制 → 渲染 → 拼接 → 配音/音乐 → GIF
│   ├── record.mjs       按场景配置驱动 Chromium 并录屏，输出动作日志
│   ├── lib.mjs          Xvfb、ffmpeg x11grab、平滑鼠标/触摸驱动、选择器解析
│   ├── render.py        后期：运镜、光标、波纹、背景、字幕、手机外壳
│   ├── sync.py          用开头的品红闪屏把日志时间对齐到视频时间
│   ├── audio.py         可选配音（edge-tts）+ 音乐（自动压低、响度归一）
│   └── package.json     Playwright 依赖声明
├── assets/
│   ├── music_advertime_cc0.mp3   默认背景音乐（CC0）
│   └── MUSIC_LICENSE.txt
└── examples/
    ├── sample-site/     示例：本地静态待办页面 + scenario.json（桌面段 + 手机段 + 配音 + 音乐）
    └── meeting-room-booking.scenario.json   原会议室演示改写成的场景配置（参考用）
```

## 依赖安装

| 依赖 | 用途 | 安装 |
|---|---|---|
| Node.js ≥ 18 | 运行 Playwright | 系统包管理器或 nodejs.org |
| Playwright + Chromium | 驱动浏览器 | `cd scripts && npm install && npx playwright install chromium`（Linux 缺系统库时加 `--with-deps`） |
| ffmpeg / ffprobe | 录屏、编码、拼接、音频 | `sudo apt install ffmpeg` / `brew install ffmpeg` |
| Xvfb | 虚拟显示（Linux） | `sudo apt install xvfb` |
| Python 3 + numpy、opencv-python、pillow | 后期渲染 | `pip install numpy opencv-python pillow` |
| edge-tts（仅配音需要） | 中文神经网络配音 | `pip install edge-tts`（需要联网）；不在 PATH 时可设 `EDGE_TTS=/path/to/edge-tts` |
| 中文字体 | 字幕 | `sudo apt install fonts-noto-cjk`；也可在 `style.font` 指定字体文件 |

说明：录制使用有界面的 Chromium 跑在 Xvfb 上，所以目前面向 Linux（或带 Xvfb 的容器/WSL）。macOS/Windows 没有 Xvfb，不能直接用 x11grab 录制。
如果 Playwright 已经装在别处，可以 `PLAYWRIGHT_DIR=<含 node_modules/playwright 的目录> scripts/demo.sh ...`，脚本会在 `scripts/node_modules` 下建链接。

## 一条命令用法

```bash
scripts/demo.sh examples/sample-site/scenario.json
# 输出到 examples/sample-site/demo-out/：todo-demo.mp4（无声）、todo-demo_voiceover.mp4（配音+音乐）、todo-demo.gif、todo-demo.timeline.json
```

常用选项：

- `--out DIR`：指定输出目录
- `--no-voice` / `--voice`：关闭 / 强制开启配音（覆盖配置）
- `--no-music` / `--music`：关闭 / 强制开启音乐
- `--only record`：只录屏
- `--only render`：用已有的原始录屏重新渲染（改了字幕样式、背景、镜头后不用重录；注意镜头是录制时写进日志的，改镜头要重录）
- `--only audio`：只重新合成配音/音乐

## 场景配置怎么写

场景文件是 JSON（可以写 `//` 和 `/* */` 注释）。相对路径相对于场景文件所在目录。顶层字段：

| 字段 | 说明 |
|---|---|
| `name` | 输出文件名前缀 |
| `url` | 起始地址，可以是 http(s) 地址，也可以是本地文件如 `index.html` |
| `setup` | 录制前执行的 shell 命令（如准备数据、启动服务） |
| `locale` / `timezone` | 默认 `zh-CN` / `Asia/Shanghai` |
| `output` | `{ "width": 1920, "height": 1080, "fps": 60 }` |
| `transition` | 多段之间的转场，`{ "type": "fade", "duration": 0.7 }` |
| `style` | `accent`（波纹颜色）、`background`（`from`/`to`/`glowWarm`/`glowCool`/`grid`）、`backgroundImage`、`captionSize`、`captionShow`、`cursor`、`ripples`、`font` |
| `segments` | 一个或多个片段，通常是一个桌面段 + 一个手机段 |
| `voiceover` | `{ "enabled": true, "voice": "zh-CN-YunxiNeural", "rate": "+3%", "lines": [...] }` |
| `music` | `{ "enabled": true, "file": "可选，自备音乐路径", "db": 可选音量 }`；不写 `file` 时用 `assets/` 里的 CC0 音乐 |
| `gif` | `{ "enabled": true, "start": 3, "duration": 6 }` 生成预览 GIF |

### 片段（segment）

```json
{
  "id": "desktop",            // 片段名，唯一
  "device": "desktop",        // desktop 或 mobile（mobile = 手机模拟 + 触摸 + 手机外壳）
  "viewport": { "width": 1920, "height": 1080, "dpr": 1.3333333 },   // 手机默认 430x932 @2
  "startUrl": "可选，覆盖顶层 url",
  "before": [ ... ],          // 开录前的准备步骤，不会出现在视频里（如登录、关掉提示）
  "steps": [ ... ],           // 正式演示步骤，会被录下来
  "cursor": [1180, 760],      // 起始光标位置
  "settleMs": 1500,           // 开录前等待
  "tailMs": 500               // 最后一步之后多录一会儿
}
```

### 步骤（step）

每个步骤是 `{ "do": "动作", ... }`，并且可以附带：

- `"caption": "字幕文字"`：从这一步开始显示字幕条（`null` 表示清除）
- `"scene": "场景名"`：打一个场景标记，配音可以用它对齐
- `"camera": { ... }`：这一步开始前运镜到某个目标；`"cameraAfter"` 在这一步之后运镜
- `"captionAfter"`：这一步之后改字幕

动作列表：

| do | 参数 | 说明 |
|---|---|---|
| `goto` | `url` | 打开页面 |
| `click` | `target`, `post`(点后等待 ms), `ox/oy`(点击位置比例) | 平滑移动过去再点击，自动加点击波纹 |
| `hover` | `target` | 只移动过去 |
| `type` | `text`, `target`(可选，先点击), `clear` | 仿真人逐字输入 |
| `fill` | `target`, `value` | 立即填入（适合 before 里的登录） |
| `press` | `key` | 按键，如 `Enter` |
| `drag` | `target`, `dx`, `dy` 或 `to` | 拖拽 |
| `swipe` | `target` 或 `x/y`, `dy`, `dx`, `times` | 手机滑动（显示手指圆点） |
| `scroll` | `dy` | 滚轮滚动 |
| `moveTo` | `x`, `y` | 把光标移到某处 |
| `wait` | `ms` | 停留 |
| `waitFor` / `waitForText` / `waitForURL` | `target` / `text` / `pattern` | 等待元素、文字或地址 |
| `camera` | 同下面的镜头写法，或 `"reset": true` | 单独运镜 |
| `caption` | `text` | 单独改字幕 |
| `select` / `check` / `eval` / `shell` / `screenshot` | | 下拉选择、勾选、执行页面 JS、执行命令、截图 |

### 目标（target）写法

- 字符串：CSS 选择器，或 Playwright 选择器如 `"text=登录"`
- 对象：`{ "css": "..." }`、`{ "text": "保存", "exact": true }`、`{ "role": "button", "name": "保存" }`、`{ "placeholder": "请输入" }`、`{ "label": "邮箱" }`、`{ "testId": "submit" }`
- 进一步筛选：`hasText`、`hasNotText`、`within`（在某个父目标里找）、`nth` / `first` / `last`

### 镜头（camera）写法

- `{ "target": "#form", "padding": 120, "zoom": 1.6 }`：对准某个元素，四周留 padding
- `padding` 可以是数字、`[上下, 左右]`、`[上, 右, 下, 左]` 或 `{ "left": .., "top": .. }`
- `{ "union": ["#a", ".b"], "padding": 80 }`：同时框住多个元素
- `{ "rect": [x, y, w, h] }`：直接给 CSS 像素矩形
- `"reset": true` 或 `"out"`：拉回全景
- `zoom` 是期望放大倍数，实际倍数会自动限制，保证目标区域完整可见；`dur` 是运镜时长 ms（默认 900）

### 配音（voiceover.lines）

每行 `{ "id": "s01", "scene": "场景名", "text": "配音文字" }`，默认在该场景标记后 0.4 秒开始；也可以写 `"time": 12.5` 指定成片中的秒数。如果上一句还没说完，会自动顺延；如果最后一句超出视频结尾，会稍微加速。输出同时生成 `.narration.srt` 和 `.narration.txt`。
建议让每个场景停留的时间不短于这句配音的长度，否则后面的配音会整体往后拖。可以先跑一遍，看输出里打印的“narration timing”和“scene markers”，再调整 `wait` 的时长。

### 密码等敏感信息

配置里可以写 `${APP_PASSWORD}` 或 `${APP_USER:-demo@example.com}`，运行时从环境变量读取，不要把真实密码写进场景文件。

## 为新项目做演示的步骤

1. 复制 `examples/sample-site/scenario.json` 到项目旁边，改 `url`。
2. 先用浏览器或 Playwright 确认关键元素的选择器（文字、role、placeholder 往往比 CSS 类名稳定）。
3. 把演示流程拆成几个场景，每个场景写：字幕 + 场景标记 + 镜头 + 操作步骤。一个场景 3–6 秒比较合适。
4. 需要登录的，把登录放进 `before`，这样不会录进去；想展示登录过程就放进 `steps`。
5. 先 `--no-voice --no-music` 跑一遍，抽帧检查镜头和字幕，再打开配音按场景标记写台词。
6. 要展示手机端，就加一个 `"device": "mobile"` 的片段。

## 背景音乐授权

`assets/music_advertime_cc0.mp3` 是 “Advertime”，作者 Rafael Krux，CC0 1.0（公有领域贡献），可商用，无需署名。来源记录见 `assets/MUSIC_LICENSE.txt`。
如果换成自己的音乐，请确认授权后再使用。

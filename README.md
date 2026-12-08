# VoiceChat Desktop

Windows 角色语音聊天客户端。使用 Python、PySide6 和 SQLite，支持双语文字、本地人设与记忆，以及可选的 Irodori-TTS 语音后台。

## 运行

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

设置页可选择 ChatGPT 订阅、DeepSeek、千问或兼容服务。聊天、服务配置和登录信息使用本地 `data/`，凭据受 Windows DPAPI 保护。可用模型由当前服务与账号决定。

## 本地配置

默认角色支持文字聊天。若使用自己的角色和声音，请将示例分别复制到 `data/roles.json` 和 `data/speech-runtime.json`，然后填入本机路径。相对路径以客户端目录的上一级为起点，也可填写绝对路径。语音后台需要单独的 Irodori-TTS Python 环境、匹配底模和 codec。角色的 `folder/outputs/run` 下需要完整 LoRA 检查点。

可以在 `characters/<角色 ID>/` 提供人设及剧情索引，在 `data/player.json` 设置显示名和读音。自选背景可保存为 `assets/game-background.png`。角色文件、背景、录音和本机数据应保存在忽略的路径中。

开启自动播放且角色已有声音时，对话区保留用户发言并显示「等待回复…」。语音准备好后同时交付双语文字和录音。语音失败或中断后可从历史重试已保存的回复。关闭自动播放时直接显示文字，历史中的语音图标可手动生成。角色配置的 `reference_presets` 可为 `gentle`、`angry` 等语气指定参考音路径，没有可用预设时用该角色的默认参考音。

历史页的「录音管理」显示本地录音、时长及大小，可播放或删除。删除录音会保留对应聊天文字。最小化时生成继续运行。关闭或意外退出后，重新启动会恢复那条语音任务。完整录音直接关联，未完成的录音使用保存的台词、模型和参考音从头合成。录音管理也可手动恢复或放弃中断任务。

设置中的「备份聊天」和「从备份恢复」处理本地聊天与记忆。恢复前自动保存一份原数据库备份。录音是单独的本机文件，转移设备时需另行保存。

右上角可打开「今日来信」和「关系手账」。每天每个角色阶段共用一封来信。未读来信会在主界面随信封从左侧飘入，点击收下后显示在对话区，有绑定声音时开始合成。设置的「数据与来信」可填写生日或开启自动领取。关系阶段按角色和原作阶段分别记录，满足条件后可在手账讨论并确认推进。

设置的「显示」可选背景、日常服装和界面不透明度，并开关立绘。使用自己的图形资源时，可提供 `assets/scene/catalog.json`，或在 `data/scene-catalog.json` 的 `catalog` 字段填写本机目录清单的绝对路径。清单接受安卓目录的 `backgrounds`、`actors` 和 `outfits` 结构。路径需位于相应的素材根目录内。

在聊天场景上右键或按空格可隐藏界面，左键点击场景恢复。输入时空格照常打字，隐藏和恢复界面会保留草稿。

运行回归检查：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

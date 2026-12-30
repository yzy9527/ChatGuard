# ChatGuard

Windows 企业微信防误发工具。在托盘中添加关键词，当前聊天标题命中时，第一次发送会被拦下，留给你两秒钟核对接收人。

## 下载与使用

1. 在本仓库的 **Releases** 页面下载 `ChatGuard.exe`（Windows x64）。无需安装 Python。首次启动解压本地 OCR 模型可能需要几秒。
2. 启动后打开 **黑名单管理**，输入关键词并按 Enter。名单初始为空。示例：添加“星光”后，“星光画室”和“星光读书会”都会命中。可以搜索、删除，修改自动保存。
3. 打开企微聊天，右键托盘盾牌，选择 **校准标题区域**。只框顶部一行会话名称，留出长标题宽度。程序自动探测左侧分界线。
4. 在侧栏收起和展开两种布局中分别选择 **校准发送按钮**，框住发送按钮，避开下拉箭头。未校准的按钮位置没有鼠标保护。调整缩放、窗口布局或升级企微后请重新检查。
5. 默认用 Enter 发送。如果企微设置为 Ctrl+Enter，请在托盘打开配置文件，把 `send_key` 改成 `ctrl+enter`。可在托盘开启当前 Windows 用户登录自启，默认关闭。

## 判断与确认

| 工具栏图标 | 含义 |
| --- | --- |
| 灰色实心盾牌 | 命中名单，要求二次确认 |
| 灰色空心盾牌 | 未命中或标题未识别，直接放行 |
| 三个点 | 正在识别，此时可能直接发送 |
| 带感叹号盾牌 | 校准、定位或拦截状态异常，请核对 |

- 同一会话内，松开后在两秒内再按一次发送键，或再次点击同一位置的发送按钮即可确认。快速双击也可能确认。Esc、其他输入或超时取消待确认状态。工具不会主动代发。
- 只按手动关键词做包含匹配，忽略空白字符。仅聊天标题参与匹配，不检查消息正文。托盘显示最近会话和命中词，切换窗口后保留用于查看。
- 仅支持企微主窗口。OCR 误读、标题截断、切换瞬间、独立窗口、转发和文件弹窗等情况可能漏拦。搜索框和输入法的 Enter 也可能触发提示。请勿依赖它作为唯一的发送保障。

## 数据与隐私

- 在本机检测标题和工具栏位置，使用 Windows 低级键鼠钩子判断发送动作。程序不上传聊天内容，不记录按键、截图或识别出的会话标题。
- EXE 使用 `%LOCALAPPDATA%\ChatGuard` 保存配置及运行日志。更新时退出旧版后替换 EXE，保留本机数据。源码运行使用项目根目录的 `config.json` 和 `logs/`，与 EXE 相互独立。两种版本共用单实例锁。
- 关键词以明文保存在本地 `high_risk_names` 列表。手动保存后约一秒自动重载。请勿分享配置、日志和诊断文件。上传前检查 Git 实际文件列表，避免强制添加被忽略的文件。

## 从源码运行

Windows x64、Python 3.13，在项目根目录用 PowerShell 执行以下命令。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe run.py
```

## 测试与构建

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm ChatGuard.spec
$check = Start-Process .\dist\ChatGuard.exe -ArgumentList '--self-test' -Wait -PassThru -WindowStyle Hidden
$check.ExitCode
```

自检使用临时空配置，初始化管理窗口和离线模型，不连接真实会话。退出码 0 表示成功。

每次推送到 `master` 都会触发 Windows 构建，测试和自检通过后以 `build-运行序号-尝试序号` 为标签创建 Release，附带 EXE 和 SHA-256 校验文件。仓库需允许 Actions 运行及内置令牌写入 Releases。构建产物不需要提交到 Git。

```powershell
Get-FileHash .\ChatGuard.exe -Algorithm SHA256
```

将结果与同一个 Release 的 `SHA256SUMS.txt` 比对。

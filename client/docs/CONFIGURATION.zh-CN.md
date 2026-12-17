<h1 align="center">客户端配置附录</h1>
<p align="center">连接、游戏配置、命令行与提示词</p>
<p align="center"><a href="CONFIGURATION.md">English</a> · <strong>简体中文</strong></p>
<p align="center"><a href="../README.zh-CN.md">客户端首页</a> · <a href="INSTALL.zh-CN.md">安装指南</a></p>

[A. 连接](#connection) · [B. 游戏配置](#games) · [C. 命令行](#command-line) · [D. 运行模式](#modes) · [E. 提示词](#prompts)

<a id="connection"></a>

## A. 连接服务

默认连接同一台电脑的 `http://localhost:8000`：游戏与 Client 在 Windows 中运行，Server 在本机 WSL2 中运行。Windows 可通过 `localhost` 访问 WSL2 内的网络服务，见 [Microsoft WSL 网络说明](https://learn.microsoft.com/en-us/windows/wsl/networking#accessing-linux-networking-apps-from-windows-localhost)。

<details>
<summary>分机部署与连接排查</summary>

- **使用另一台 GPU 主机**：将 `MODEL_BASE_URL` 改为 `http://<服务端地址>:8000`，并确认客户端能访问该主机的监听端口。
- **本机连不上**：先在 WSL2 中运行 `curl -s http://localhost:8000/health`，确认服务已就绪，再在 Windows 中检查同一地址。WSL 网络设置异常时，按上方官方说明检查 localhost 转发或使用 WSL 实例地址。
- **已有配置**：`MODEL_API_URL` 优先于 `MODEL_BASE_URL`。切换部署方式时，应同步更新或清除旧的完整 API 地址。

</details>

**Windows 通过 SSH 连接云端 Server**

将 [`.env.example`](../.env.example) 中的 `SSH_*` 配置填写到 `client/.env`，然后双击 `client/start_ssh_tunnel.bat`，或在 PowerShell 中运行：

```powershell
cd D:\Github\Lumine2\client
.\start_ssh_tunnel.bat
```

脚本始终读取脚本所在目录的 `.env`；也可通过 `-EnvFile "其他配置路径"` 指定文件。`-CheckConfig` 只检查配置，不建立连接。配置值按字面读取，支持单引号、双引号和注释，不执行变量替换或命令。

| `.env` 配置 | 说明 | 默认值 |
| --- | --- | --- |
| `SSH_HOST` | 云实例的 SSH 主机名或 IPv4 地址 | 必填 |
| `SSH_USER` | SSH 用户名 | 必填 |
| `SSH_PORT` | 云平台提供的 SSH 端口 | `22` |
| `SSH_LOCAL_PORT` | Windows 本地转发端口，仅监听 `127.0.0.1` | `8000` |
| `SSH_REMOTE_HOST` | 从 SSH 登录实例访问的 Server 地址 | `127.0.0.1` |
| `SSH_REMOTE_PORT` | Server 监听端口 | `8000` |
| `SSH_PASSWORD` | 密码登录；通过 OpenSSH askpass 读取，不写入进程命令行 | 空 |
| `SSH_IDENTITY_FILE` | 可选的私钥文件；相对路径以 `.env` 所在目录为准 | 空 |

`SSH_PASSWORD` 非空时使用密码登录；留空时使用私钥或 SSH agent，采用非交互认证。真实密码只放入已被 Git 忽略的 `.env`，不要填写到示例文件。脚本只需要 Windows 自带的 OpenSSH Client，无需先安装 Client 的 Python 环境。

隧道建立后会检查 `/health`；云端 Server 尚未启动时会提示，但保持隧道运行。保持终端打开，按 **Ctrl+C** 停止并释放本次启动的 SSH 进程。端口已占用时会显示占用进程 PID，不会终止已有进程。连接断开后重新运行脚本即可。

客户端的 `MODEL_API_URL` 应使用 `http://127.0.0.1:<SSH_LOCAL_PORT>/v1/chat/completions`；修改本地端口时同时更新该地址。SSH 密码和服务 API Key 是独立配置。

### 可选：H.264 帧间压缩

在 Client、Server 各自的 Python 环境中运行 `python -m pip install "av>=14,<17"`（或安装当前目录的 `.[video]` 可选依赖）。更新两端代码并重启服务和客户端。原有 API 地址和 SSH 隧道都可以继续使用。客户端显示 `Frame transport: h264-v1` 才表示启用，`Frame transport: jpeg` 表示仍使用完整 JPEG 请求。

| `client/.env` 设置 | 默认值 | 用途 |
| --- | --- | --- |
| `LUMINE_FRAME_TRANSPORT` | `auto` | 双端可用时自动启用。`jpeg` 强制使用原协议；`h264` 优先请求压缩，不支持时会提示并退回 JPEG。 |
| `LUMINE_H264_CRF` | `26` | 1 至 51。调低保留更多细节，调高降低流量。建议保持分辨率不变，先比较 24、26、28 的任务文字可读性。 |
| `LUMINE_H264_KEYINT` | `30` | 1 至 300，按请求帧数计的最大关键帧间隔。设为 1 可对照逐帧独立编码；场景切换可能提前产生关键帧。 |

首帧、切换任务或画面尺寸、重置或丢失确认后发送独立关键帧。其他帧可引用服务端已确认的画面，同时复用系统提示词。压缩是有损的。日志中的 `processed_frame` 仍是客户端原画面编码的 JPEG，和服务端重建图像可能有细微差异。开关参数修改后需重启客户端。

看每步的 `transport_timing`：`frame_type` 为 `key`、`delta`、`jpeg` 或 `jpeg_resync`，`request_bytes` 为最后一次请求大小，重传时另加 `rejected_bytes`。`request_encode_ms` 包含视频编码或 JSON 打包；`server_timing.frame_decode_ms` 包含云端还原和转 JPEG 时间，已计入 `server_total_ms`。判断是否流畅要比较相邻动作空档，不能只看压缩率。

在 `client/` 下可用 `python bench_frame_transport.py execution_data/原始日志.jsonl --crf 26 --keyint 30` 离线回放带 `system_message` 的原始 Reasoning 日志。需要本仓库的 `server/` 源码、PyAV 和 Pillow，不需要 GPU。回放比较原始请求、逐帧 H.264 和帧间 H.264，后两者的差异包括提示词复用。回放逐帧核对解码后的文字与日志是否一致，`text_frames` 是带文字的帧数。回放输入是历史 JPEG 解码图，实际运行直接编码缩放后的原始像素。PSNR 衡量像素误差，不代表任务成功率。

### 模型服务地址

使用 `--model-api-url URL` 可以为本次运行选择兼容的推理服务。客户端依次检查命令行参数、`MODEL_API_URL` 和 `MODEL_BASE_URL`，最后使用 `http://localhost:8000`。客户端会加载 `client/` 目录和当前工作目录的 `.env`，已有环境变量优先于 `.env`。

三种配置都接受服务根地址、`/v1` 根地址，以及完整的 `/v1/chat/completions` 或 `/chat/completions` 地址。客户端保留反向代理的路径前缀。例如，`https://example.org/lumine/v1/chat/completions` 对应 `https://example.org/lumine/health` 和 `https://example.org/lumine/reset`。旧格式 `https://example.org/lumine/chat/completions` 使用相同的健康检查和重置地址。

设置 `MODEL_API_KEY` 后，客户端为健康检查、重置和推理请求都携带 Bearer 凭据。请填写最终地址，客户端将重定向视为错误。若向非回环 HTTP 地址配置令牌，客户端会发出提示。使用 HTTPS 可以保护传输中的凭据。

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="26%" align="left">环境变量</th>
    <th width="50%" align="left">说明</th>
    <th width="24%" align="left">默认值</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>BASE_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">服务地址</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>http:/<wbr>/<wbr>localhost:8000</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>API_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">服务根地址或完整推理地址，优先于 <code>MODEL_<wbr>BASE_<wbr>URL</code>。</td>
      <td valign="top" style="overflow-wrap: anywhere;">无</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>NAME</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">模型名</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>Lumine2</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>API_<wbr>KEY</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">API Key</td>
      <td valign="top" style="overflow-wrap: anywhere;">无</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>MAX_<wbr>TOKENS</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">单次生成的最大 token 数</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>512</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>TIMEOUT</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">请求超时（秒）</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>60</code></td>
    </tr>
  </tbody>
</table>

设置 `POINTER_CONFINE=0` 可关闭在注入输入期间将鼠标指针尽力限制在所选游戏窗口内的保护（Windows 与 Linux 均支持）。

采样参数（temperature、top-p）由服务端配置。服务需要提供所选推理地址及对应的 `/health`、`/reset`，并在 `/health` 中返回上下文与思考配置。[Lumine API](../../server/docs/API.zh-CN.md)

<a id="games"></a>

## B. 游戏配置

启动时必须读取到配置文件：默认是 `client/` 目录的 `config.json`，也可以用 `--config` 指定其他路径。所有默认值都只写在配置文件里，代码中没有内置默认值。

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="30%" align="left">配置项</th>
    <th width="22%" align="left">位置</th>
    <th width="48%" align="left">说明</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>default_<wbr>instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅顶层（必填）</td>
      <td valign="top" style="overflow-wrap: anywhere;">默认任务指令，替换提示词中的 <code>&lt;instruction&gt;</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅 <code>games.&lt;游戏&gt;</code>（可选）</td>
      <td valign="top" style="overflow-wrap: anywhere;">该游戏的任务指令，覆盖 <code>default_<wbr>instruction</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>default_<wbr>handoff_<wbr>release_<wbr>keys</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅顶层（必填）</td>
      <td valign="top" style="overflow-wrap: anywhere;">默认的批次交接时先松开的按键</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>handoff_<wbr>release_<wbr>keys</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅 <code>games.&lt;游戏&gt;</code>（可选）</td>
      <td valign="top" style="overflow-wrap: anywhere;">该游戏的交接按键，整个替换 <code>default_<wbr>handoff_<wbr>release_<wbr>keys</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>process_<wbr>name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅 <code>games.&lt;游戏&gt;</code>（可选）</td>
      <td valign="top" style="overflow-wrap: anywhere;">游戏进程名，用于自动聚焦窗口；不写则需手动切回游戏</td>
    </tr>
  </tbody>
</table>

优先级：命令行参数（`--instruction`、`--process-name`）> `games.<游戏>` > 顶层。`games` 可以省略；它的键必须与 `prompts/games/` 下的文件名完全一致（不含 `.txt`，`_cn` / `_en` 后缀也要一致，中英文版为独立条目）。名字对不上时只打印警告，该游戏使用顶层默认值。

`process_name` 是任务管理器“详细信息”里的 exe 名，同一游戏的不同版本可能不同，例如原神国服为 `YuanShen.exe`、国际服为 `GenshinImpact.exe`。填写后游戏必须已经打开，否则启动时报错找不到窗口。在 Linux 上，Proton/Wine 游戏沿用同一个 Windows exe 名，原生游戏则填写其二进制文件名，见 [Linux 说明](INSTALL.zh-CN.md#linux)。示例：

```json
{
  "default_instruction": "推进游戏主线剧情",
  "default_handoff_release_keys": ["W", "A", "S", "D"],
  "games": {
    "genshin_impact_cn": {"instruction": "推进游戏主线剧情，逐步探索和解锁地图"},
    "cyberpunk_2077_cn": {"process_name": "Cyberpunk2077.exe"},
    "my_game_cn": {"handoff_release_keys": ["Up", "Down", "Left", "Right"]}
  }
}
```

交接按键（`default_handoff_release_keys` / `handoff_release_keys`）：一批动作执行完、下一批还在推理时，这些按键会立即松开（一般填移动键，避免角色继续走）；其他仍按住的按键最多再保持 100 ms，等下一批接手。下一批已经推理好时，不会提前松开任何按键。按键名与模型动作协议相同（见 `lumine2_client/model/action_protocol.py` 的 `FORMAT_MAPPING`，不区分大小写），例如 `Up`、`Shift`、`Space`、`LB`。

配置项名写错、类型不对或按键名不支持时，启动时会直接报错。

### SOC 实时游戏状态

仓库的 `games.soc_pbs3_cn.soc_observation` 已设为 `true`。用独立参数 `-lumineObservation` 启动支持观察服务的游戏包，然后照常运行 `start_lumine_client.bat`。设为 `false` 或删除该项即可关闭，其他游戏默认关闭。

启用后，推理线程在每次发送截图前读取 `http://127.0.0.1:18765/game/observation`。客户端把局内外状态、界面、任务进度（前 6 个目标）、实际手持、六格快捷栏和按键作为同一轮的文字发给模型。文字会进入模型历史和本地 JSONL 日志。

先更新并重启服务端，再启动客户端。保留 `LUMINE_FRAME_TRANSPORT=auto`。当双端编解码可用，且 `/health` 的 `frame_transports` 包含 `h264-v1`、`h264_user_text` 为 `true` 时，关键帧和增量帧都会携带当轮状态。旧服务端缺少文字支持时，客户端会打印警告并以 JPEG 发送图文。设置为 `jpeg` 可手动关闭压缩。

确认同时生效时，检查同一条执行日志的 `transport_timing.frame_type` 为 `key` 或 `delta`，且 `transport_timing.server_timing.frame_text_bytes` 大于 0。后者是服务端还原出的文字的 UTF-8 字节数。没有状态时为 0，视频压缩继续生效。

查看每步日志中的 `soc_observation.status`。成功时为 `ok`，`text` 是实际附加的文字，`frame_delta_ms` 是游戏采样时间减去截图时间。请求超时（套接字超时 25 ms）、非 200 响应、格式错误、快照超过 300 ms 或与截图相差超过 300 ms 时，该轮只发送截图。连接错误后间隔 1 秒再尝试，不复用旧快照。

<a id="adaptive-handoff"></a>

### 自适应移动续接

可在 `config.json` 顶层设置 `action_continuity`，也可在 `games.<game>` 内单独设置，后者会整体覆盖顶层配置。默认模式 `default` 沿用原来的批次交接按键。`adaptive` 用于短暂延迟，`guarded` 仅在连续直行时逐步延长前进键。两个续接模式都需要配置游戏的 `action_profile`。

`soc_pbs3_cn` 默认使用 `guarded`，只把 `W` 标为 `continuous`。只有每片都按住 W、可同时按 Shift、没有其他按键或滚轮、整批鼠标位移绝对值之和不超过 64，且本次请求不含思考、耗时不超过 1200 ms，才累计直行次数。前 3 批的额外上限分别为 0、100、250 ms，第 4 批起使用该游戏的 `max_extension_ms`（当前 550）。所有阶段都受配置上限和预测返回时刻约束，只保持 W，不延长 Shift 或重复鼠标位移。短按、转向幅度过大、漏掉一批或视觉检查失败后重新计数。

画面变化不能直接表示距目标还有多远。近距离操作容易冲过头时，将游戏内的 `max_extension_ms` 降到 300 或 400，重启 Client。恢复原行为则把该游戏的 `action_continuity` 整项替换为 `{"mode":"default"}`。使用 `--user-mouse-pause-ms 750` 可在 Windows 启用物理鼠标接管。每步日志的 `action_continuity` 会记录直行次数 `forward_streak`、上限 `extension_limit_ms`、实际等待 `extension.duration_ms`（未续接时 `extension` 为 null）和结束原因 `reason`。

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `action_continuity.max_extension_ms` | `180` | `adaptive` 允许 0 至 250，`guarded` 允许 0 至 600 的整数。设为 0 可跳过续接等待。 |
| `action_continuity.visual_feedback` | `true` | `guarded` 必须开启。检查画面是否持续变化，场景突变、停滞、画面过期或前台窗口变化时松键。 |
| `games.<game>.action_profile` | `{}` | 将动作协议中的按键映射为 `continuous`、`pulse`、`model_timed`、`relative_motion` 或 `unknown`。只有明确标记为 `continuous` 的键盘移动键可以续接。 |

在 `guarded` 或 `adaptive` 模式下，给 `action_profile` 加上 `"*": "pulse"`，普通键默认按一次触发，只需配置例外。比如 SOC 的 `Tab`、`B`、`Esc` 和 `N` 自动去重；`W/A/S/D` 标为 `continuous`（`guarded` 只延长 W），`Space`、`V`、`G`、`X`、`H` 标为 `model_timed`，保留模型给出的按键时序，不做跨批去重或额外续按。鼠标按键和左右 Shift、Ctrl、Alt 默认保留原时序。单键配置优先，顺序不限。省略 `*` 时仅对显式标为 `pulse` 的键去重。

`pulse` 只跳过上一批末尾持续到下一批开头的按键，避免把打开背包变成打开后又关闭。模型输出松键后再按，或观察编号不连续时，允许重新触发。日志中 `action_continuity.model_frames` 为原始预测，`executed_frames` 为实际执行的时间片。

续接只保持最后两片动作都包含且仍按住的移动键。其他输入遵循模型时序。收到停止指令、失去焦点、超时、请求失败或收到不兼容的回复时会松键。带内联思考的回复不参与动作延迟估计，收到后松开续接的移动键。

比较不同模式时，用 `action_slices_finished_monotonic` 或 `action_slices_duration_ms` 统计模型六片动作的执行时间。`action_overrun_ms` 也按六片动作计算。`action_finished_monotonic` 标记包含交接在内的工作线程返回时间。自适应续接时长和结束原因记录在 `action_continuity` 中。

<a id="command-line"></a>

## C. 命令行参数

`lumine2-client`、`python run.py` 和 `python -m lumine2_client` 接受相同参数。所有参数都可省略：

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="26%" align="left">参数</th>
    <th width="50%" align="left">说明</th>
    <th width="24%" align="left">默认值</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--model-api-url URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">本次运行的兼容推理服务，优先于 <code>MODEL_<wbr>API_<wbr>URL</code> 和 <code>MODEL_<wbr>BASE_<wbr>URL</code>。</td>
      <td valign="top" style="overflow-wrap: anywhere;">读取环境变量或使用官方本机服务地址</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--game</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">游戏名，即 <code>prompts/<wbr>games/<wbr></code> 下的文件名（不含 <code>.txt</code>）</td>
      <td valign="top" style="overflow-wrap: anywhere;">不传时列出所有游戏供选择</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">任务指令，覆盖 <code>config.json</code> 中的指令</td>
      <td valign="top" style="overflow-wrap: anywhere;">使用 <code>config.json</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--process-name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">游戏进程名（如 <code>GTA5.exe</code>），用于自动聚焦窗口，覆盖 <code>config.json</code> 中的 <code>process_<wbr>name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">使用 <code>config.json</code>；都没有时手动切回游戏</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--window-id</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">要聚焦并控制的已打开游戏窗口的句柄：Windows 上为 HWND，Linux 上为 X11 窗口 ID，可用十进制或 <code>0x</code> 十六进制。供让用户自行选择窗口的启动器使用；此时忽略 <code>config.json</code> 中的 <code>process_<wbr>name</code>。不能与 <code>--process-name</code> 同时使用</td>
      <td valign="top" style="overflow-wrap: anywhere;">按进程名查找窗口</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--start-delay</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">启动后等待多少秒再开始控制游戏</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>5</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--monitor-index</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">截图的显示器编号，从 1 开始；只有一块屏幕时不用设置</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>1</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--max-steps</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">最多推理次数，<code>0</code> 表示持续运行</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>0</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--frame-size</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">模型输入最大分辨率 <code>WxH</code>（如 <code>960x540</code>）或 <code>auto</code>（上限 <code>1920x1080</code>）；小于该尺寸的裁剪窗口不会放大。会覆盖环境变量 <code>LUMINE_FRAME_SIZE</code></td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>1280x720</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--no-crop-window</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">截取整个显示器画面，而不是自动裁剪到当前游戏窗口客户区。仅限 Windows；Linux 始终捕获整个显示器</td>
      <td valign="top" style="overflow-wrap: anywhere;">关闭</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--user-mouse-pause-ms</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">可选：检测到用户物理移动/点击鼠标后暂停代理 N 毫秒（忽略程序注入的 <code>SendInput</code>）；<code>0</code> 表示禁用，启用时推荐 <code>750</code>。仅限 Windows</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>0</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--execution-data-path</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">JSONL 日志路径</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>execution_<wbr>data/<wbr>general_<wbr>game_<wbr>async_<wbr>&lt;时间&gt;.jsonl</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--config</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">配置文件路径</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>client/<wbr></code> 目录的 <code>config.json</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--stop-on-stdin-close</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">标准输入关闭后立即停止并松开所有按键。启动客户端的程序可用这种方式在 Windows 和 Linux 上统一停止客户端；该程序退出时客户端也会停止。需要同时指定 <code>--game</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">关闭</td>
    </tr>
  </tbody>
</table>

截图截的是整块显示器，不是单个窗口；多块屏幕时用 `--monitor-index` 选游戏所在的那块（编号顺序由 Windows 决定，通常 1 是主显示器）。在 Linux 上，Wayland 会话在屏幕共享对话框中选择显示器，`--monitor-index` 不起作用；X11 会话中主显示器编号为 1。

<a id="modes"></a>

## D. 运行模式

评测模式由服务端 `/health` 返回的 `reasoning`（服务端启动参数 `--reasoning` / `--no-reasoning`）决定，客户端不需要传模式参数：

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="28%" align="left">服务端模式</th>
    <th width="22%" align="left">客户端模式</th>
    <th width="50%" align="left">提示词结尾</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>reasoning: true</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Reasoning</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>prompts/<wbr>modes/<wbr>reasoning.txt</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>reasoning: false</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Instant</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>prompts/<wbr>modes/<wbr>instant.txt</code></td>
    </tr>
  </tbody>
</table>

**Reasoning**

Adaptive Thinking：需要重新规划时输出思考与动作，其他帧只输出动作。服务端保留最近 `reasoning_history_rounds` 轮思考；默认 `force_thinking_steps` 与 `action_window_frames` 均为 `120`，连续 119 帧未思考时在第 120 帧强制思考并清空全部动作帧（锯齿式重置）；若关闭强制思考（`--force-thinking-steps -1`）或设为大于 `action_window_frames`，超出的动作帧在窗口内滑动，出现新的思考时清空。响应中必须包含 `reasoning_context`。

**Instant**

只输出动作，不保留历史思考。服务端按 `action_window_frames` 维护最近帧的滑动窗口，满了就淘汰最旧的一帧。请求带 `action_only: true`，由服务端在解码时禁止思考标记，保证只输出动作。

两种模式下 `/health` 都需要提供 `reasoning`、`force_thinking_steps`、`action_window_frames` 和 `max_len`；Reasoning 模式还需要 `reasoning_history_rounds`。配置不符合要求时会在启动时直接报错。

<a id="prompts"></a>

## E. 提示词与新增游戏

系统提示词由两部分组成：

- `prompts/games/<游戏>.txt` 是两种模式共用的部分（模式说明、输出格式、按键和玩法），写到 `**运行模式**`（英文模板为 `**Operating Mode**`）之前为止。内置提示词采用 `<game>_cn.txt` / `<game>_en.txt` 命名（如 `cyberpunk_2077_cn.txt`、`genshin_impact_en.txt`、`spider_man_2_cn.txt`）。
- `prompts/modes/<模式>.txt` 是对应模式的结尾（运行模式、目标，以及 Adaptive Thinking / `reasoning` 模式的历史思考说明）。文件名以 `_en` 结尾时自动匹配英文结尾 `<模式>.en.txt`。

拼接后只替换占位符：`<instruction>` 替换为任务目标，`<history_rounds>` 替换为服务端返回的 `reasoning_history_rounds`。

**新增与自定义提示词：** 新增游戏时，复制 `prompts/games/` 中已有的文件为 `prompts/games/<game>_cn.txt`（或 `_en.txt`），修改按键与玩法部分即可。推荐使 system prompt 的语言与游戏内使用的语言保持一致。你也可以自由添加或修改任意游戏的 system prompt，例如补充游戏背景知识、机制说明、注意事项或游玩策略，来引导模型行为并进一步提升其能力。

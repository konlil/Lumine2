# Freefall 的屏幕流能帮 Lumine2 减少多少等待

**先测上行链路，保留 H.264，优先试验按区域分配画质和按动作选取反馈帧。** 最新一场 720p 实测，采集到动作开始的中位数为 735 ms，其中服务端读取请求体的中位数就有 497 ms。把现有传输改成 WebSocket，仍要搬运相同的图像数据。

本文对照 [Freefall `4ddb9ab`](https://github.com/walidboulanouar/freefall/tree/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee) 和 Lumine2 `1d6162a` 加本地工作区，日期为 2026-12-17。结论来自源码、已有客户端日志和本机离线回放。未运行 Mac 应用，未调用远端 GPU，也未更改运行参数。日志和截图保留在本机，数值只代表这些样本。

## Freefall 的两段传输

| 位置 | 源码里的做法 | 对游戏的启示 |
|---|---|---|
| Mac → Python 服务 | ScreenCaptureKit 默认上限 4 fps、长边 1280、JPEG 质量 0.7、1 秒心跳。按 256×160 网格采样亮度，任一点差值大于 6 就标记变化，发送整幅 JPEG，另发序号、采集时刻和变化矩形。[采集参数](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/app/Sources/FreefallClient/Capture.swift#L36-L58) · [变化检测](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/app/Sources/FreefallClient/FrameGate.swift#L13-L56) · [发送流程](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/app/Sources/FreefallClient/ClientSession.swift#L630-L639) | 变化矩形是元数据。默认 WebSocket 连接的是[本机服务](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/README.md#L219-L236)，与跨公网发送给 GPU 的成本不同。 |
| 普通规划模式 | 服务端[校验 JPEG 与帧序号](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/server/session.py#L504-L555)，[默认缓存 8 帧，每轮取 1 帧](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/config.py#L184-L203)。[从最新画面规划](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/brain/loop.py#L1675-L1704)，模型每写完一条命令就可经检查排队执行。[命令解析和调度](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/brain/loop.py#L1764-L1856) | 采集、取帧、推理、执行各有时序。可以重叠独立工作，必须保留动作依赖。 |
| Live 模式 | [按活动程度限频，到点再取最新帧](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/live/agent.py#L345-L400)。空闲间隔默认至少 [3 秒](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/live/agent.py#L245-L268)。项目的 [Gemini 适配器](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/live/gemini.py#L50-L54)上限 1 fps，`video` 字段装的是 [Base64 JPEG](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/providers/gemini_live.py#L416-L446)。[OpenAI 适配器](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/live/openai.py#L44-L50)设为 0.5 fps，支持带位置的裁剪图。 | 这些是项目自己的策略。低帧率语音交互和 5 Hz 游戏闭环没有相同的时延要求。 |
| 本地执行与反馈 | [确定性命令](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/server/session.py#L1006-L1015)可绕过规划模型。部分控件可经 [Accessibility 直接操作](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/app/Sources/FreefallClient/Executor.swift#L470-L500)。[输入发出后](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/brain/loop.py#L2061-L2092)用[同一客户端时钟判断帧是否反映了动作](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/capture/ring.py#L114-L163)。 | 游戏通常只能看到像素。可借鉴对动作后果的核验，不能假设存在桌面控件树。 |

Freefall 会在[旧目标附近出现变化时拒绝点击](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/app/Sources/FreefallCore/Safety.swift#L205-L246)，也会在[相同区域持续变化且可访问性元素没变时跳过重新规划检查](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/brain/loop.py#L1972-L2040)。后者减少的是额外模型调用，不能据此把战斗中的动态区域视为无关背景。

**如何理解演示中的快。** [官方基准](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/BENCHMARKS.md#L1-L59)以模拟模型和模拟应用离线运行，没有实际网络请求。提前显示鼠标目标后，语音结束到显示目标的中位数从 2,435 降到 2,030 ms，收到点击确认却从 2,460 变为 2,467 ms。这个例子说明提前给反馈改善了观感。它无法证明远程视觉模型已能在 200 ms 内完成游戏决策。

## 本地运行记录里，时间花在哪里

样本取自 2026-12-15 的 7 段非空 H.264 运行日志，共 4,751 个推理完成、已执行、没有输出思考内容的批次。均为 Reasoning 会话，不能当作 Instant 模式。这里只分析客户端记录的耗时，不包含按键注入后游戏渲染到屏幕的时间。

| 模型输入 | 批次 | 请求 KiB 中位数 | 服务端等请求体 ms | 收齐后服务端处理 ms | 采集至动作开始 P50 / P95 ms |
|---|---:|---:|---:|---:|---:|
| 1080×608 | 2,580 | 64.1 | 366.5 | 126.9 | 612 / 1,069 |
| 1280×720 | 2,171 | 79.1 | 427.8 | 138.6 | 687 / 1,426 |
| 其中最近一场 720p，13:43:17 | 155 | 86.5 | 497.0 | 140.6 | 735 / 1,576 |

**大包和卡顿高度相关。** 这 4,751 步中，请求大小和 `body_receive_ms` 的 Pearson 相关系数为 0.989。关键帧只占 520 步（10.9%），却占最慢 238 步中的 236 步。关键帧与增量帧的请求中位数分别是 162.3 与 66.9 KiB，采集至动作开始分别是 1,161 与 614 ms。即使完全解决关键帧尖峰，普通帧仍然慢。

**相近大小的包在不同时段表现不同。** 限定为 1080×608、64 至不足 96 KiB，12 月 14 日 21:07 场的 209 步与次日 12:43 场的 351 步，服务端处理时间中位数为 134 和 133 ms，等请求体却为 1.4 和 429 ms。两组的请求中位数为 72 和 80 KiB。场景、网络和配置都可能不同，不能用跨场次数据推导降低分辨率能省多少时间。

**采集和动作衔接是两件事。** 最近一场取帧时画面年龄中位数为 10.7 ms，采集至发请求 26.8 ms（含 H.264 打包 8.8 ms），收到响应至启动动作 5.2 ms。146 对相邻、均未输出思考的批次中，后一批所用的画面全部采集于前一批动作开始之前，中位提前 14.5 ms。前一批的六片结束到下一批开始的间隔中位数为 520 ms，算上按键续接后，从上一执行任务结束计仍有 519 ms。动作开始时间是[调用 `game.step` 前的时间戳](../client/lumine2_client/run.py#L97-L101)，并非真实首个按键时刻。

这是[现有调度次序](../client/lumine2_client/run.py#L270-L321)的结果。每次先提交下一张观察图，再执行已经返回的动作。直行时可以让推理与执行重叠，按 Tab 打开菜单时，下一次预测却还看不到菜单。窗口[持续采集](../client/lumine2_client/env/windows_desktop.py#L251-L272)，[最新快照会覆盖旧图](../client/lumine2_client/env/game_env.py#L237-L305)，不需要再建一个按顺序消费截图的队列。

**如何读计时。** [服务端读包](../server/sash/server.py#L1962-L1986)从进入处理函数计到读完整个请求体。它受预缓冲、传输和调度影响，不能直接换算公网带宽。[`server_total_ms`](../server/sash/server.py#L2061-L2078)包含图像处理、推理与[历史维护](../server/sash/server.py#L2105-L2130)，其中已含 `frame_decode_ms`。客户端的 [HTTP 耗时](../client/lumine2_client/model/client.py#L246-L302)减去 [handler 耗时](../server/sash/server.py#L2276-L2287)包含收发、隧道或代理等未细分时间，不能直接当作 RTT。上表各列单独取中位数，不能相加。

以最近一场逐行扣除等请求体时间，采集到动作开始的剩余时间中位数仍为 **253 ms**，HTTP 部分剩余 **220 ms**。这只是固定其他耗时的算术对照。要达到 [5 Hz 的 200 ms 节拍](../README.zh-CN.md#L51-L57)，还要缩短链路固定开销与服务端处理，或让上传和上轮推理重叠。节拍达标后仍要单独看动作所依据的画面有多旧。

## 把 Freefall 的办法放进游戏回放

### 只发送变化画面能省多少

用已经记录的 `processed_frame`，分别复现 Mac 端亮度采样和 [Live 的差分算法](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/live/agent.py#L151-L168)。后者将灰度图缩至 160 像素宽，找出差值超过 24 的最小外接矩形，面积小于全图 30% 才有资格裁剪。这里独立测试两道规则，不叠加限频。首帧算全帧，Mac 端按记录时间保留心跳。

| 场次 | 已完成帧 | Mac 规则可跳过 | Live 无变化 | Live 可裁小块 | Live 余下全帧 |
|---|---:|---:|---:|---:|---:|
| 12-15 13:43 | 163 | 1 | 2 | 9 | 152 |
| 12-15 12:43 | 590 | 48 | 71 | 47 | 472 |
| 12-14 21:07 | 5,474 | 1 | 2,051 | 1,640 | 1,783 |

第二种规则在画面变化小的片段很有价值，但在最新一场，变化矩形的面积中位数达到屏幕的 97%。而且日志是已经采样、缩放和压缩过的截图，无法重现连续的原始帧。这些计数只衡量规则的筛选能力，跳过的低变化帧本来就可能很小，跳帧比例不能当作节流比例。

### 同一场游戏，改哪一个变量

用 12-15 13:43 的全部 163 个已完成观察做配对回放，含 8 个输出思考的观察，以保持参考链连续。把日志 JPEG 解成 BGR 后按比例缩放，用 [FrameEncoder.pack](../client/lumine2_client/model/frame_transport.py#L44-L87) 和 [FrameDecoder.restore](../server/sash/frame_transport.py#L60-L92) 依次编解码，逐帧回填参考 ID。PyAV 16.1.0，`keyint=30`。实机直接用缩放后像素编码，所以回放体积与原始网络日志略有不同。

| 离线方案 | 关键帧 | 平均 KiB | P50 KiB | P95 KiB |
|---|---:|---:|---:|---:|
| 1280×720，CRF 22 | 24 | 103.1 | 90.6 | 233.7 |
| 同上，仅追加 `scenecut=0` | 6 | 97.4 | 90.8 | 155.4 |
| 1280×720，CRF 24 | 24 | 81.5 | 68.0 | 196.7 |
| 1280×720，CRF 26 | 24 | 63.2 | 49.6 | 163.3 |
| 1080×608，CRF 22 | 24 | 67.6 | 55.4 | 161.3 |
| 960×540，CRF 22 | 24 | 57.7 | 46.6 | 138.9 |
| 1280×720，CRF 26 加任务栏补图 | 24 | 71.8 | 58.7 | 171.9 |
| 上一行再追加 `scenecut=0` | 6 | 67.0 | 58.7 | 109.9 |

关掉场景切换关键帧主要改善大包尾部。换用 12-14 20:08 的 212 帧重新缩到 720p、CRF 22，P95 只从 137.1 降到 127.6 KiB。应按场景测试画质和突发码量，保留周期关键帧、断链重置和[明确拒绝后的回退](../client/lumine2_client/model/client.py#L263-L290)。`keyint` 是间隔上限，单独调大它不能阻止场景切换提前产生关键帧。

### 优先试验固定任务栏补图

借鉴 Freefall 的区域裁剪，可以对同一帧的不同区域使用不同画质。主画面用 720p CRF 26，另外在编码前从同一幅 720p 图上裁出左侧任务栏，单独编码为质量 95 的 JPEG。服务端先还原主画面，再按原位置覆盖补图，交给模型的仍是一幅全图。与 Freefall 的[局部更新](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/live/agent.py#L378-L400)不同，这里不要求模型凭记忆拼图。

在另一个有标注的 SOC PBS3 样本（12-14 15:51）中，用 449 帧统计体积。按已有标注，对 27 帧中的 115 个任务与进度文字框、836 个字符做配对识别。补图取 `image[181:261, 10:186]`，宽 176、高 80，位置仅适用于该样本布局。OCR 输入统一做 4 倍双三次放大，RapidOCR 识别结果做 NFKC 归一化并去空白。字符错误率为总编辑距离除以标注字数。

| 720p 输入 | 平均 KiB | P95 KiB | 字符错误率 | 整框正确数 / 115 |
|---|---:|---:|---:|---:|
| CRF 22 全图 | 77.2 | 161.0 | 22.97% | 46 |
| CRF 26 全图 | 45.9 | 104.4 | 30.62% | 39 |
| CRF 26 全图 + JPEG 95 补图 | 52.5 | 112.5 | 19.62% | 46 |
| CRF 26 全图 + 无损 PNG 补图 | 68.5 | 134.7 | 17.70% | 48 |

JPEG 补图每帧平均 6.6 KiB。相对整帧 CRF 22，平均体积下降 **32%**，字符错误率下降 **3.35 个百分点**，整框正确数持平。补图在主图完成 JPEG 解码后覆盖，没有再次压缩合成结果。大小只含原请求和每帧补图的二进制数据，不含新协议头。样本含重复文字，只测试了任务栏，主画面其他区域仍承受 CRF 26 的损失。它不能证明模型更会读字、瞄准或完成任务。

按最近 163 帧的平均包大小外推，目标 5 Hz 对应的净上行数据量从约 4.22 Mbit/s 降到 2.94 Mbit/s（含 JPEG 补图），再关场景切换约 2.74 Mbit/s。这个估算没有计入协议成本，实际 5 Hz 时相邻画面也会不同。它适合用作带宽检查，不能换算成确定的加速倍数。

## 现有实现的约束

**两端都在做额外的 JPEG 工作。** 客户端[生成日志 JPEG 和 Base64](../client/lumine2_client/model/inference.py#L137-L164) 后才[用缩放后的原始像素走 H.264](../client/lumine2_client/model/inference.py#L63-L78)。可以把日志编码移到后台，保留异常回退时按需编码的路径。最近一场从采集到发送一共只有约 27 ms，不能靠这一步解决数百毫秒的延迟。

**在哪一步取最新帧。** [h264-v1](../server/docs/API.zh-CN.md#L14-L18) 每次 POST 提交一帧，增量帧依赖上次成功响应的参考 ID。[服务端只允许一轮在途](../server/sash/server.py#L2022-L2046)，并发请求返回 409。该协议[拒绝 `stream: true`](../server/sash/frame_transport.py#L30-L43)，普通 SSE 也会先收齐输出。现有协议下可在编码前覆盖未提交的截图。若将来独立推流，应按序解码参考链，再从完整画面中选最新一帧送入模型，断链时请求关键帧。

**服务端还原主图时可以减少转码。** [FrameDecoder.restore](../server/sash/frame_transport.py#L60-L92) 把 H.264 解成图像，再编码为质量 95 的 JPEG 并转为 Base64。默认路径随后[解开 Base64](../server/sash/server.py#L542-L554)，再[解码 JPEG 并缩放](../server/sash/server.py#L588-L606)。可先试验直接传 RGB 给原有 CPU 缩放逻辑，保留[处理器的插值规则](../server/sash/server.py#L617-L628)。移除 JPEG 会改变输入像素，须验证小字、点击和历史重建。历史需要可独立恢复的同一幅图，不能只存帧差。

**分辨率如何影响推理。** [处理器按像素预算和图块尺寸对齐](../server/sash/vision_preprocess.py#L44-L68)，[视觉 token 数](../server/sash/server.py#L649-L653)由对齐后的网格决定。[单卡 720p 预热网格](../server/sash/engine.py#L2238-L2248)为 44×80，按 [2×2 合并](../server/sash/engine.py#L698)得到 880 个 token。[ViT 最多为两种输入形状缓存 CUDA 图](../server/sash/engine.py#L1450-L1492)，超限的新形状走常规执行。建议预热两档固定尺寸，用[日志中的 `n_image_tok`](../server/sash/server.py#L2130-L2145)核对收益。同尺寸下调高 CRF 可以压缩上传量，但不会减少视觉 token。

**保留动作与历史的一致性。** 服务端需[校验完整动作块](../server/sash/protocol/action_validation.py#L158-L193)，客户端把[鼠标总位移分摊到六个切片](../client/lumine2_client/model/action_protocol.py#L163-L171)，按[默认 30 Hz](../client/lumine2_client/env/game_env.py#L106-L114)执行约 200 ms。[模型回复在返回前已经写入历史](../server/sash/server.py#L2091-L2107)。不能一收到部分 token 就按键。若丢弃过期回复，需要同步处理模型记忆，否则后续推理会把未执行的操作当成已执行。

## 建议按这个次序试验

1. **先单测传输。** 沿用已有 [HTTP Session](../client/lumine2_client/model/client.py#L75)，在同一台 GPU 主机上设置只读完请求体、返回短计时结果的临时端点，避免调用模型或修改历史。交错发送 1、16、64、128、256 KiB 合成二进制数据，每档至少 100 次。对比现用路径与可用的等价受保护路径。记录客户端总耗时、服务端读包时间及其差值，查明等待随大小增长还是来自固定往返。未做此对照前无法把原因归给 SSH、公网或实例带宽。
2. **保留现协议建立基线。** 对同一游戏片段分别跑 720p CRF 22、720p CRF 26 和 960×540 CRF 22。使用已有 [`--frame-size`](../client/lumine2_client/cli.py#L37-L40) 和 [`LUMINE_H264_CRF`](../client/docs/CONFIGURATION.zh-CN.md#L51-L65)。单独测 `scenecut=0`，它需要改编码参数，当前没有该配置开关。先按场次固定尺寸，避免每次切换尺寸都触发关键帧。
3. **把任务栏补图做成可协商的扩展。** 新旧协议分开协商。用同一帧号、坐标、尺寸、长度和校验值绑定主图及补图。先每帧附带以验证效果，再考虑缓存。缓存命中须同时验证区域内容与窗口几何，断链、窗口移动或布局变化时清空。叠加仅作用于本轮模型输入及可重建的历史副本，不能修改 H.264 参考帧。记录真实首键时间，分别统计 HUD、菜单、直行、快速转向和战斗的成功率。
4. **按动作选择下一张图。** 沿用 [guarded 直行与短按去重](../client/lumine2_client/env/action_continuity.py#L115-L181)。直行时保留现有并行。对经配置确认会切屏的 Tab、确认或菜单点击，在实际发出该输入后，用较新的帧号、客户端单调时间与目标区域变化共同判断。等到变化或达到短超时再取最新画面，超时单独记账且不自动重按。它可能增加本轮等待，验收看重复开关菜单和误点击是否减少。焦点丢失、用户接管和停止仍须立即松键。
5. **满足带宽条件后再拆传输和推理。** 试做单独的帧接收器，按序解码后立即确认帧，推理空闲时取最新完整帧。动作消息携带观察编号、帧号和采集时刻。每会话至多一个推理在途，未编码候选只留最新一张。限制未确认的字节量，拥塞时先降码量或采样频率。上传第 N+1 帧与第 N 帧推理可重叠，但单帧自身的传输和推理时间依然存在。

**验收要同时看反应和正确性。** 参考 [Freefall 分阶段计时](https://github.com/walidboulanouar/freefall/blob/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee/src/freefall/clock.py#L1-L15)，对每个场景交错跑基线和候选方案。分别报告采集到首个有效输入、相邻批次启动间隔、续接后空档、输入到首张有效反馈帧的 P50/P95，以及每秒上行字节、关键帧比例、读字与任务成功率。思考、重同步、失败和取消另列。若动作更密但依据的画面更旧，或小字、转向、交互正确率下降，就不能认定改进有效。

<details>
<summary>复算最近一场延迟的 PowerShell 命令</summary>

在仓库根目录运行。需要本机保留的对应日志，其他场次可替换文件名中的时间。最后一行以一批动作的时长作为对照线，超过它会有意触发断言。该检查只反映画面年龄，不能替代相邻动作间隔的测量。

```powershell
@'
from pathlib import Path
from statistics import median
import orjson
import numpy as np

path = next(Path("client/execution_data").glob("*20261215_134317*[0-9].jsonl"))
rows = []
with path.open("rb") as f:
    for line in f:
        r = orjson.loads(line)
        t = r.get("transport_timing") or {}
        if (t.get("frame_type") not in ("key", "delta") or r.get("inference_status") != "completed"
                or r.get("action_status") != "executed" or r.get("reasoning_emitted")):
            continue
        s = t["server_timing"]
        age = 1000 * (r["action_started_at_unix"] - r["observation_captured_at_unix"])
        rows.append([age, s["body_receive_ms"], s["server_total_ms"], t["request_bytes"] / 1024,
                     t["frame_type"] == "key", r["action_target_duration_ms"]])
age, body, server, kib, key, budget = np.asarray(rows).T
tail = age >= np.percentile(age, 95)
print(len(rows), np.percentile(age, [50, 95]).round(1), median(body), median(server),
      int(key[tail].sum()), int(tail.sum()))
assert median(age - budget) <= 0, "capture-to-batch P50 exceeds one action batch"
'@ | & .\client\.venv\Scripts\python.exe -X utf8 -
```

实测输出为 `155 [735.1 1575.8] 497.033 140.642 8 8`，依次是样本数、画面年龄 P50/P95、等请求体和服务端处理的中位数、最慢 5% 中的关键帧数和总数。断言如预期触发。配对回放沿用 [现有离线工具](../client/bench_frame_transport.py#L18-L52) 的编解码和确认顺序，另外允许使用 H.264 日志保存的本地 JPEG 作为源图。原工具本身只接受 JPEG 基线日志。

</details>

<h1 align="center">API 使用指南</h1>
<p align="center">请求格式、动作输出与会话管理</p>
<p align="center"><a href="API.md">English</a> · <strong>简体中文</strong></p>
<p align="center"><a href="../README.zh-CN.md">服务端首页</a> · <a href="INSTALL.zh-CN.md">安装指南</a> · <a href="CONFIGURATION.zh-CN.md">配置附录</a></p>

以下示例在 `server/` 目录执行，需先完成安装并启动服务。

<a id="using-the-server"></a>

## 1. 发送当前帧

服务端维护一个会话及其历史和 KV 缓存。每次请求只需发送**系统提示词和当前用户轮次（一帧）**；`messages` 中更早的轮次会被忽略。

**可选二进制传输 `h264-v1`**：[客户端配置](../../client/docs/CONFIGURATION.zh-CN.md) 中的帧间压缩只用于单帧、非流式请求。默认 JSON 接口继续接受 JPEG。Server 安装 `av>=14,<17` 并重启后，`GET /health` 的 `frame_transports` 会列出 `h264-v1`。

- 同一 POST 地址，`Content-Type: application/vnd.lumine.h264-v1`。请求体为单行 UTF-8 JSON、一个换行字节和一个 Annex B 访问单元。禁用 B 帧和编码等待，每次请求对应一幅图像。JSON 的 `frame_meta` 包含原始 `width`、`height`、二进制部分的 `crc32` 和 `base`。最后一条用户消息保留 `observation_index`，纯图片使用 `"content":[]`。
- 当 `GET /health` 返回 `"h264_user_text":true` 时，关键帧和增量帧都可以携带 `"content":[{"type":"text","text":"实际手持：火把"}]`。只接受一个文字块，文字上限为 16 KiB（UTF-8）。服务端还原后按图片、文字的顺序交给模型。文字只来自当前请求，缺省时不沿用上一帧。响应头 `X-Evaluation-Timing` 的 `frame_text_bytes` 记录解码后的文字字节数。旧服务端需要使用 JPEG JSON 请求发送图文。
- 关键帧包含参数集、完整系统消息和 `base: null`。增量帧仅发送用户消息，`base` 必须与上一次成功响应的 `X-Lumine-Frame-Id` 一致。解码器和缓存提示词归当前单请求槽所有。收到合法帧后恢复完整 JPEG 和系统消息，原来的历史管理和推理逻辑继续使用独立图片。`POST /reset` 清空视频参考状态。
- 仅在推理前拒绝视频帧时返回 `409` 和 `X-Lumine-Frame-Error: resync`；客户端只在这个信号下把同一帧以 JPEG 重发一次。普通繁忙、网络超时或响应丢失不重发这次推理；下一次视频请求从关键帧开始。

在 `server/` 目录准备 `frame.jpg`，等待服务就绪后运行以下示例。[训练时的提示词模板](../sash/assets/default_prompt.txt)需要替换两处占位符：默认模式将 `<thinking_mode>` 设为 `Adaptive Thinking`，`--no-reasoning` 模式设为 `Instant`；`<instruction>` 填写当前任务。

```python
import base64, json, urllib.request
from pathlib import Path

system = (Path("sash/assets/default_prompt.txt").read_text(encoding="utf-8")
          .replace("<thinking_mode>", "Adaptive Thinking")
          .replace("<instruction>", "Find the car."))
frame = base64.b64encode(Path("frame.jpg").read_bytes()).decode()
body = {
    "messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + frame}},
        ]},
    ],
    "max_tokens": 512,
}
request = urllib.request.Request("http://localhost:8000/v1/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
print(json.load(urllib.request.urlopen(request))["choices"][0]["message"]["content"])
```

## 2. 解析回复

回复由可选的思考内容和一组动作构成，动作覆盖接下来的 **6 个 33 ms 时间片**：

```text
<|thought_start|>…<|thought_end|><|action_start|>dx dy wheel<|action_sep|>keys<|action_sep|>…<|action_sep|>keys<|action_end|>
```

`dx dy wheel` 表示六个时间片内的鼠标总位移，每个时间片列出保持按下的按键。`sash.protocol.action_validation.parse_output(reply)` 返回 `(thought, actions)`；回复格式不合法时抛出 `ValueError`。

## 3. 管理会话

系统提示词发生变化、调用 `POST /reset`，或达到空闲超时（默认 10 秒）时，会开始新会话。空闲超时可配置。服务一次处理一个请求，并发请求返回 **HTTP 409**。

<details>
<summary><strong>API 接口与请求选项</strong></summary>

| 接口 / 字段 | 说明 |
|---|---|
| `POST /v1/chat/completions` | OpenAI 风格的对话补全；`stream: true` 使用 SSE，但会先校验完整轮次再发送内容 |
| `max_tokens` / `max_completion_tokens` | 输出 token 预算，默认 512 |
| `action_only` | 设为 `true` 时，本次请求跳过思考；`--no-reasoning` 模式下始终启用 |
| `include_reasoning_context` | 设为 `true` 时，响应包含保留的思考历史；仅用于思考模式 |
| `POST /reset` | 清空当前会话 |
| `GET /health` | 查看引擎、模式、缓存与内核状态 |

`/health` 与启动日志报告 HTTP 服务所在的推理进程（`tp_rank`）使用的显卡，包括 `gpu`（名称）、`gpu_device_index`（进程内 CUDA 或 HIP 设备编号）、`gpu_uuid` 和 `gpu_pci_address`（PCI 域、总线和设备槽位）。运行时未提供 UUID 或 PCI 地址时，对应字段为 `null`。

</details>

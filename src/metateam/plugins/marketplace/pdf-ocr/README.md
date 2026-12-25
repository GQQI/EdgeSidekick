# PDF OCR（Sidekick 插件）

开发者：**EdgeSidekick**

安装后在「设置 → 插件 → PDF OCR」配置 **OCR 服务地址**（例如 `http://127.0.0.1:19080`），启用插件即可。

对话中智能体会调用 `ocr_pdf`，传入本机 PDF 绝对路径，**只返回识别出的正文文字**（`full_text`），不会把完整 `result.json` 塞回对话。

## 工具

| 工具 | 说明 |
| --- | --- |
| `ocr_pdf` | 上传本地 PDF → `/ocr`，返回纯文本 |
| `ocr_health` | 检查 `/health` |

## 安装

1. 上传本目录打好的 `pdf-ocr-1.0.0.zip`（设置 → 插件 → 上传）。
2. 填写 OCR 服务地址并点「验证」。
3. 启用插件后，对智能体说「识别这个 PDF：D:\xxx.pdf」即可。
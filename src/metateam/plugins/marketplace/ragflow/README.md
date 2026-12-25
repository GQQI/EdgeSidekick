# RAGFlow 知识库插件

把 [RAGFlow](https://github.com/infiniflow/ragflow) 0.21.x 接入 Sidekick / Sidekick。支持登录验证、数据集管理、文档上传与切片、切片增删改查、向量检索，以及对话和 Agent 问答。

## 安装

1. 把本目录压缩成 zip（`manifest.json` 在压缩包根目录）。
2. 打开「设置 → 插件」，在「上传插件」中选择该 zip。
3. 在插件详情页填写凭据，点「验证」。
4. 在对话中直接让智能体使用，例如「列出我的 RAGFlow 数据集」。

## 凭据

### 方式一：API Key（推荐）

1. RAGFlow 界面右上角头像 → **API** → 创建 API Key。
2. 插件设置：
   - `RAGFlow 地址`：如 `http://127.0.0.1:9380`（可省略 `/api/v1`）
   - `认证方式`：`API Key`
   - `RAGFlow API Key`：粘贴密钥
3. 点「验证」，应返回「API Key 可用」。

API Key 模式功能完整，包括对话与 Agent。

### 方式二：账号密码（网页登录）

1. `认证方式` 选 `账号密码`，填写 `登录邮箱` 和 `登录密码`。
2. 插件会调用 `/v1/user/login`，按 RAGFlow 网页端相同方式（RSA + Base64）加密密码，再用响应头中的 `Authorization` 令牌调用 `/v1/...` 接口。
3. 需保证 RAGFlow 未关闭密码登录。

该模式覆盖数据集、文档、切片和检索；`ask`、`list_chats`、`create_chat`、`list_agents`、`run_agent` 需要 API Key 模式。每次工具调用都会重新登录一次（插件在独立子进程中运行，不缓存令牌）。

## 工具

| 工具 | 说明 | 认证 |
| --- | --- | --- |
| `login` | 登录 / 验证连接 | 两者 |
| `list_datasets` | 列出数据集（可按名称过滤） | 两者 |
| `create_dataset` | 创建数据集（可配置切片方法 / parser_config） | 两者（parser_config 仅 API Key） |
| `update_dataset` | 修改数据集名称 / 描述 / 切片方法 / parser_config | 两者（parser_config 仅 API Key） |
| `delete_datasets` | 删除数据集 | 两者 |
| `list_documents` | 列出文档与解析状态 | 两者 |
| `upload_document` | 上传本地文件或文本，可自动切片 | 两者 |
| `parse_documents` | 开始异步切片 | 两者 |
| `stop_parsing` | 停止切片 | 两者 |
| `delete_documents` | 删除文档 | 两者 |
| `list_chunks` | 查看文档切片；传 `chunk_id` 时读取单个切片 | 两者 |
| `add_chunk` | 手动新增切片 | 两者 |
| `update_chunk` | 修改切片内容 / 关键词 / 启用状态 | 两者 |
| `delete_chunks` | 删除切片 | 两者 |
| `retrieve` | 知识库语义 + 关键词检索 | 两者 |
| `list_chats` | 列出对话助手 | API Key |
| `create_chat` | 创建对话助手 | API Key |
| `ask` | 对话问答（检索 + LLM） | API Key |
| `list_agents` | 列出 Agent | API Key |
| `run_agent` | 运行 Agent | API Key |

## 典型工作流

上传并切片：

```text
upload_document(dataset_id, file_path="E:/docs/手册.pdf", auto_parse=true)
→ list_documents(dataset_id) 轮询直到 run = DONE
→ list_chunks(dataset_id, document_id) 或 retrieve(question="…", dataset_ids=[…])
```

自定义切片参数（API Key 模式）：

```text
update_dataset(
  dataset_id="…",
  chunk_method="naive",
  parser_config={"chunk_token_num": 512, "delimiter": "\n", "layout_recognize": "DeepDOC"}
)
```

检索：

```text
retrieve(question="如何配置超时？", dataset_names=["产品手册"], page_size=8)
```

对话问答：

```text
create_chat(name="手册助手", dataset_ids=["…"])   # 数据集需已有切片
ask(chat_id="…", question="如何配置超时？")
```

## 注意

- 切片是**异步**的。`parse_documents` 返回后并不代表完成，请用 `list_documents` 观察 `run` 与 `progress`。
- 文档解析依赖 RAGFlow 侧的嵌入模型、解析器与任务队列；插件被 `timeout`（默认 180 秒）限制，超大文件上传可能超时。
- 账号密码模式修改数据集时，RAGFlow 的网页接口要求同时提交名称、描述和切片方法，插件会自动读取当前值补齐。
- 密码模式对 `update_chunk` 只修改启用状态时使用 `/chunk/switch`，避免重新计算向量。
- 删除数据集 / 文档 / 切片不可恢复，智能体调用前会请求用户确认（`readonly: false`）。
- Sidekick 对 `mcp_*` / `plugin_*` 工具 schema 有每轮预算（默认 20 个）。v1.1.0 将插件工具数控制在 20 个，单独启用时不会触发「只注入热门 8 个工具」的搜索模式。若同时启用了其他插件或 MCP 导致总数超过 20，提问时明确说「用 ragflow 插件…」即可把该插件工具固定注入；也可以让模型先调用 `search_tools` 查找工具。

## 兼容性

按 RAGFlow **0.21.1** 的接口实现：

- API Key：`/api/v1/datasets`、`/documents`、`/chunks`、`/retrieval`、`/chats`、`/agents`
- 账号密码：`/v1/user/login`、`/v1/kb/*`、`/v1/document/*`、`/v1/chunk/*`

RAGFlow 后续版本若调整路由或字段，可能需要同步修改 `main.py`。

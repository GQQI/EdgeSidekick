---
name: plugin-author
description: >
  为Sidekick生成或修改可安装的插件包。用户要生成、创建、修改插件，或把工具、助手、页面集成进本平台时调用。
  插件可以只有工具（连接第三方平台），也可以带页面（直接在本平台里打开），或两者兼有。
  不要用于写 SKILL.md 技能。
---

# 生产插件

把用户的任务做成一个能安装进Sidekick、装完就能用的插件，并在本轮装上。这是插件，不是技能。不要调用 `skill_save`。

开始时说明正在使用 plugin-author。然后直接创建草稿、写文件、校验、安装，不要只给方案。

## 执行纪律

- **不要读当前工作区里的 `src/metateam/plugins/...`、`plugins/...` 或 `src/skills/...`。** 用户选择的工作区通常不是 Sidekick 仓库，这些相对路径会反复报错。需要参考时用 `author_read()`（不传参数）列已安装插件和草稿，再按 `plugin_id` 读取；没有参考就按本文规格写。
- **不要在工作区创建 `plugins-out/`、`manifest.json` 或任何插件文件。** 插件草稿由 `author_begin` 创建在应用托管目录中，用 `author_write` 写。
- **不要运行 `python -m pytest`、`npm test` 或用户项目的其他测试。** 插件的唯一校验是 `author_validate`。用户工作区的测试失败与插件无关，不要用它判断插件是否可用。即使 `verification-before-completion` 提示要跑测试，也不要用于插件任务。
- 不要直接写 `data/tenants/**/plugins` 或 `plugins.json`；只用 `author_install`。
- **不要用 `delegate_task` / `delegate_dialogue` 做插件。** 草稿有 `draft_id`，子代理看不到父代理的草稿；委派会把一个包拆成互不相识的几份。插件必须自己按 `author_begin → author_write → author_validate → author_install` 完成。

## 参考已安装插件

`author_read()` → 列出已安装插件和活动草稿。
`author_read(plugin_id="...")` → 查看某个已安装插件的文件结构。
`author_read(plugin_id="...", path="main.py")` → 读取具体文件。

没有参考包时，直接使用下面的 manifest / main.py / ui 规格。

## 选择形态

一个插件可以同时有多种形态，按用户真实需求选：

| 用户想要 | manifest 里声明 |
| --- | --- |
| 连接第三方平台、检索/读写数据，由助手在对话里调用 | `tools`（不要 `ui`） |
| 浮在对话旁边，直接在插件窗口里操作或聊天 | `ui.slots` 包含 `overlay` + `settings` |
| 整页打开、盖住对话区 | `ui.slots` 包含 `activity` + `settings` |
| 页面里操作，也能让助手调用 | `tools` + 上面选中的那一组 `ui.slots` |
| 只在插件详情里做配置 | `ui.slots` 只放 `settings` |

用户要悬浮在页面上、在插件自己的窗口里使用时，**只写 `overlay` + `settings`**。平台会在对话旁边放一块可收起的面板，面板里就是插件页面。这种插件不要写 `activity`。

用户明确要一整页盖住对话区时，才写 `activity` + `settings`。这种插件同样只出现在左侧「插件」列表里，不会在活动栏单独占一栏。不要只放 `settings`，那样只能去设置里找。不要默认把 `activity`、`overlay`、`settings` 三个都写上。

修改已有插件：先用 `author_read(plugin_id=...)` 读取文件，再 `author_begin(plugin_id=...)` 建草稿，用 `author_write` 把需要改的文件写进草稿，最后 `author_install(draft_id=...)`。不要直接改已安装目录或 `plugins.json`。

## 工作流程

1. `author_begin(name="插件名", plugin_id="可选-id")` → 得到 `draft_id`。
2. 用 `author_write(draft_id, path, content)` 逐个写文件：
   - `manifest.json`
   - `main.py`（有 `tools` 时必须）
   - `icon.svg`
   - `README.md`
   - `ui/index.html`（有 `ui` 时必须）
3. `author_validate(draft_id=...)`。有 ERROR 就改文件，再校验。
4. `author_install(draft_id=...)`。安装成功后草稿会自动删除。

草稿目录由应用管理，不在用户工作区里。不要用 `write_file` 写插件文件，也不要 `cd` 到草稿目录执行命令。

## 包里必须有的东西

草稿根目录结构：

```
<draft>/
  manifest.json
  icon.svg
  main.py          有 tools 时必须有
  README.md
  ui/index.html    有 ui 时必须有
```

`id`：`^[a-z][a-z0-9-]{1,31}$`，字母开头。`version` 用 `1.0.0`；要保留旧版本再递增。同一 id + 同一 version 再次安装会替换这一版。

### manifest.json

```json
{
  "schema": 1,
  "id": "example-kb",
  "name": "示例知识库",
  "version": "1.0.0",
  "author": "EdgeSidekick",
  "source": "对话生成",
  "description": "一句话说明这个插件能做什么，以及它连的是哪个系统。",
  "category": "本地工具",
  "tags": ["example"],
  "icon": "icon.svg",
  "entry": "main.py",
  "timeout": 30,
  "network": ["api.example.com"],
  "credentials": [
    {
      "name": "base_url",
      "label": "服务地址",
      "type": "text",
      "required": true,
      "default": "https://api.example.com",
      "help": "只写到主机，不要带密钥。"
    },
    {
      "name": "token",
      "label": "API Token",
      "type": "secret",
      "required": true,
      "help": "在对方控制台创建。插件设置里填写，不要写进代码。"
    }
  ],
  "tools": [
    {
      "name": "list_items",
      "label": "列出条目",
      "readonly": true,
      "description": "List items. Use when the user wants to see what already exists before creating or deleting.",
      "parameters": {
        "type": "object",
        "properties": {
          "query": {"type": "string", "description": "可选过滤"}
        }
      }
    }
  ],
  "ui": {
    "entry": "ui/index.html",
    "slots": ["activity", "settings"],
    "label": "知识库",
    "edge": "right",
    "size": 56
  }
}
```

只有工具时删掉 `ui`。只有页面时删掉 `tools` 和 `main.py`，但页面至少要能完成一件事（见下）。

工具规则：

- `name` 小写蛇形。`description` 用英文写清何时调用，模型靠它选工具。
- `parameters` 是 JSON Schema object。必填放进 `required`。
- `readonly: true` 只用于不改对方数据的调用。创建、更新、删除为 `false`。
- **工具要覆盖用户任务里的真实动作**（列出、读取、创建、修改、删除、检索），不要只留一个回声函数。用户要“调用第三方平台”时，至少声明一个真实 HTTP 动作。
- 需要密钥或地址时写 `credentials`（`secret` / `text` / `select`）。会访问的主机写进 `network`。完全离线则 `credentials` 和 `network` 都用空数组。

### icon.svg

必须有，并在 `icon` 字段指向它。128×128，圆角底，一块主色，一个能看出用途的符号。不要用纯色方块或单个字母代替。

### main.py

每个工具一个同名函数，必须同步，返回 dict/list/字符串，失败抛 `ToolError`。

```python
from sidekick_plugin import PluginContext, ToolError

def list_items(params: dict, ctx: PluginContext):
    base = ctx.require("base_url", "服务地址").rstrip("/")
    token = ctx.require("token", "API Token")
    response = ctx.http.get(
        f"{base}/v1/items",
        params={"q": str(params.get("query") or "")},
        headers={"Authorization": f"Bearer {token}"},
    )
    ctx.raise_for_status(response, "列出条目")
    return response.json()
```

- 用 `ctx.credential` / `ctx.require` 读凭据，不要把密钥写进源码。
- 用 `ctx.http`（httpx）发请求，不要自己 new 一个不设超时的客户端。
- 校验参数长度和类型，非法时 `raise ToolError("人能看懂的原因")`。
- 可选 `validate_credentials(ctx)`，保存凭据时会被调用。
- 不要写 `async def`：runner 只调用同步函数。
- 插件运行在应用自带 Python 环境里，不要假设能 `pip install`。HTTP 用 `ctx.http`，其余用标准库。

### README.md

短说明：这个插件做什么、要填哪些凭据、装好后从哪里打开。

## 页面

页面跑在隔离 iframe 中，宿主会注入 `window.sidekick`。页面不能 `fetch` 本平台的 `/api`，也不能自己带登录令牌；那样会得到 `missing or invalid local token`。

`ui.slots`：

- `overlay`：对话旁边的悬浮面板。`edge` 为 `right` 或 `left`。`chrome` 为 `panel`（默认方卡片）或 `bare`（不套方框）。
- `activity`：从左侧「插件」列表点开后整页替换对话区。不会在活动栏单独占一栏。只有用户要整页时才用。
- `settings`：插件详情里嵌入一块页面，适合配置和状态。

页面是单文件 HTML（样式和脚本内联）。`overlay` 和 `activity` 都放真正能用的界面。打开入口在左侧「插件」列表：点名称，或按该项标出的快捷键。第 1–9 个是 Ctrl+1 至 Ctrl+9，第 10–18 个是 Ctrl+Shift+1 至 Ctrl+Shift+9，第 19–27 个是 Ctrl+Alt+1 至 Ctrl+Alt+9。同一快捷键再按一次就关闭。快捷键按全列表编号，不随翻页改变。超过 27 个从列表点开。插件不要做成活动栏上的独立栏目。没有页面上的加号。外壳、收起、拖动和右下角缩放由平台提供：按住标题栏可拖到页面任意位置，靠近左、右或下边缘会吸附贴边，贴边后仍保持插件自己的宽高，不会撑满整条边，也不能拖出页面被挡住。标题栏可以切换卡片、小窗、圆形、胶囊和圆标。松手后记住位置、大小和样式。页面宽度用百分比，不要写死比面板更宽的像素宽度。

用户要的是角色、动物、吉祥物，或明确说不要长方形（小猫、鱼、形象）时，`ui.chrome` 必须写 `bare`。这时宿主不画方框、标题栏和白底。页面背景保持透明，只放一个铺满视口的 SVG，不要再套卡片、白底 `div` 或标题。按住形象即可拖动。

```html
<style>
  html, body { margin: 0; background: transparent; overflow: hidden; }
  svg { display: block; width: 100%; height: 100%; }
</style>
<svg viewBox="0 0 200 240">
  <!-- 只画形象本身，不要画铺满的矩形底 -->
</svg>
```

对应 manifest：`"ui": {"entry": "ui/index.html", "slots": ["overlay", "settings"], "chrome": "bare", "edge": "right"}`。

```html
<script>
window.sidekick.ready = function (info) {
  document.body.dataset.slot = (info && info.slot) || "";
};
function run() {
  window.sidekick.invoke("list_items", { query: "" }).then(function (result) {
    document.getElementById("out").textContent = JSON.stringify(result, null, 2);
  }).catch(function (error) {
    document.getElementById("out").textContent = error.message || String(error);
  });
}
</script>
```

- `sidekick.invoke(工具名, 参数)`：只调用本插件 `manifest.tools` 里声明过的名字，不要加 `plugin_` 前缀。
- `sidekick.chat(message, history)`：让平台模型按这个插件的身份回一句。`history` 是 `{role, content}` 数组。这不是再开一个智能体。人格放在包内 `persona.txt`。长期事实由工具写到宿主数据目录的 `memory.json`（`facts` 数组，每项有 `text`）；`sidekick.chat` 会把这些事实放进人格提示。数据目录在版本目录外面，升级不会清掉。沙箱里的页面不能靠表单提交来发送，要用按钮的点击和输入框的 Enter 自己调用 `sidekick.chat`。右键菜单也由页面自己画。`sidekick.close()` 收起悬浮面板。
- `sidekick.open()`：请平台展开这块插件的悬浮面板。
- `sidekick.ready` 收到 `{id, name, slot, tools, surfaces}`。

界面要能完成任务。`chrome` 为 `panel` 时要有列表、表单或结果。`chrome` 为 `bare` 时形象本身就是界面，不要再套一块方形面板。

## 校验与安装

文件写完后：

1. `author_validate(draft_id=...)`。
2. 校验通过后 `author_install(draft_id=...)`。
3. 安装返回 `ERROR` 时按原文改草稿再校验、再装；不要改口说已经装好。
4. 用户放弃或草稿不再需要时，`author_discard(draft_id=...)`。

**只调用 `author_install` 安装。** 不要直接写 `data/tenants/**/plugins/`，不要手工改 `plugins.json`，也不要运行 `python -m pytest` / `npm test`。插件的安装校验只有 `author_validate`。

安装前自己核对：

- `icon.svg` 存在，且 manifest 的 `icon` 指向它
- 每个 tool 在 `main.py` 里有同名同步函数，签名是 `(params, ctx)`
- 悬浮在页面上直接使用时，`ui.slots` 是 `overlay` 和 `settings`，不要加 `activity`
- 用户明确要整页盖住对话时，`ui.slots` 才包含 `activity`。入口仍在左侧「插件」列表，不要做成活动栏上的独立栏目
- 页面没有请求 `/api`
- 需要联网的工具已在 `network` / `credentials` 里声明

返回成功后告诉用户：插件名、id、形态（页面 / 悬浮 / 工具）、从哪里打开。

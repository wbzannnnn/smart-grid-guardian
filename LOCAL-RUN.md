# 智电卫士本地启动与验收

从包含 `app.py` 的项目根目录运行。推荐 Python 3.12。Windows 脚本按顺序尝试当前目录的 `.venv`、同级项目 `..\smart-grid-runtime-check\.venv`、系统 `python.exe`。

## 运行

```powershell
# 独立演示数据。已配置密钥时可选择模型查证
.\start-local.ps1 -Demo

# 强制断开模型调用，并更换端口
.\start-local.ps1 -Demo -Offline -Port 8522
```

两条命令任选其一。第一条使用 [本机 8521 端口](http://127.0.0.1:8521/)，第二条使用 [8522 端口](http://127.0.0.1:8522/)。服务只监听本机。停止服务用 `Ctrl+C`。

新机器尚无环境时，先执行以下命令。

```powershell
python -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
```

macOS 或 Linux 上，在已安装依赖的虚拟环境中启动同一入口。

```bash
SMART_GRID_DATA_DIR=tmp/demo python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8521
```

**数据目录** 由 `SMART_GRID_DATA_DIR` 指定。没有设置且未使用 `-Demo` 时，应用沿用 `data/`。其中 `app.db` 存放账号和业务记录，`knowledge.db` 存放规程。首次使用旧目录前，停止旧进程并备份整个目录。首次启动会补齐预审字段、复核表和索引，保留旧记录。测试和演示请优先使用独立目录。

### 前端资源

请从项目根目录启动，确保读取 `.streamlit/config.toml`。登录页和工作台从 `static/transmission-dusk.webp` 读取同一张本地 WebP 背景。这个目录会作为静态资源提供给浏览器，请只放可公开的界面素材，数据库、密钥和票据仍保留在各自的数据目录。若浏览器只显示深蓝底色，更新代码后请先完整重启 Streamlit。

`assets/workspace.js` 提供工作台快捷键与切页过渡，无需 Node.js 或外部 CDN。移动端用页眉左侧按钮展开导航，选择页面后侧栏自动收起。若浏览器禁用了页面增强脚本，也可使用原生侧栏和按钮。

## 模型配置

首选在 **系统配置** 中填写临时密钥并点击 **应用模型设置**，再点 **测试连接**。退出登录后临时配置清除。长期使用可以设置环境变量，或在没有原配置时复制 [.streamlit/secrets.toml.example](.streamlit/secrets.toml.example) 到 `.streamlit/secrets.toml` 并替换占位符。

```toml
DEEPSEEK_API_KEY = "replace-with-a-new-key"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
MODEL_NAME = "deepseek-flash"
DEEPSEEK_THINKING = "disabled"
```

- 会话临时设置优先，其次是环境变量和本机配置。`SMART_GRID_OFFLINE=1` 或 `-Offline` 优先于密钥配置。重启进程以加载文件变更。
- 请求发送至 `https://api.deepseek.com/chat/completions`，`stream=false`。旧配置的 `deepseek-chat` 会自动使用 `deepseek-flash`。快速模式默认关闭思考，启用高强度思考时使用 `thinking.type=enabled` 及 `reasoning_effort=high`。旧的 `LLM_FINAL_DECISION` 不影响预审。
- 模型查证会发送本次输入、必要的检查结果、命中资料标题及选取的规程片段。请先脱敏。个人姓名若直接写在原文里，也会随原文发送。关闭预审或问答的模型开关后，当前任务仅在本地处理。
- 操作票默认保留输入原文。取消 **仅按输入分行保存** 后可由模型整理核对项，票面任务、设备和风险描述会发送至模型。返回步骤被增删或改写时拒绝保存。
- 请不要将真实密钥、业务数据库或导出报告提交到仓库。密钥曾在聊天或公开文件中出现时，建议在服务商控制台轮换。

## 验收

下面以本项目创建的虚拟环境为例。使用同级环境时，将第一条路径改为 `..\smart-grid-runtime-check\.venv\Scripts\python.exe`。

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -X utf8 -m unittest discover -s tests -v
& $python -X utf8 verify_agent.py
```

两条检查默认都不调用外部模型。第一条包含数据库迁移、历史兼容、权限、并发写入、事务回滚、引用、模型异常、PDF 和页面交互测试。第二条输出六行 JSON，覆盖缺项、补充、票据冲突、文本冲突、规程问答和无关问题。失败会返回非零退出码。

已通过环境变量设置 `DEEPSEEK_API_KEY` 时，可另行运行收费的真实模型检查。该命令只读取环境变量，在临时目录使用合成示例及内置条目，不读取业务库。

```powershell
& $python -X utf8 verify_agent.py --online
```

在线验收要求有依据的案例实际调用 `search` 和 `read`，关联票据还要求调用 `compare`。可用 `calls` 检查实际调用顺序，`seconds` 和 `tokens` 分别显示耗时与用量。单次跑通不能代表行业准确率。

## 公开案例

登录后在 **公开案例测试** 中点击 **运行全部公开案例**。这一步在本机运行，不访问官网且不调用模型。若选择 **用模型复测本条**，只会测试当前片段，单次结果与本地批量分开显示。命令行按前文设置 Python 路径后，运行以下命令。

```powershell
& $python -X utf8 verify_public.py
& $python -X utf8 verify_public.py --ids A07 C03 F01
```

需要重新核对网页和 PDF 时，运行 `verify_sources.py`。这会联网读取清单中的公开材料，需要 `pypdf`。项目的依赖文件已包含该包。完整命令、抽测记录和局限见 [公开案例验收报告](PUBLIC-TESTS.md)。

## 常见问题

- **输入了密钥仍显示本地模式**　检查是否使用强制离线开关，确认页面允许模型查证。在系统配置测试连接。
- **查不到本地资料**　检查数据目录和登录角色。管理员可通过“知识库管理 → 导入资料”预览文字版 PDF、TXT、Markdown 或 JSON。字段、限额及升级说明见[知识库说明](knowledge/README.md)。
- **归档失败**　保留当前页面，先下载 JSON。恢复写入条件后点 **重试保存报告**，不会重复计费。遇到票据版本冲突时，须从最新票据重新预审。
- **之前的操作票不见了**　演示数据和旧目录分开，普通操作员只能看到自己的记录。请确认启动参数，避免将演示数据覆盖到旧目录。

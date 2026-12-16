# Windows 本地部署

本方案运行编译后的 Java JAR 和 Vue 静态文件。MySQL、Redis 使用仓库的 Docker Compose；所有服务均绑定本机回环地址。

后端通过 Spring Boot 官方 `tools extract` 提取为应用 JAR 与普通依赖目录后运行，解决 Flowable 在嵌套 JAR 中解析 BPMN XSD 相对引用失败的问题。每个构建按 SHA-256 缓存于 `.local/applications/`，首次提取后自动检查合法流程通过、非法流程被 XSD 拒绝；后续启动复用已验证的文件。

环境要求：JDK 17+、Maven 3.9+、Node.js 20+、npm 10+、Python（本机验证使用 3.13）、Docker Desktop（Linux 容器）和 PowerShell 7.4+。

在项目根目录运行：

```powershell
pwsh -File .\deploy\Start-Local.ps1
```

首次运行会创建 `.env`（随机数据库密码）、全新数据库卷并自动构建缺失的产物。首次下载依赖需要联网。日后启动直接复用已有构建和数据。修改源码后先停止，再重新构建：

```powershell
pwsh -File .\deploy\Stop-Local.ps1
pwsh -File .\deploy\Start-Local.ps1 -Build
```

使用原平台账号和页面验证码登录后，点首页的 **审批助手**，或直接打开 [审批助手](http://127.0.0.1:1024/assistant)。不同员工看到各自的历史。能否查询以及目录中的候选由原业务权限决定。可依次试“列出我可以发起的全部流程”“按名称筛选……”“刚才那项的流程标识是什么”。选定流程并给出实际内容后可保存不完整草稿。可以查询本人草稿、补充或明确清空某个字段，也可以从原平台“申请草稿”继续编辑。对话附件及正式提交尚未开放。

“新建会话”只打开空白页。首条有效消息通过 `POST /assistant/sessions/messages` 接纳时才保存会话，后续沿用原会话消息接口。历史按消息和答复的最近活动时间分组，重命名不改变顺序。条目右侧菜单可重命名或删除会话。排队或处理中的消息需等到结束后再删除。删除会撤销访问，保留申请草稿、事件和写入回执。

本机开发库已按项目范围批准 DeepSeek 的 T2 及 T3 测试数据使用。启动脚本从被 Git 忽略的 `.env` 读取一次配置的 `ASSISTANT_HISTORY_ALLOWED=true`；其他新部署默认关闭模型外发，员工仍能进入助手和查看本人会话。Python 使用当前 Windows 用户保护的 `.local/assistant/deepseek.dpapi`，或启动进程提供的 `DEEPSEEK_API_KEY`。模型接收方、可发送字段与验收边界见 [T3 报告](../docs/verification/travel-expense-assistant/t3.md) 和 [T2 报告](../docs/verification/travel-expense-assistant/t2.md#t2-daily)。日常登录无须运行验收脚本或设置环境变量。

启动脚本默认在 `.local/assistant/venv` 安装 `assistant/requirements.txt`，也可通过 `.env` 的 `ASSISTANT_PYTHON` 复用已安装相同依赖的解释器。检查点沿用 `.local/assistant/checkpoints.sqlite`。已有库按助手迁移的表和列检查后补齐 8.0.6～8.0.10，空库从基线清单初始化。

| 服务 | 本地地址 |
| --- | --- |
| 网页入口 | `http://127.0.0.1:1024` |
| Java 后端 | `https://127.0.0.1:18080` |
| Python 助手 | `https://127.0.0.1:18444` |
| MySQL | `127.0.0.1:13306`，数据库 `approvaplat` |
| Redis | `127.0.0.1:6379` |

停止：

```powershell
pwsh -File .\deploy\Stop-Local.ps1
```

停止脚本仅终止此脚本记录的服务进程及本项目容器，保留数据。重启电脑后再次执行启动脚本。

数据库凭据保存在被 Git 忽略的 `.env`。保留此文件，它必须与已有数据卷使用相同凭据。数据库卷为 `approvaplat-local-mysql-data`；首次初始化严格执行 `sql/baseline-files.txt` 中的正式 SQL。不要对已有数据重复导入基线，也不要删除数据卷。

上传文件、令牌密钥、进程记录、Maven 缓存及日志均在被 Git 忽略的 `.local` 中。排错查看 `.local/logs/backend.out.log`、`backend.err.log`、`frontend.err.log`，数据库日志使用 `docker compose logs mysql`。

这是本机运行配置。公网部署需要另行配置服务器、域名、HTTPS 和正式账号密码；仓库的生产验收边界见根目录 README。

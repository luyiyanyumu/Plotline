<p align="center">
  <img src="web/public/brand/code-agent-mark.png" alt="Plotline 标志" width="76">
</p>

<h1 align="center">Plotline</h1>

<p align="center">在同一个本地工作台中读代码、审查智能体的修改、运行测试和调整前端页面。</p>

[下载 Windows 安装包](https://github.com/luyiyanyumu/Plotline/releases/tag/v0.10.8) · [比较两个版本](#两个版本有什么区别) · [功能预览](#功能预览) · [从源码运行](#从源码运行) · [Docker 部署](#docker-部署)

![打开订单服务源码，在右侧查看智能体的读文件和测试记录](docs/images/plotline-workspace.png)

## 两个版本有什么区别

|  | Plotline 原版 | Plotline Rust 版 |
| --- | --- | --- |
| 智能体执行内核 | TypeScript 实现的 DeepSeek Harness，在 Node.js 中运行 | 原生 Rust 进程负责模型轮次与工具调度 |
| 共用的功能 | Vue 工作台、Monaco 编辑器、Markdown 预览、思维导图、前端设计，以及 Python 后端的模型接入、工具和权限检查 | 同左 |
| Windows 快捷方式 | **Plotline** | **Plotline Rust** |
| 安装版用户数据 | `%LOCALAPPDATA%\Code-agent\data` | `%USERPROFILE%\.code-agent-rust-desktop` |

两个版本可以并排安装。要比较同一项任务，请在两边分别配置同一模型、打开同一项目的两份副本，并使用相同的工具权限。源码层面的执行流程和离线测量条件见 [原版智能体内核](docs/agent-loop.md) 和 [Rust 版说明](docs/rust-edition.md)。

## Windows 安装与更新

适用于 **Windows 10 / 11 x64**，系统需有 **.NET Framework 4.8**。两个版本的完整包都内置 Python、Node.js、Git、WebView2 和 28 个语言服务。安装时会展开约 8.6 GiB 程序文件，升级时还需临时保存新旧文件。所开发项目自己的依赖、构建工具和调试组件按该项目要求安装。

安装或再分发前，请阅读并接受适用于随包第三方运行时的条款。[运行时许可索引](web/public/third-party/runtime-notices/README.txt)

1. 在 [v0.10.8 发布页](https://github.com/luyiyanyumu/Plotline/releases/tag/v0.10.8) 展开 **Assets**，下载 **`Restore-Plotline-Installers.cmd`**，放到有足够空间的文件夹。
2. 在 Windows 资源管理器中双击该脚本。输入 **1** 选择 Plotline 原版，输入 **2** 选择 Plotline Rust。它会从该版本的 GitHub Release 下载所选版本缺少的分卷、核对 SHA-256，并在同一目录合成完整安装程序。

   | 选择 | 合成的可双击安装文件 |
   | --- | --- |
   | 1 · 原版 | `Plotline-Setup-0.10.8-win-x64.exe` |
   | 2 · Rust 版 | `Plotline-Rust-Setup-0.10.8-win-x64.exe` |

   **离线安装**：在联网电脑上预先下载脚本和所选版的全部 `.exe.partNN` 分卷，再一起复制到目标电脑的同一文件夹运行。这里的 `NN` 是连续的卷号。发布页的 `SHA256SUMS.txt` 提供校验值。若脚本提示校验失败，依提示重新下载对应分卷，再继续合并。
3. 双击生成的 **`.exe`**，选择安装位置。默认只为当前 Windows 用户安装。完成后从桌面或开始菜单打开对应的 **Plotline** 或 **Plotline Rust**。
4. 首次使用，在工作台选择项目目录，再打开 **设置 → 模型与连接** 配置模型。看到文件树并能打开项目里的文件，即可开始编辑。模型对话还需要连接可用的模型服务。
5. 更新时先保存项目、退出对应版本，从新版 Release 下载还原脚本，在新的空文件夹生成同一版本系列的新安装包，再覆盖安装。程序和用户数据分开存放，原有项目、会话和配置可以继续使用。[安装路径、校验与卸载说明](docs/windows-installer.md)

## 功能预览

以下截图取自同一份工作台构建。示例项目 Taskboard 使用合成数据。首页右侧的模型回复是离线演示脚本生成的，读文件和单元测试在示例项目中实际执行。

### 写代码、读文档

用 **Ctrl+P** 查文件，**Ctrl+Shift+F** 查代码。Monaco 支持多文件编辑、诊断与代码导航。打开 Markdown 文件会直接看到渲染后的标题、表格和代码块，点 **源码** 可以编辑，点 **预览** 可以切回来。

![Markdown 文件在编辑区直接渲染为目录表、计价约定和代码示例](docs/images/plotline-markdown-preview.png)

### 从思维导图定位代码

按目录、文件和符号浏览项目结构。选中节点后查看代码依据、引用和诊断，再跳到对应源码。已有结构索引可直接浏览，需要模型补充的功能描述会单独显示状态。

![选中订单服务文件后，导图显示来源、符号和引用该文件的测试](docs/images/plotline-project-map.png)

### 用真实页面调前端

从 **前端设计** 打开静态 HTML 入口，或连接已经运行的 Vue、React 等开发服务。在画布中选择元素，用图层和属性面板调整位置、尺寸、布局，再保存样式。需要同时检查 API 与两端日志时，使用顶部的 **联调**。[前后端联调说明](docs/frontend-backend-integration.md)

![在前端设计画布中选中任务卡标题，右侧显示元素路径、位置与尺寸](docs/images/plotline-design-canvas.png)

### 协作、审查与设置

Lead 可以读取代码、调用工具、委派子任务并汇总结果。AI 面板展示工具执行原因和结果，**修改**面板可逐项查看差异。Git、集成终端、运行和调试集中在工作台内。通过 **Ctrl+,** 打开设置，按名称查找主题、编辑器、模型、权限及扩展。[子智能体协作](docs/subagent-runtime.md)

![纯白设置窗口，左侧为分类和搜索，右侧为项目目录、动效和主题](docs/images/plotline-settings.png)

## 从源码运行

适合要改工作台或执行内核的开发者。两版共用 Python 3.11+、Node.js 22.14+、npm 和 Git。Windows 从源码运行 Rust 版还需当前稳定版 Rust 工具链（含 Cargo）和对应的 MSVC C++ 链接工具。只使用 Windows 完整安装包时可跳过本节。

### 1. 获取本次发行的源码

在 **Windows PowerShell 或 macOS / Linux 终端**打开准备存放项目的父目录，逐行执行。后续提到的“仓库根目录”指包含 `pyproject.toml` 和 `package.json` 的 `Plotline` 文件夹。

```sh
git clone --branch v0.10.8 https://github.com/luyiyanyumu/Plotline.git
cd Plotline
```

`git clone` 把给定 HTTPS 地址的仓库下载到本机；`--branch v0.10.8` 选择与安装包对应的发布标签。`cd` 把终端切换到新建的仓库目录。已有这份源码可直接在根目录继续。

### 2. 安装开发依赖并构建工作台

**Windows PowerShell，在仓库根目录**。以下命令假定 Python 启动器 `py` 已安装。若平常使用的是 `python`，第一行也可以用该 Python 3.11+ 解释器创建虚拟环境。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm.cmd ci --ignore-scripts
npm.cmd run build:harness
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

**macOS / Linux 终端，在仓库根目录**。使用系统的 `python3` 和虚拟环境下的 `bin/python`。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
npm ci --ignore-scripts
npm run build:harness
npm --prefix web ci
npm --prefix web run build
```

| 步骤 | 命令的含义与成功标志 |
| --- | --- |
| 创建 Python 环境 | Windows 的 `py -3` 选择已安装的 Python 3；其他系统用 `python3`。`-m venv .venv` 表示运行 Python 的虚拟环境模块，将解释器和依赖隔离到当前目录下的 `.venv`。 |
| 安装后端 | 前缀 `.\.venv\Scripts\` 或 `.venv/bin/` 指向刚创建的解释器。`-m pip install` 用它安装依赖；`-e` 让源码改动直接生效。引号内的 `.` 表示当前项目，`[dev]` 加装测试依赖。 |
| 准备原版内核 | `npm` 是 Node.js 的包管理器，Windows 的 `npm.cmd` 是它的命令入口。`ci` 使用锁文件安装固定版本，`--ignore-scripts` 跳过根目录依赖的安装脚本。`run build:harness` 运行仓库定义的构建任务，生成原版智能体内核。 |
| 构建共用界面 | `--prefix web` 让 npm 在 `web` 子项目工作；先用 `ci` 安装依赖，再用 `run build` 生成页面。看到构建成功且有 `web/dist/index.html` 即可启动。 |

任何一步报错都先停在该步，处理后重试。两套命令任选一套即可。

### 3. 启动并验证

**原版，一台机器、一个端口。** 在仓库根目录运行对应平台的两行命令。示例选择离线模型，首次验证无需提供 API 密钥。

```powershell
# Windows PowerShell
$env:CODE_AGENT_WEB_DIST = (Resolve-Path .\web\dist).Path
.\.venv\Scripts\python.exe -m code_agent.server --provider offline --port 8765
```

```sh
# macOS / Linux 终端
export CODE_AGENT_WEB_DIST="$PWD/web/dist"
.venv/bin/python -m code_agent.server --provider offline --port 8765
```

`CODE_AGENT_WEB_DIST` 指向上一步构建出的页面，使 Python 服务同时提供 UI 和 API。PowerShell 的 `$env:` 向当前终端设置环境变量，括号先执行 `Resolve-Path`，`.Path` 取其绝对路径。macOS / Linux 的 `export` 将变量传给后续进程，`$PWD` 是当前目录，双引号能保留含空格的路径。`#` 开头是注释。`-m code_agent.server` 启动后端模块，`--provider offline` 使用演示模型，`--port 8765` 指定本地端口。服务默认只监听本机。

打开 [工作台](http://127.0.0.1:8765/) 和 [健康检查](http://127.0.0.1:8765/healthz)。前者应显示编辑器，后者应返回 JSON。终端按 **Ctrl+C** 停止。正式接入模型时，在仓库根目录按 `.env.example` 建立 `.env`、填写配置，重新启动时去掉 `--provider offline`。

**Rust 版，Windows PowerShell，在仓库根目录。**

```powershell
& ".\Plotline Rust.cmd"
```

`&` 运行后面引号里的脚本；`.\` 表示当前目录，文件名包含空格所以要加引号。也可在资源管理器中双击同一个文件。脚本复用 `.venv` 和 `web/dist`，首次会通过 Cargo 构建缺少的 Release 引擎、自检，然后打开 [Rust 版工作台](http://127.0.0.1:8775/)。看到“Rust 引擎…自检通过”并能打开文件即启动成功，在这个终端按 **Enter** 结束。源码入口的数据保存在当前用户的 `.code-agent-rust`，与桌面安装版独立。

**开发前端时使用热更新。** 保持原版后端运行，另开终端进入同一仓库根目录，Windows PowerShell 运行下行，macOS / Linux 将开头的 `npm.cmd` 换为 `npm`。

```powershell
npm.cmd --prefix web run dev -- --host 127.0.0.1 --port 5175 --strictPort
```

`run dev` 启动 Vite 开发服务。中间的 `--` 把后面的选项传给 Vite；`--host 127.0.0.1` 只接受本机访问；`--port 5175` 选用前端端口；`--strictPort` 在端口占用时直接提示。打开 [开发页面](http://127.0.0.1:5175/)，其 API 默认转发到 8765。

### npm 发行渠道

也可通过 npm 获取原版浏览器入口，前提是本机具备 Node.js 22.14+ 和 Python 3.11+。在任意目录的 PowerShell 运行下行，macOS / Linux 使用 `npx` 代替 `npx.cmd`。

```powershell
npx.cmd @luyiyanyumu/code-agent@latest
```

`npx` 下载并运行 npm 包，`@luyiyanyumu/` 是发布者命名空间，末尾的 `@latest` 选择 npm 已发布的最新版本。首次启动会准备独立环境并打开本地网页。npm 与 GitHub 桌面发行分别发布，要使用本页 0.10.8 的确定版本请选安装包或对应 Git 标签。[npm 包](https://www.npmjs.com/package/@luyiyanyumu/code-agent) · [npx 使用说明](docs/npx.md)

## Docker 部署

仓库附带的 Compose 部署运行**原版 Node.js 内核**。需要 Docker Engine / Docker Desktop、Docker Compose v2、Node.js 22.14+ 和 npm。以下命令从仓库根目录运行。

1. 先按“安装开发依赖并构建工作台”里的 **四条 npm 命令**构建原版内核与网页。后端 Python 依赖会安装在容器里。
2. 在根目录新建 `.env`，或编辑已有文件。仅本机试用时可设置以下两行。等号左边是变量名，右边是该部署的取值。第一行选择离线模型，第二行将 Web 端口绑定到本机回环地址；默认端口是 8080。若提供给其他人访问，请先启用认证、设定独立管理员密码，并配置 HTTPS 入口。

   ```dotenv
   CODE_AGENT_PROVIDER=offline
   CODE_AGENT_HTTP_PORT=127.0.0.1:8080
   ```

3. 在 **Windows PowerShell 或 macOS / Linux 终端**启动并查看状态。

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

   `docker compose` 使用根目录的 `docker-compose.yml`。`up` 创建或启动应用和 nginx，`-d` 让服务后台运行，`--build` 在启动前构建镜像；`ps` 列出两个服务的状态。打开 [容器中的工作台](http://127.0.0.1:8080/) 和 [容器健康检查](http://127.0.0.1:8080/healthz)。要看启动错误，可运行 `docker compose logs app`，其中 `logs` 查看日志，`app` 是后端服务名。

4. 停止部署时在同一目录运行 `docker compose down`。`down` 停止并移除本次容器与网络；会话、配置和项目保存在名为 `agent-data` 的卷中。容器内的工作台访问容器文件系统，已有宿主机项目需要通过 Compose 的 `volumes` 显式挂载后才能打开。更新对应源码后，重新构建前端和内核，再执行第 3 步。

## 模型与项目数据

| 模型 | 配置方式 |
| --- | --- |
| DeepSeek | 在 **设置 → 模型与连接** 配置，或设置 `CODE_AGENT_PROVIDER=deepseek` 和 `DEEPSEEK_API_KEY` |
| OpenAI 兼容接口 | 选择 `openai_compat`，设置 `OPENAI_BASE_URL`、`OPENAI_API_KEY` 和 `OPENAI_MODEL` |
| 离线演示 | `CODE_AGENT_PROVIDER=offline`，使用预置响应验证界面与工具执行 |

直接从源码启动时，系统环境变量优先于仓库根目录的 `.env`。原版源码和 npx 默认把数据写入当前用户的 `.code-agent`，可用 `CODE_AGENT_HOME` 指定独立目录。Compose 模式从 `docker-compose.yml` 的 `environment` 向容器传值；使用额外的模型变量时，也须在那里声明。会话和项目配置保存在本地，调用外部模型时会发送本次任务所需的上下文。不要把密钥或个人数据提交到仓库。[环境变量示例](.env.example)

## 项目结构

| 目录 | 内容 |
| --- | --- |
| `web/` | 两版共享的 Vue 工作台、Monaco 编辑器和 Markdown 预览 |
| `code_agent/` | Python 服务、模型与工具适配、代码索引、会话与权限 |
| `code_agent/harness/node/` | 原版执行内核的 TypeScript 源码与构建入口 |
| `rust-agent/` | Rust 执行内核和离线对比测试 |
| `desktop/`、`scripts/` | 桌面启动器、安装器、构建与验证脚本 |
| `chat-app/` | 可单独运行的通用对话应用 |

[桌面操作](docs/launcher.md) · [项目任务](docs/work-items.md) · [记忆](docs/memory.md) · [独立对话应用](chat-app/README.md)

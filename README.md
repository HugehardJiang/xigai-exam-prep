# 布谷 (Buugoo) · 习概备考通 —《习近平新时代中国特色社会主义思想概论》离线备考与机考模拟系统

[![CI Quality Gate](https://github.com/HugehardJiang/xigai-exam-prep/actions/workflows/ci.yml/badge.svg)](https://github.com/HugehardJiang/xigai-exam-prep/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-zinc.svg)](LICENSE)

由 **布谷 (Buugoo)** 出品，基于 **BUI 2.0 极简黑白建筑美学（Zinc / Monochrome Architectural UI）** 全面打造的 **布谷 (Buugoo) · 习概备考通**（《习近平新时代中国特色社会主义思想概论》备考与全真机考模拟系统）。纯前端静态构建，支持 **PWA 离线安装**、**Linux 服务器一键部署与平滑升级**、**Docker Compose 容器化部署** 以及 **Windows / macOS / 单文件离线使用**。

覆盖「先背知识点（挖空自测）→ 章节刷题（24 秒配速 + 考点速查）→ 30 分钟全真机考模拟 → 错题本与艾宾浩斯抗遗忘复习」全流程。

---

## ✨ BUI 2.0 架构与设计亮点

- **纯黑白锌色建筑级界面**：采用高对比度 Light（`#FFFFFF` / `#FAFAFA` + `1px` 细线边框）与深邃 Dark（`#000000` / `#09090B`）双主题系统，语义色（Emerald / Rose / Amber）仅用于正误反馈与考情警示。
- **临界阻尼物理动效（Spring Motion）**：引入 BUI `SmoothTabs` 滑动导航胶囊、`RollingNumber` 机械数字滚轮、`Spoiler` 粒子消散挖空背诵遮罩、`HoldButton` 长按防误触确认、`Drawer` / `Dialog` 以及全局 `prefers-reduced-motion` 无障碍适配。
- **高效率刷题工作流**：
  - 多套公开题库智能合并去重，保留跨库来源标记；另设「集大成·极速精选库」覆盖全教材全部知识点。
  - 全教材章节知识点挖空背诵 + 刷题错题直达本节关联考点。
  - 单选/判断答对自动连刷、各小节断点续刷、24 秒单题配速提示、`⌘K` / `Ctrl+K` 全局搜题。
  - 30 分钟全真机考模拟（50 单选 + 10 多选）、最薄弱 Top 3 小节诊断、错题红榜；**双层错题本（「待攻克」+「已掌握 · 曾错」历史档案）**，默认采用 **30 分钟跨时段巩固门槛**（避免瞬时印象误移出）并支持切换「手动掌握」模式，考前可一键全量复盘全部历史错题。
  - **跨设备 6 位云端同步（60 秒阅后即焚）**：在「备份与设置」中生成随机 6 位数字同步码（基于 BUI `VerificationCodeInput`），接收成功或 60 秒到期后服务器立即永久销毁；内置速率限制、弱码过滤、防扫号指数退避锁与全局喷洒熔断保护。

---

## 🚀 Linux 服务器一键部署

支持任意主流 Linux 发行版（Ubuntu / Debian / CentOS / Rocky / Alpine / WSL2），仅需 Python 3 与 `curl`（或 `wget`），**无需在服务器上安装 Node.js 或 Nginx**。

### 1. 一键安装

```bash
# 默认监听 17891 端口（放行 17891/tcp 后即可访问或由反代接入）
curl -fsSL https://raw.githubusercontent.com/HugehardJiang/xigai-exam-prep/main/deploy/install.sh | sudo bash
```

**国内服务器加速（使用 GitHub 镜像前缀）：**

```bash
curl -fsSL https://gh-proxy.com/https://raw.githubusercontent.com/HugehardJiang/xigai-exam-prep/main/deploy/install.sh | sudo bash -s -- --mirror https://gh-proxy.com/
```

**自定义端口 / 非 root 用户态安装：**

```bash
curl -fsSL https://raw.githubusercontent.com/HugehardJiang/xigai-exam-prep/main/deploy/install.sh | bash -s -- --port 3000
```

### 2. 与 `mayuan-exam-prep` 同机安全共存

`xigai-exam-prep` 与 `mayuan-exam-prep` 针对同机并存进行了完整隔离：
- **默认端口隔离**：`xigai-exam-prep` 默认使用 **`17891`**（Docker / systemd / `serve.py` / 宝塔反代模板），本地离线启动脚本默认使用 **`8766`**，不会与 `mayuan-exam-prep`（`19178` / `8765`）冲突。
- **安装目录与 CLI 隔离**：安装至 `/opt/xigai-exam-prep`（或 `~/.local/share/xigai-exam-prep`），注册全局命令 `xigai` 与 systemd 服务 `xigai-exam-prep.service`。
- **遥测与同步存储隔离**：可安全共用同一台服务器上的 Redis（遥测 Key 使用 `xg:` 前缀、云端同步 Key 使用 `xigai:sync:*` 前缀，与 `my:` / `mayuan:sync:*` 完全隔离）与 MySQL（默认独立库 `xigai_telemetry` 及用户 `xigai`）。

### 3. `xigai` CLI 常用命令

```bash
xigai status                # 查看运行状态与访问地址
xigai update                # 一键更新（自动 SHA256 校验，失败自动回滚）
xigai port 3000             # 修改监听端口并重启
xigai rollback              # 回滚到上一版本
xigai uninstall -y          # 彻底卸载并清理
```

---

## 🐳 Docker / Docker Compose 部署

项目内置多阶段构建 `Dockerfile`（Node 22 构建 → `nginx:1.27-alpine` 静态托管与 `/healthz` 探针）：

```bash
git clone https://github.com/HugehardJiang/xigai-exam-prep.git
cd xigai-exam-prep

# 默认映射宿主机 17891 端口，可通过 XIGAI_PORT 自定义
XIGAI_PORT=17891 docker compose up -d --build

# 验证健康状态
curl -fsS http://127.0.0.1:17891/healthz
```

---

## 📥 离线包直接下载（v1.2.1）

前往 [GitHub Releases](https://github.com/HugehardJiang/xigai-exam-prep/releases) 获取各平台免依赖离线包，所有产物均附带 `SHA256SUMS.txt`：

| 适用平台 | 发行包文件名 | 使用方式 |
| :--- | :--- | :--- |
| **Linux 服务器** | `xigai-exam-prep-linux-server-v1.2.1.tar.gz` | 配合 `deploy/install.sh --local-tarball` 离线部署或直接运行 `deploy/serve.py` |
| **Windows** | `xigai-exam-prep-windows-v1.2.1.zip` | 解压后双击 `启动软件_Windows.bat` |
| **macOS** | `xigai-exam-prep-macos-v1.2.1.zip` | 解压后双击 `启动软件_Mac.command` |
| **全平台单文件** | `xigai-exam-prep-offline-singlefile-v1.2.1.html` | 任意现代浏览器直接打开即可离线刷题 |
| **校验文件** | `SHA256SUMS.txt` | 执行 `sha256sum -c SHA256SUMS.txt` 校验完整性 |

---

## 🛠️ 本地开发与质量校验

```bash
# 安装依赖
npm ci

# 代码规范、格式校验、单元测试与构建
npm run lint
npm run format:check
npm test
npm run build

# 题库数据一致性与打包脚本校验
python3 -m unittest scripts/test_data_integrity.py
python3 -m unittest scripts/test_telemetry_engine.py
python3 -m unittest scripts/test_sync_engine.py
bash -n deploy/install.sh
python3 -m py_compile deploy/serve.py deploy/telemetry_engine.py deploy/sync_engine.py scripts/package_release.py
```

---

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。题库与知识点均来自公开可验证的课程复习资料与教材大纲，详见 `raw_sources/SOURCES.md`。

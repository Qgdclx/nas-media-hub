# NAS Media Hub

轻量级、零外部依赖的个人 NAS 媒体与下载聚合控制面板（Self-Hosted NAS Media & Automation Hub）。

基于 **Python 3.12 标准库** + **原生 HTML / CSS / JS** + **纯 SVG 实时图表** 构建，单容器即可将日常 NAS 影音工作流中的检索、查重转存、下载、刮削整理、入库守护、播放代理监控与网络节点测速统一到一个简洁直观的界面中。

---

## 核心功能模块

顶部为 **实时硬件性能仪表盘**（CPU 占用与温度、内存、媒体卷磁盘、实时网卡吞吐与趋势曲线），下方采用 **3×3 功能卡片网格**：

1. **MoviePilot 影视推荐与渐进式检索 (`mp_client.py`)**
   - 聚合豆瓣、Bangumi、TMDB 等 11 个热门榜单，内置海报反代缓存；
   - 全源合并搜索（TMDB / 豆瓣 / Bangumi 自动去重合并 ID）；
   - 原生 **SSE 渐进式流式检索**，实时展示各 PT 站点返回结果与进度，支持站点白名单筛选、空结果自动模糊兜底、结果按画质 / Free / 做种数二次过滤与一键推送订阅/下载。
2. **CMS 智能查重转存 (`cms_client.py`, `dedup.py`)**
   - 批量解析 115 分享链接 / Magnet / ed2k；
   - 转存前自动检索本地云盘视频索引、`.strm` 库与历史转存队列，杜绝重复入库；
   - 支持保存目录配置与转存历史管理。
3. **qBittorrent 下载管理 (`qb_client.py`)**
   - 实时上传/下载速率双曲线、会话与累计流量、分类/状态筛选；
   - 支持批量开始/暂停/汇报 Tracker/改分类/删除、添加磁力与 `.torrent` 文件上传、全局/备用限速与单任务文件进度详情。
4. **`strm-proxy` 播放分流监控**
   - 可视化展示 NAS 本机分片代理与外网纯 `302` 直连计数、302 缓存命中率、内存块占用、403/限流熔断统计与实时请求流；
   - 支持一键分流自检与缓存清理。
5. **媒体库快查 (`dedup.py`)**
   - 毫秒级检索本地媒体库、云盘目录与历史转存记录。
6. **流水线编排与入库守护 (`pipeline.py`)**
   - 针对刮削与 `.strm` 生成的时序竞态问题，实现「等待刮削空闲 → 上传防抖缓冲 → 元数据（NFO/海报）先于 STRM 落盘 → 触发增量同步 → 媒体库入库校验自愈」闭环守护。
7. **VPN 节点测速、订阅管理与 VPS 探针 (`vpn_client.py`)**
   - 对接本地 Mihomo / CrashCore，展示节点红/黄/绿延迟灯、实时延迟与历史曲线；
   - 支持单节点/全节点流式下载测速与自动还原节点；
   - 支持叠加/替换模式管理 Clash 订阅（自动 `CrashCore -t` 校验、备份与热重载回滚）；
   - 支持 NAS 主动拉取（纯 IPv4 VPS 友好）与主动上报双模式轻量 VPS 探针。
8. **媒体抓取与整理模块 (`tissue_client.py`, `mdc_client.py`)**
   - 统一任务状态、日志查看、失败重试与订阅管理。

---

## 架构概览

```mermaid
flowchart LR
    Browser["Web UI (Vanilla JS + Pure SVG)"] -->|HTTP / SSE| Hub["NAS Media Hub (:29529)"]
    Hub --> MP["MoviePilot v2 (TMDB / PT / Subscribes)"]
    Hub --> CMS["Cloud Media Sync (115 Transfer & STRM)"]
    Hub --> QB["qBittorrent WebAPI"]
    Hub --> Proxy["strm-proxy (Local Cache / Remote 302)"]
    Hub --> Pipeline["Pipeline Guardian (CD2 / NFO / DB Verify)"]
    Hub --> VPN["Mihomo / CrashCore + VPS Probe"]
    Hub -.->|"Planned: OpenAPI"| OpenAPI["115 Resource OpenAPI (TMDB Query & RSS)"]
```

---

## 技术特点

- **零第三方依赖**：后端仅使用 Python 3.12 标准库，前端无任何外部 CDN 依赖，内网离线环境秒开。
- **双栈监听**：默认监听 `[::]:29529`，同时兼容 IPv4 与 IPv6 访问。
- **会话安全**：内置密码登录与 30 天 `HttpOnly` 签名 Cookie，不向前端暴露后端敏感令牌。
- **配置解耦**：所有服务地址、目录路径与密码均通过环境变量注入，便于 Docker Compose 迁移。

---

## 快速部署

### 1. 准备配置

```bash
cp docker-compose.example.yml docker-compose.yml
```

按你的 NAS 实际目录与服务端口编辑 `docker-compose.yml`（务必修改 `HUB_PASSWORD`）。

### 2. 构建并启动

```bash
docker compose up -d --build
```

启动后访问 `http://<NAS-IP>:29529` 即可使用。

---

## 主要环境变量

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `PORT` | `29529` | Web 服务监听端口（IPv4/IPv6 双栈） |
| `HUB_PASSWORD` | `changeme` | 面板登录密码（请务必修改） |
| `NAS_DOMAIN` | `nas.example.com` | 可选，用于生成外部链接及代理直连保护规则 |
| `MP_BASE` | `http://127.0.0.1:23001` | MoviePilot v2 后端 API 地址 |
| `MP_DIR` | `/mp-dir` | MoviePilot 配置目录（只读挂载） |
| `CMS_BASE` | `http://127.0.0.1:29527` | CMS 服务地址 |
| `QB_BASE` | `http://127.0.0.1:18080` | qBittorrent WebUI 地址 |
| `PROXY_BASE` | `http://127.0.0.1:29528` | `strm-proxy` 管理接口地址 |
| `CLASH_BASE` | `http://127.0.0.1:9999` | Mihomo / Clash 控制接口地址 |
| `MEDIA_DIR` | `/media` | 本地 STRM 媒体目录挂载路径 |
| `DATA_DIR` | `/data` | 面板持久化数据目录 |

---

## 许可协议

本项目采用 [MIT License](LICENSE) 开源，仅供个人 NAS 自托管学习与使用。

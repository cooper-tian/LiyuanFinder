# 飞牛 NAS 部署荔园寻物通

首选入口为 [https://finder.coopertian.com](https://finder.coopertian.com/)。启用后，访客通过 IPv4 或 IPv6 到 Cloudflare HTTPS 边缘，Cloudflare 再经 NAS 主动建立的 Tunnel 转发至 `cloudflared → http://finder:8000`。FastAPI 同域托管 React，SQLite、上传图片和缓存保存在项目专用命名卷。NAS 不需要公网 IPv4、稳定的公网 IPv6 或入站端口映射；需要能通过至少一种 IP 协议出站连接。无需部署本地大模型。

## 1. 将项目放到 NAS（你操作）

用飞牛文件管理或 SMB，把 `LiyuanFinder` 源码复制到一个独立目录，例如 `/vol1/docker/liyuan-finder`（以实际卷路径为准）。保留 Dockerfile、两个 Compose 文件、模板、`frontend/`、`backend/`、`scripts/`、`knowledge/` 和 `reports/experiment_results.json`。不要上传 Windows 的 `.env`、`keys.txt`、`node_modules`、真实库、上传图片目录或整个父工作区。首次构建要能拉取基础镜像并访问 npm 与 PyPI。

在飞牛 Docker 项目中使用这份独立目录。需支持 Compose 的 `!reset` 标签和 `env_file.required`，建议 Compose v2.24.4 或更新版本。如果图形界面只能读一个文件或无法识别覆盖文件，请在 NAS 项目目录通过终端运行下文的双文件命令，再在飞牛 Docker 面板查看容器。只加载基础文件会启动本地模式。

## 2. 创建 Cloudflare Tunnel（你操作）

1. 登录 Cloudflare，确认 `coopertian.com` 的 DNS 区域已激活。打开 **Networking → Tunnels → Create a tunnel**，选择 Cloudflared，命名为 `liyuan-finder`。
2. 选择 Docker 安装方式，从示例命令中复制 `--token` 后的值。将它放在 NAS 项目的 `CLOUDFLARE_TUNNEL_TOKEN`。无需运行控制台给出的整条 Docker 命令。
3. 在同一 Tunnel 下选择 **Routes → Add route → Published application**。子域名填 `finder`，域名选 `coopertian.com`，服务类型选 **HTTP**，内部服务地址填 **`finder:8000`**。如果界面只有一个 Service URL 字段，则填 **`http://finder:8000`**。保存后检查该主机名的代理 DNS 记录。若已有同名记录，先确认旧用途及如何切换。
4. 确认该主机名有有效的边缘 HTTPS 证书，并用限定 `finder.coopertian.com` 的重定向规则把 HTTP 转 HTTPS。在 Cache Rules 中对该主机名的 `/api/` 和 `/_AMapService/` 路径设置 **Bypass cache**；已有全站强制缓存规则时，也应对该站的 HTML 排除缓存。保留源站 Cache-Control。压缩交给 Cloudflare 边缘；应用只给 Vite 带哈希的静态资源长期缓存，普通 HTML、API、认证和业务图片用 `private, no-store`。

官方参考：[设置 Tunnel](https://developers.cloudflare.com/tunnel/get-started/)、[参数](https://developers.cloudflare.com/tunnel/reference/run-parameters/)、[网络配置](https://developers.cloudflare.com/tunnel/configuration/)、[缓存规则](https://developers.cloudflare.com/cache/how-to/cache-rules/settings/)。

## 3. 填 NAS 环境变量（你操作）

```sh
umask 077
cp .env.nas.example .env    # 仅首次；已有 .env 时保留并逐项补齐
openssl rand -hex 16       # 生成独立的访问口令
openssl rand -hex 32       # 生成独立的会话密钥
```

| 参数 | 怎么填 |
| --- | --- |
| `APP_ACCESS_PASSWORD` | 使用第一条随机值，仅给参加测试的人，公开模式要求至少 16 个字符。 |
| `APP_SESSION_SECRET` | 使用第二条随机值，至少 32 个字符。更新和迁移时保留原值，换值会使已有会话失效，浏览器可能无法回查先前记录。 |
| `CLOUDFLARE_TUNNEL_TOKEN` | 控制台提供的连接令牌，只放在 NAS 的私有 `.env`。 |
| `LIYUAN_FINDER_DEMO` | 默认 0，课堂确实需要 AirPods 演示时改为 1。 |
| `LIYUAN_FINDER_ENABLE_CLOUD` 和百炼变量 | 默认关闭。待站点可访问后，按需设为 1，填 `DASHSCOPE_API_KEY`、地域与可选工作空间。浏览器仍需用户同意。 |
| 高德变量 | 填 `AMAP_JS_KEY`、`AMAP_JS_SECURITY_CODE`、`AMAP_WEB_SERVICE_KEY`。按高德控制台要求配置 Web Key 的实际访问域名。JS Key 会随认证后配置发送给浏览器；安全码和 REST Key 仅在服务端。 |

公网模式将会话 Cookie 固定为 Secure、HttpOnly、SameSite=Lax，关闭 Swagger、ReDoc 和公开 OpenAPI；容器关闭转发头解析，不靠客户端传来的头判断 HTTPS。健康接口仅报告服务状态。业务接口和图片读取使用应用口令门禁。百炼和高德默认全站上游调用上限分别为每分钟 12、60 次（单进程，重启清空计数，配额还应在提供商处设置）。已有照片压缩和照片、录音上传大小限制、WebP 缩略图缓存、已存向量复用；保留任务和消息现有刷新策略。口令、令牌、业务库、照片与备份应限制读权限。避免分享 `docker compose config` 的完整结果或容器环境变量。

公网试用前确认网络服务商、地图服务、个人信息保护及相关备案合规要求。Tunnel 是连接方式，不改变这些义务。

## 4. 启动与验收（你操作）

在 NAS 项目目录执行。函数缩写只在当前终端有效；飞牛的终端或普通 Linux shell 均可使用。

```sh
dc() { docker compose -f docker-compose.yml -f docker-compose.nas.yml "$@"; }
dc config --quiet
dc up -d --build
dc ps
dc logs --tail=80 finder cloudflared
dc exec -T finder python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/api/health',timeout=4).read().decode())"
```

目标是 `finder` 健康、Tunnel 已连接，Cloudflare 控制台显示健康连接器。应用端口只在项目网络内监听。浏览器从手机蜂窝网和另一台设备打开目标 HTTPS 地址，确认出现访问口令页。登录后用合成数据验证提交与刷新；启用百炼后检查站点的麦克风权限并做一次短语音。测试双栈客户端可执行，Windows 请用 `curl.exe`：

```sh
curl -4 -fsS https://finder.coopertian.com/api/health
curl -6 -fsS https://finder.coopertian.com/api/health
```

客户端必须确实有对应协议出站能力。这两条命令验证的是客户端到 Cloudflare 的路径。NAS 到 Cloudflare 的 IP 版本要看 `cloudflared` 日志，两段相互独立。

### NAS 的 IPv6 出站

- 默认维持 cloudflared 的 IPv4 出站与自动传输协议。家庭网络即使没有公网 IPv4，常仍能通过运营商 NAT 用 IPv4 出站。Cloudflare 支持 QUIC（UDP 7844）或 HTTP/2（TCP 7844），不需要开入站端口。
- 若 NAS 只有 IPv6 出站，且 Docker 桥接网络支持 IPv6，设置 `CLOUDFLARE_DOCKER_IPV6=true` 与 `CLOUDFLARE_EDGE_IP_VERSION=6`；双栈均可用时也可设 `auto`。修改网络属性后执行 `dc down`，再 `dc up -d` 让 Compose 重建网络。仅有容器 IPv6 地址还不足以证明有 IPv6 互联网路由。
- Docker 没有 IPv6 但容器有 IPv4 出站时继续使用默认值。若 NAS 只有 IPv6 而容器无可用出站，先联系飞牛文档或维护者启用受支持的项目级桥接 IPv6。另一选择是由同一局域网内有出站能力的设备运行同一 Tunnel，此时需额外设计受限的站点间源站连接；本配置保持项目隔离。百炼、高德、镜像仓库也需要各自可用的出站路径，Tunnel 建连不能替代它们。

### 常见故障

| 表现 | 优先检查 |
| --- | --- |
|域名不能解析，或没有对应的 A/AAAA | 检查 Cloudflare 上的代理记录、发布主机名以及客户端对应协议。不要为 Tunnel 添加 NAS 的 AAAA。 |
| 提示 Tunnel 不可用，如 1033 | 检查控制台连接器、Token、NAS 时间、DNS 和出站 7844。QUIC 经常超时时可临时设 `CLOUDFLARE_TUNNEL_PROTOCOL=http2` 并重建连接器。 |
| 隧道健康，但站点 502 | 检查源站地址是 `http://finder:8000`，两个服务在同一 Compose 网络，且容器内健康请求成功。不要填 `localhost`。 |
| 登录后回到口令页，或麦克风不可用 | 确认实际为 HTTPS、Cookie 可用、没有缓存动态接口，并检查浏览器麦克风权限、云开关与本次授权。 |
| 页面可用但地图或推理失败 | 检查高德域名限制、百炼地域和工作空间、项目开关、供应商配额，以及 NAS 到供应商的出站。优先看页面的本地回退提示和 Network 状态；别把密钥或请求原文贴进日志。 |

## 5. 更新、备份、恢复（你操作）

- 更新时保持同一项目、相同项目名和同一份私有 `.env`。用新源码覆盖代码文件，再执行 `dc up -d --build`。更新连接器镜像时先用 `dc pull cloudflared`，再 `dc up -d`。验证稳定后可在 `CLOUDFLARED_TAG` 填已验证版本。
- `dc stop` 暂停，`dc up -d` 恢复；`dc down` 移除容器和网络并保留卷。别使用 `down -v`。项目专用卷保存 SQLite、上传文件和缓存／会话库；新的空部署不会自动导入 Windows 的业务数据。旧 Compose 项目迁移请显式备份、恢复，避免把新项目的空卷当成旧库已消失。
- 下列示例用应用容器内的 tar 备份三个卷。停服务后再归档，避免 SQLite 正写入。把备份和私有 `.env` 分开保存并限制权限。恢复使用相同的环境参数，在已备份的**空目标卷**上操作，以免混入旧数据。写入前确认项目名及备份文件无误。

```sh
umask 077
mkdir -p nas-backups
dc stop
dc run --rm -T --no-deps finder tar -C /app -czf - data images .cache > nas-backups/finder.tar.gz
tar -tzf nas-backups/finder.tar.gz > /dev/null
dc up -d

# 在新的目标项目中恢复，先构建镜像并确保服务未运行
dc build finder
dc stop
dc run --rm -T --no-deps finder tar -C /app -xzf - < nas-backups/finder.tar.gz
dc up -d
```

## 6. 备用路线

| 路线 | 使用条件 |
| --- | --- |
| A · Cloudflare Tunnel | 现阶段首选。易迁移，无需管理公网入站规则，不依赖腾讯云账户。 |
| B · 橙云代理＋IPv6 AAAA | 需要稳定 DDNS、允许 Cloudflare 通过公网 IPv6 到受控 HTTPS 反代，使用 Full (strict) 并限制源站入站范围。端口只服务应用反代。与 A 同一主机名切换时需更新记录。 |
| C · 公网 IPv4 VPS＋frp＋Caddy/Nginx | 国内体验不佳时考虑。NAS 的 frpc 主动连 VPS 的 frps，VPS 上的反代负责域名和 HTTPS，frp 流量按官方文档加密认证。应用镜像和卷备份继续复用。可选直接把容器迁移到 VPS 或腾讯云并以 HTTPS 反代，设置 `APP_PUBLIC_HTTPS=1`。 |

[frp 官方文档](https://gofrp.org/zh-cn/docs/)。本地 Windows 启动和基础 Compose 仍可独立使用。


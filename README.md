# 荔园寻物通 · 个人 NAS Docker 部署

本仓库保存 cooper-tian 的飞牛 NAS 部署版本。React、FastAPI 与 SQLite 通过 Docker Compose 运行，公网入口使用 Cloudflare Tunnel。

## 首次部署

先阅读 [DEPLOY_NAS.md](DEPLOY_NAS.md)。在独立 NAS 项目目录准备私有配置。

```sh
cp .env.nas.example .env
# 编辑 .env，设置独立的访问口令、会话密钥和 Tunnel Token
docker compose -f docker-compose.yml -f docker-compose.nas.yml up -d --build
```

Cloudflare 公开主机名使用 finder.coopertian.com，Tunnel 内部服务使用 http://finder:8000。
NAS 模式不发布宿主机应用端口，数据、图片和缓存使用命名卷。
首次部署创建空数据库，真实 API 配置、Tunnel Token 和业务数据在 NAS 本地维护。
公网 IPv4/IPv6 验证、更新、备份和回退见部署指南。

本目录从已检查的 NAS 精简包整理，保留运行与构建所需文件。源码中的历史记录兼容能力继续可用。

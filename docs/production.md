# 生产运行

[项目概览](../README.md) · [存储扩展](storage.md) · [开发验证](development.md)

## 部署形态

一个 `geoledger-server` 进程同时提供 HTTP 管理入口和 gRPC。默认 SQLite 将要素、工作区、版本、成员和审计保存在服务端目录；PostGIS 使用外部 PostgreSQL 服务。客户端仅配置服务地址和凭证。

SQLite 适合单机部署和较轻写入，写事务串行；本地可靠磁盘、持久化目录、WAL/FULL synchronous 是运行前提。活动 SQLite 数据目录使用本地可靠文件系统。PostGIS 适合更高并发写入、集中备份与数据库运维。20 个用户的业务目标需要结合实际几何、编辑量和磁盘性能验收。

源码附 [Dockerfile](../Dockerfile)、[Compose](../compose.yaml)、[Compose 生产参考](../deploy/compose.production.yaml)（PostGIS + TLS 网关）和 [systemd 示例](../deploy/geoledger.service)。容器的 `/data` 必须挂载持久化卷。生产环境在可信网关后暴露端口；示例默认对本机开放。

## 本机与 systemd 部署

从仓库根目录构建并运行生产二进制：

```sh
cargo build --release --locked --bins
./target/release/geoledger-server --data-dir ./geoledger-data
```

使用专用操作系统账号，将二进制和 [systemd 示例](../deploy/geoledger.service) 安装到目标机器，按实际路径、用户和环境文件调整 unit。服务的数据目录和凭证文件由运行账号持有。构建平台的工具准备见 [快速开始](getting-started.md#环境准备)。

## 容器部署

```sh
export GL_WEB_SESSION_SECRET="$(openssl rand -base64 48)"
docker compose up --build -d
```

配置使用命名卷 `geoledger-data` 持久化 `/data`，将控制台、HTTP 和 gRPC 分别映射到本机 3000、7881、7882。检查就绪与日志：

```sh
curl --fail http://127.0.0.1:7881/ready
docker compose logs geoledger
```

首次启动后，使用初始化管理员的用户名和密码登录控制台：随机密码保存在 `/data/initial-admin-<id>.json`；显式配置 `GL_ADMIN_PASSWORD` 时使用该值。完成强制改密，再在“API Key”页面创建个人密钥。初始密码不能作为 CLI 的 API Key。把密钥保存到运行命令的主机上的私有文件 `./api-key`，然后验证容器内的 CLI：

```sh
chmod 600 ./api-key
docker compose exec -T geoledger sh -ec '
  umask 077
  key=$(mktemp)
  trap "rm -f \"$key\"" EXIT
  cat > "$key"
  gl --api-key-file "$key" info
' < ./api-key
```

上面的密钥通过标准输入传入，临时文件由容器运行账号创建并在命令退出时删除。长期使用时可只读挂载密钥文件，确保 UID 10001 可读、文件权限为 0600；默认 Compose 不创建 `/run/secrets/geoledger-api-key`。完成改密后删除初始化明文凭证文件，主机上的 API Key 按秘密管理。

统一 `geoledger` 镜像基于固定 digest 的 Alpine 3.24，包含服务端、Web 控制台、`gl`、Node 22、CA 证书、OpenSSL 和 SpatiaLite，以 UID 10001 运行。控制台通过容器内回环地址访问私有 Session HTTP 传输。启动器同时管理两个服务：任一服务意外退出时终止另一个并返回失败；SIGTERM 转发到两个服务，保留后端的优雅关闭过程。健康检查同时验证后端 `/ready` 和控制台 `/api/health`。构建环境与运行环境分别扫描，验证边界见 [发布验收](release.md)。

固定保存 `GL_WEB_SESSION_SECRET`，并将 `GL_WEB_ORIGIN` 设置为用户访问的完整地址。`docker compose down` 停止容器，命名卷按数据保留策略管理。

正式部署使用 Release 的 `geoledger-images.json` 中的完整镜像 digest，避免重新构建产生不同产物。配置下一节的域名、证书和密码后执行：

```sh
export GL_IMAGE='docker.io/zwishing/geoledger@sha256:<发布清单中的摘要>'
docker compose -f deploy/compose.production.yaml pull geoledger
docker compose -f deploy/compose.production.yaml up -d --no-build
```

生产参考中的 CLI 命令同样加上 `-f deploy/compose.production.yaml`。保留本次镜像 digest、源提交、配置和上一次备份；回退程序前确认存储格式与 SDK/控制台调用契约兼容。

### Compose 生产参考

[compose.production.yaml](../deploy/compose.production.yaml) 组合 PostGIS、包含控制台的 GeoLedger 和 [nginx TLS 网关](../deploy/gateway/nginx.conf)，只有网关发布 80/443 端口：

- **PostGIS**：使用官方 `postgis/postgis` 镜像（固定 digest），开启 TLS（最低 TLS 1.2），[pg_hba.conf](../deploy/postgis/pg_hba.conf) 只接受 `hostssl` 加 scram-sha-256，明文连接被拒绝。
- **GeoLedger**：以 `sslmode=verify-full` 和私有 CA 连接 PostGIS。根文件系统只读，只有 `/data` 卷可写。启用按身份和按 IP 的限流，并信任网关传入的 `X-Forwarded-For`。
- **控制台**：与业务服务运行在同一容器，通过回环地址访问私有 Session HTTP 传输。
- **网关**：负责 TLS、HSTS、HTTP→HTTPS 跳转、请求 ID 透传和边缘限流。
- **资源与健康检查**：每个服务都设置了 CPU/内存上限和健康检查，并按 `service_healthy` 顺序启动。

```sh
scripts/make-test-certs.sh deploy/tls        # 评估用私有 CA；生产放入同名的正式证书
export GL_ADMIN_USERNAME=admin
export GL_DB_PASSWORD=$(openssl rand -hex 32) GL_DB_APP_PASSWORD=$(openssl rand -hex 32) GL_WEB_SESSION_SECRET=$(openssl rand -base64 48)
docker compose -f deploy/compose.production.yaml up -d --build
```

上线前需要完成以下配置：

- **域名**：把 `nginx.conf` 中的 `api/grpc/console.geoledger.example` 和 `GL_WEB_ORIGIN` 改为实际域名。`deploy/tls/` 中需要有以下文件：
  - `ca.crt`：PostGIS 证书的签发 CA。
  - `gateway.crt`/`gateway.key`：覆盖三个域名的网关证书。
  - `postgis.crt`/`postgis.key`：SAN 为 `postgis` 的数据库证书。
- **管理员凭证**：首次随机密码写入数据卷 `initial-admin-<id>.json`（0600），日志提示路径。登录后必须改密。显式设置 `GL_ADMIN_PASSWORD` 时不生成明文文件。
- **身份认证**：Console 使用用户名密码或 API Key 登录；SDK 使用 API Key。用户与 Session 在共享数据库管理。
- **端口**：`GL_GATEWAY_BIND`、`GL_GATEWAY_HTTPS_PORT`、`GL_GATEWAY_HTTP_PORT` 用于调整网关发布的地址和端口。
- **数据库角色**：新数据库由 `geoledger_admin` 初始化，服务使用独立的 `geoledger_app` 非超级用户。`GL_DB_PASSWORD` 与 `GL_DB_APP_PASSWORD` 分别配置两者密码。已有数据库由 DBA 创建运行角色，并只授予版本表 schema 和指定纳管表所需权限；业务表所有者角色的授予范围由 DBA 审核。初始化脚本只在新卷执行。
- **备份**：PostGIS 按下文 [备份与恢复](#备份与恢复) 使用 `pg_dump` 或 WAL 归档。逻辑导出命令为 `docker compose -f deploy/compose.production.yaml exec geoledger geoledger-server export --output /data/export.jsonl`。

TLS 网关与 PostGIS 的既有独立部署演练已在 Docker Engine 29 上验证：`gl` 经网关以 TLS 访问 gRPC；HTTPS API 返回 HSTS 和请求 ID；HTTP 跳转到 HTTPS；PostGIS 拒绝明文连接；只读容器内的导出与校验成功。

### 约 20 人、单实例的上线放行清单

隔离测试与目标机器的验收分开记录；目标机器准备完成前，不将以下项目标为已通过。使用最终镜像及受限 PostGIS 角色，在对外开放前完成：

| 项目 | 操作与放行依据 |
|---|---|
| 产物 | 记录 Release、镜像 digest、源提交与存储格式；容器版本和 revision 标签必须对应发布清单。 |
| 域名与 TLS | 配置三个正式域名、网关证书、PostGIS CA 和固定会话密钥；验证 HTTPS/gRPC 成功、错误 CA/主机名失败、PostGIS 明文连接被拒绝。 |
| 身份 | 管理员首次改密；创建普通编辑者和只读成员；验证越权被拒绝、Key 撤销和退出登录生效；移除初始化明文文件。 |
| 业务 | 两个用户修改同一要素产生可审阅冲突；原请求重试只形成一次发布；分页无重复遗漏；重启后读取历史、HEAD 和审计一致。 |
| 真实数据 | 先用隔离环境执行 `benchmark_incremental.py` 的真实夹具测量，按 [性能说明](performance.md) 记录 20 并发下的首次发布、重放、内存、磁盘/WAL 和持续运行情况。不得向生产数据库写入测试夹具。 |
| 备份恢复 | 定时 `pg_dump -Fc` 或数据库备份系统，将备份加密保存到异机/对象存储；在另一台隔离机器恢复数据、源表、角色和凭证状态。记录约定 RPO/RTO 与实际备份时间、恢复耗时，核对 HEAD、审计与发布收据。 |
| 告警 | 部署 [指标抓取](../deploy/monitoring/prometheus-scrape.example.yaml) 和 [告警规则](../deploy/monitoring/prometheus-rules.yaml)，配置接收人并实际触发服务不可达告警；主机监控另覆盖磁盘/WAL、备份失败和备份过期。记录收到通知的时间。 |
| 负责人 | 记录值班联系人、备份恢复负责人、证书到期提醒、回退步骤及本次验收签署人，再开放正式用户访问。 |

最终验收记录应包含机器资源、真实数据规模和几何类型、并发量、运行时长、错误与延迟、备份位置和恢复结果。CI 中的 5 分钟点要素负载不替代该记录。

## 配置

| 环境变量 / 参数 | 默认 / 用途 |
|---|---|
| GL_STORAGE / --storage | sqlite；可选 postgis |
| GL_DATA_DIR / --data-dir | ./geoledger-data |
| GL_DATABASE_URL / --database-url | PostGIS 连接串，只在 postgis 模式使用；TLS 参数见 [安全配置](security.md#postgresql-tls) |
| GL_DATABASE_ALLOW_PLAINTEXT | 允许对非回环主机使用 sslmode=disable，默认 false |
| GL_HTTP_LISTEN / --http | 127.0.0.1:7881 |
| GL_GRPC_LISTEN / --grpc | 127.0.0.1:7882 |
| GL_TLS_CERT / GL_TLS_KEY / GL_TLS_CLIENT_CA | 服务端 TLS 与 mTLS，见 [安全配置](security.md#传输加密) |
| GL_RELOAD_INTERVAL_SECS | TLS 证书文件检查间隔，默认 10；SIGHUP 立即加载 |
| GL_HEALTH_LISTEN | 可选明文探针监听地址，只提供 /health 与 /ready |
| GL_MAX_CONCURRENCY | HTTP 与 gRPC 共用执行槽，默认 20 |
| GL_REQUEST_TIMEOUT_SECS | 单次操作期限上限，默认 30 |
| GL_MAX_REQUEST_BYTES / GL_MAX_RESPONSE_BYTES | 编码请求与响应预算，默认各 67108864 字节 |
| GL_REQUEST_MEMORY_BYTES / GL_RESPONSE_MEMORY_BYTES | 并发传输的编码字节预留预算，默认各 268435456 字节；JSON/原生分配额外计入部署容量 |
| GL_DB_POOL_SIZE | PostgreSQL 连接上限，默认 20 |
| GL_DB_STATEMENT_TIMEOUT_SECS / GL_DB_LOCK_TIMEOUT_SECS | PostgreSQL 语句与锁等待期限，默认 30 / 10 |
| GL_RATE_LIMIT_SUBJECT_RPS / _BURST | 每个身份的持续速率与突发量，默认 0（关闭）/ 50 |
| GL_RATE_LIMIT_IP_RPS / _BURST | 每个客户端 IP 的速率与突发量（认证前检查），默认 0（关闭）/ 100 |
| GL_TRUST_FORWARDED_FOR | 以 X-Forwarded-For 最右侧地址作为客户端 IP，仅在可信网关后开启，默认 false |
| GL_SHUTDOWN_DRAIN_SECS | 收到停止信号后保持服务、/ready 返回 503 的秒数，默认 0 |
| GL_SHUTDOWN_TIMEOUT_SECS | 关闭监听器后等待在途请求的上限，默认 30 |
| GL_PROJECT_CREATION / --project-creation | `anyone`（默认）或 `admins`：仅平台管理员可创建项目 |
| GL_MAX_PROJECTS_PER_SUBJECT / --max-projects-per-subject | 每个身份拥有（owner 且未删除）的项目上限，默认 0 表示不限；管理员不受限 |
| GL_DATA_TIMEOUT_SECS | backup、export、import、verify 命令的期限，默认 3600 |
| RUST_LOG | geoledger_server=info,geoledger_engine=info，结构化 JSON 日志 |

启动时校验显式配置，确保使用指定存储和身份文件。新库直接初始化为格式 19；已有库通过当前格式校验后开始服务。新版本部署使用匹配格式的数据目录，操作步骤见 [存储格式](#存储格式)。

根目录 [.env.example](../.env.example) 提供当前服务配置模板，列出服务端和 `gl` 的全部 `GL_*` 参数及默认值，[check-env.py](../scripts/check-env.py) 在 `check.sh` 中校验它与代码一致。本机二进制从进程环境读取变量，部署时通过 shell、systemd EnvironmentFile 或秘密管理系统注入；Compose 从 `.env` 读取控制台 origin 和会话密钥。原生 Web 使用自己的 `web/.env.local`。

## 身份与网络

初次启动幂等创建数据库管理员；密码、API Key 与 Session 生命周期见 [安全配置](security.md)。

公网访问使用服务端 TLS（`GL_TLS_CERT`/`GL_TLS_KEY`，可选 mTLS）或 TLS 网关：HTTP 转发到 HTTP 监听器；gRPC 网关保持 HTTP/2 并转发到 gRPC 监听器，参考 [nginx.conf](../deploy/gateway/nginx.conf) 与 [Caddyfile](../deploy/gateway/Caddyfile)。SDK 的 https 地址启用服务器证书验证；http 地址只用于回环主机，其他主机需要显式开启明文。凭证通过秘密管理注入；浏览器使用只含随机会话 ID 的加密 HttpOnly Cookie，数据库保存 Session 摘要和有效期，BFF 不保存登录密码或 API Key。代理通过过滤认证头和请求体日志保护凭证。

PostGIS 使用专用非超级用户，只授权独立数据库；管理员安装扩展后让服务账号创建应用表。默认 `sslmode=verify-full`，跨主机数据库连接校验证书链与主机名。每个实例用于业务的数据库连接名额由 `GL_DB_POOL_SIZE`（默认 20）约束；超时连接在确认 ROLLBACK 完成或原后端已消失之前仍占用名额。清理不确定时名额隔离并报警，避免用新连接无限替代仍在执行的旧会话。每个池最多额外建立一个串行恢复探测连接，用原 PID 和 backend_start 验证会话身份；连接故障排查应为该控制连接预留容量。数据库和网关连接预算按实例数计算。

## 容量规划

- HTTP 与 RPC 共用 `GL_MAX_CONCURRENCY` 个执行槽（默认 20），耗尽时明确返回繁忙（429）。
- 默认操作期限 `GL_REQUEST_TIMEOUT_SECS`（30 秒）；RPC 可缩短期限。PostgreSQL 单语句与锁等待期限可配置（默认 30 / 10 秒），同时受总期限约束；SQLite 锁等待服从剩余总期限。
- 速率限制按身份和客户端 IP 使用令牌桶，超限返回 429 与 `Retry-After: 1`。部署在网关后时，在网关限速（参考 [nginx.conf](../deploy/gateway/nginx.conf) 的 `limit_req`），或开启 `GL_TRUST_FORWARDED_FOR` 让服务按真实客户端地址限速。
- 单个编码请求与响应默认分别限 64 MiB，接收与响应的总预留预算默认各 256 MiB，四个预算参数可配置；单个 Feature 受请求/响应总预算约束，最多 256 个属性；空间坐标为 数据集声明的 CRS，XY/XYZ。
- 每批 Save 最多 100 条修改，单工作区不设累计要素数量上限。批量导入分批保存，发布仍为原子事务；实际容量受可用资源与请求期限影响，客户端为每次发布保留独立请求 ID。
- 列表默认 100、最多 1000 条；结果同时服从响应字节预算，复杂几何可降低页大小以控制客户端内存。
- 磁盘预算覆盖原始要素、历史、索引、WAL、审计与备份，按数据增长和保留策略预留空间。

容量验收结合当前存储格式、几何类型、历史深度、RPC 请求模型和目标环境开展，测量吞吐、延迟分位数与磁盘增长。专项测试入口见 [容量验证](development.md#容量验证)。

## 运维与恢复

### 健康检查

`/health` 检查进程，`/ready` 检查数据库格式与连接，失败或关闭中返回 503。gRPC 监听器同时提供标准 [gRPC Health Checking](https://grpc.io/docs/guides/health-checking/) 服务（服务名 `geoledger.v1.GeoLedger`），关闭时切换为 `NOT_SERVING`。启用服务端 TLS 时，可设置 `GL_HEALTH_LISTEN=127.0.0.1:7880` 提供仅含探针的明文监听器。

`geoledger-server probe` 按同一组 `GL_*` 配置访问本机 `/ready`，成功退出码为 0；统一容器的 `HEALTHCHECK` 先执行该命令，再查询控制台 `/api/health`，两者都成功时才报告健康。

### 日志与请求关联

日志为单行 JSON。每次业务调用输出一条访问日志（target `geoledger_server::access`），字段包括 `request_id`、`protocol`、`operation`、`status`、`duration_ms`、`subject` 与 `peer`。服务接受网关传入的 `x-request-id`（最长 128 个字符，字母数字与 `-_.:`），否则生成 UUID；同一 ID 写入响应头、gRPC 元数据与错误体 `request_id`。5xx 错误额外输出 `operation failed` 错误日志，`diagnostic` 字段只含安全摘要（PostgreSQL 仅记录 SQLSTATE）。排查用户报告的错误时，用错误体中的 `request_id` 检索日志。控制台服务端把 5xx 失败写为 JSON 行，包含 GeoLedger 的 `requestId`。

### 指标

`/metrics` 需要 Bearer 身份，输出 Prometheus 文本格式：

| 指标 | 说明 |
|---|---|
| `geoledger_operations_total{protocol,operation,status}` | 按协议、操作、状态码统计的调用次数 |
| `geoledger_operation_duration_seconds{protocol,operation}` | 按协议与操作的耗时直方图 |
| `geoledger_requests_total` / `errors_total` / `internal_errors_total` / `conflicts_total` / `busy_total` | 汇总计数 |
| `geoledger_auth_failures_total` | 认证失败次数 |
| `geoledger_rate_limited_total{scope}` | 按 `subject` / `ip` 的限速拒绝次数 |
| `geoledger_in_flight_requests`、`geoledger_execution_slots_available`、`geoledger_execution_slots_capacity` | 并发占用 |
| `geoledger_db_pool_connections{state}`、`geoledger_db_pool_capacity`、`geoledger_db_pool_wait_timeouts_total`、`geoledger_db_pool_retiring` | PostgreSQL 连接池（postgis 模式） |
| `geoledger_draining`、`geoledger_build_info{version}` | 关闭状态与版本 |

标签只使用固定的操作名与状态码集合，从不使用身份、项目、要素 ID 或请求 ID。建议告警：`internal_errors_total` 增速、`rate(busy_total)`、`db_pool_wait_timeouts_total` 增长、`/ready` 失败。

[deploy/monitoring](../deploy/monitoring/prometheus-rules.yaml) 提供对应的 Prometheus 告警规则（实例不可达、内部错误、5xx 比例、繁忙比例、执行槽耗尽、p95 延迟、连接池等待超时、认证失败激增、排空卡住）及 `promtool test rules` 单元测试，[抓取示例](../deploy/monitoring/prometheus-scrape.example.yaml) 使用单独的监控 API Key（不加入任何项目）。阈值按实测基线调整；磁盘使用率告警来自 node_exporter 等主机监控。

### 存储格式

当前存储格式为 19，包含每数据集独立的正式数据表及独立的用户、密码、API Key 和 Session 表，保留项目状态、成员移除标记和成员索引。部署服务前备份数据，并核对服务端与数据库格式。

- 同格式部署沿用原数据目录，启动后检查 `/ready`、项目列表与历史查询。
- 存储格式变化时，使用独立的新数据库，通过当前 CLI 或 SDK 导入源业务要素。
- 当前格式的完整数据可以通过下文的备份恢复、逻辑导出与导入在环境之间搬迁。

### 项目与成员治理

项目 owner 可列出成员（`list_members`）、修改角色、移除成员（`remove_member`，成员也可退出项目），但项目必须保留至少一名 owner。owner 可归档项目（`archive_project`）：归档后数据只读，成员管理、恢复与删除仍可执行。删除（`delete_project`）需提交与项目名称一致的 `confirm_name`，项目从所有列表与查询中隐藏，数据集、工作区、版本历史和发布收据被清除，保留项目删除标记、成员引用与不可变审计。纳管的原业务表及其当前数据保留并解除绑定。

数据库中的有效平台管理员可对任意项目执行上述成员与生命周期操作（审计记录其 subject），用于离职交接和孤儿项目处理，但不因此获得要素、历史或审计的读取权限。`GL_PROJECT_CREATION=admins` 与 `GL_MAX_PROJECTS_PER_SUBJECT` 限制项目创建，拒绝时返回 403。PostgreSQL 使用 subject 级事务 advisory lock 串行化创建配额检查；并发创建使用同一配额语义。

### 停止与发布确认

停止进程使用 SIGTERM / Ctrl+C：服务先把 `/ready` 与 gRPC 健康状态切换为不可用并保持 `GL_SHUTDOWN_DRAIN_SECS` 秒，然后关闭监听器，在 `GL_SHUTDOWN_TIMEOUT_SECS` 内等待在途请求完成；超时后记录警告并以非零状态退出。编排系统的终止宽限期应大于两者之和（Compose 示例为 60 秒）。发布结果未知时使用原 request_id 和原内容确认，以服务端保存的发布收据确定提交结果。

### 备份与恢复

SQLite 备份和副本摘要扫描共用 `GL_DATA_TIMEOUT_SECS` 期限。若备份已完成而摘要扫描失败，命令以非零状态退出，已生成的副本会保留。先在隔离目录验证该副本，重试备份时使用新文件名。

| 命令 | 作用 |
|---|---|
| `geoledger-server backup --output <文件>` | SQLite 在线一致备份（`VACUUM INTO`，服务可继续写入），完成后做完整性与格式校验并输出各表行数与摘要 |
| `geoledger-server restore --input <文件>` | 校验 SQLite 备份后安装为 `--data-dir` 的数据库；目标库已存在时拒绝 |
| `geoledger-server export --output <文件>` | 逻辑导出（JSON 行），覆盖全部业务表：项目、成员、数据集、工作区与草稿、提交、历史、发布收据和审计；在一致快照中读取，服务可继续运行 |
| `geoledger-server import --input <文件>` | 导入到新库或空库；整个文件校验通过才提交，损坏或截断时库保持不变 |
| `geoledger-server verify --input <文件>` | 校验导出文件结构、表摘要与校验和，并与当前库逐表比较；不一致时退出码为 4。`--file-only` 只校验文件 |

所有命令使用与服务相同的 `GL_STORAGE`、`GL_DATA_DIR`、`GL_DATABASE_URL` 配置，期限由 `GL_DATA_TIMEOUT_SECS`（默认 3600）设置。输出文件以 0600 新建且从不覆盖已有文件；导出包含全部业务数据和发布请求内容，按凭证同等级别加密保存。导出文件的表摘要与后端无关，SQLite 与 PostgreSQL 之间可以互相导入，用于更换后端或迁移主机；摘要用于发现损坏和不完整的复制，文件真实性通过存储与传输的访问控制保证。

**SQLite。** 按 RPO 定时执行 `backup`，把备份文件复制到另一台主机或对象存储，并保留多个版本。systemd 部署可使用 [geoledger-backup.service](../deploy/geoledger-backup.service) 与 [geoledger-backup.timer](../deploy/geoledger-backup.timer)：每小时写入带时间戳的新文件并校验，删除本机超过 `GL_BACKUP_KEEP_DAYS`（默认 14）天的副本；先执行 `install -d -o geoledger -g geoledger -m 0700 /var/backups/geoledger`，再 `systemctl enable --now geoledger-backup.timer`。RPO 等于备份间隔；恢复步骤：

1. 停止服务，将原数据目录改名保留。
2. 使用新的空数据目录执行 `geoledger-server --data-dir <新目录> restore --input <备份文件>`，恢复后核对数据库内的身份与凭证状态。
3. 启动服务，检查 `/ready`、项目 HEAD、审计条数和最近的发布收据。

RTO 主要是文件复制时间加一次启动，通常为分钟级。容器部署在运行中的容器内执行同样的命令，例如 `docker compose exec geoledger geoledger-server backup --output /data/backup.sqlite3`，再把文件复制出数据卷。

**PostgreSQL。** 使用 `pg_dump -Fc` 定时逻辑备份或 `pg_basebackup` 加 WAL 归档实现 PITR（RPO 可到秒级），恢复后检查 `/ready`、项目 HEAD 与审计条数；恢复点与某次导出一致时（例如停机窗口内先导出再备份），可用 `verify` 逐表比对。`backup`/`restore` 命令只处理 SQLite；`export`/`import` 适用于两种后端。

**恢复演练。** [scripts/backup-drill.sh](../scripts/backup-drill.sh) 在一次性服务上完成：写入数据 → 服务运行中备份与导出 → 恢复到新目录并启动 → 校验 HEAD、审计和精确数字 → 用导出校验恢复结果 → 导入新库并校验；设置 `GL_DRILL_DATABASE_URL`（空 PostgreSQL 库）时同时导入 PostgreSQL。该脚本是 `scripts/check.sh` 的一部分，生产环境按季度在独立主机上用真实备份重复同样步骤并记录耗时，作为 RTO 的实测依据。

初始化凭证文件与 TLS 私钥独立加密备份；数据库与凭证文件的访问权限都应纳入恢复流程。

### 数据增长与保留

正常编辑和发布追加历史与审计；项目或数据集删除会清除对应版本数据，审计仍保留（见 [存储保证](storage.md#必须实现的保证)）。保留策略在部署前确定：

| 表 | 增长来源 |
|---|---|
| `gl_history` | 仅在修改或删除时保存被替换的旧要素正文及有效期；纳管时不复制源表数据 |
| `gl_commits`、`gl_commit_changes` | 每次发布一条提交及仅含 ID、增删标记的变更清单 |
| `gl_audit_events` | 发布、成员、项目生命周期等审计事件 |
| `gl_idempotency` | 每次发布一条幂等收据，支撑原请求重试 |
| `gl_workspace_changes` | 工作区草稿及关闭后供差异查看的草稿正文 |

**监控。** PostgreSQL 按表观察体积，结合 `pg_stat_user_tables.n_live_tup` 记录行数趋势：

```sql
SELECT relname, pg_size_pretty(pg_total_relation_size(relid)) AS size
FROM pg_catalog.pg_statio_user_tables
WHERE relname LIKE 'gl\_%' ORDER BY pg_total_relation_size(relid) DESC;
```

SQLite 观察数据库文件与 WAL 文件大小。两种后端都为数据卷配置磁盘使用率告警（建议 70% 预警、85% 告急），并把增长速率纳入 [容量规划](#容量规划)。

**保留与归档建议。**

1. 结束的项目先 `archive_project`（只读并保留历史）；只有确认不再需要在线版本数据且已完成所需备份后，才执行 `delete_project`（清除版本数据，保留审计）。
2. 按月或按季度执行 `geoledger-server export`，连同 SHA-256 写入启用对象锁（WORM）的冷存储，保留期按行业法规设定；归档文件可随时 `verify` 并 `import` 到独立实例查阅。
3. 要素属性中避免直接存放个人信息，改存外部系统的引用 ID，个人数据的更正与删除在外部系统完成。项目删除可清除在线版本数据，但不清除审计、备份或纳管原表；这不等同于完整的个人数据擦除流程。需要覆盖这些副本的删除要求须在上线前另行落实；冷存储中的归档按保留期到期删除。

## 独立 Web 管理服务

管理页面独立部署为 [Next.js 控制台](../web/README.md#生产运行)，由其 Node.js
服务端通过私有 HTTP transport 携带数据库 Session。数据库仅由 GeoLedger 服务访问。Web 的公开入口使用 HTTPS，
固定 `GL_WEB_ORIGIN`；随机 `GL_WEB_SESSION_SECRET` 只在运行时配置，多实例共享。各实例连接同一身份数据库，每次请求验证 Session 与用户状态，重启 BFF 不会丢失数据库会话。
反向代理设置请求体、连接数与登录速率限制。Web 和服务端的内部连接应限制在
可信网络，跨网络使用 gRPC TLS。`compose.yaml` 通过一个 GeoLedger 容器启动业务服务和控制台。

### 业务表纳管部署

将 GeoLedger 版本表部署到现有 PostGIS 业务数据库，通过数据库管理员用户授权表纳管操作。使用格式 19 的独立初始化环境；部署前保存业务数据库备份。服务账号需要业务表增删改权限，以及表所有权或等效的所有者角色权限：纳管与解绑会创建、启用和删除触发器，仅授予 `TRIGGER` 权限不足。业务应用撤销对纳管表的直接写权限，不将保护触发器视为数据库授权边界。完整恢复采用 PostgreSQL 原生全库备份，恢复后核对业务表与版本数据。可移植逻辑导入得到独立内部数据集；详细语义见 [已有业务表](storage.md#已有业务表)。

### 当前格式初始化与凭据恢复

当前存储格式为 19。服务启动时直接创建当前结构，或校验已有数据库的格式；其他格式会被明确拒绝。初始化不执行旧格式升级。旧数据库、备份及匹配版本程序独立保留，格式变化时使用新数据库。

当前格式的完整备份恢复后，在对外服务前核对用户、API Key 和 Session 的撤销状态。PostGIS 原生恢复会重新校验数据库身份及业务表绑定，不改变存储格式。

### 运行边界

当前格式的备份、逻辑导入导出作为环境搬迁入口，派生草稿计数在导入时重建，冲突索引按需重建。发布仍在同一事务中写入正式数据、历史、HEAD、收据和审计。

请求期限包含接收和执行排队时间。数据库每次执行根据剩余期限设置 statement_timeout/lock_timeout；本地超时后发出取消并等待回滚确认。客户端放弃等待不会提前释放实际操作的执行计数或省略操作完成记录；业务审计依然与数据同事务提交。响应读取缓慢时，编码缓冲区继续计入响应预算。

空间查询事务使用参数敏感的 custom plan，避免热连接将全图与稀疏范围混用通用计划；同一读取快照内的当前 HEAD 查询使用正式数据表或纳管原表；历史修订合并当前行的起始版本与已关闭的历史有效期。根据真实几何、并发量和数据分布验收容量；历史基准保留其版本与测试环境，不作为当前部署的容量承诺。

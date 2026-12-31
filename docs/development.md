# 开发与验证

[项目概览](../README.md) · [存储接口](storage.md)

开发者在仓库根目录构建 Cargo 工作区，Web 使用独立 npm 项目。安装工具与验证版本见 [环境准备](getting-started.md#环境准备)，本地服务和热更新控制台分别见 [快速开始](getting-started.md) 与 [Web 文档](../web/README.md#本地启动)。

## 代码结构

| 目录 | 职责 |
|---|---|
| crates/core | 纯属性/几何三方合并 |
| crates/engine | 共同应用层、存储接口、SQLite/PostGIS 适配器 |
| crates/rpc / proto | 生成的 Rust RPC 类型与统一 Protobuf |
| crates/server | 存储业务服务、HTTP、tonic、认证、监控 |
| sdk/rust、sdk/go、sdk/ts、sdk/python | 四语言 gRPC 客户端 |
| crates/cli | 基于 Rust SDK 的远程命令行 |
| web | 独立 Next.js 控制台、私有 Session HTTP transport 与浏览器 HTTP |

## 构建与检查

构建 debug 服务端、CLI 和 Rust SDK 示例，再运行仓库检查：

```sh
cargo build --locked --workspace --bins --examples
./scripts/check.sh
```

`scripts/check.sh` 使用 Python 3.11+、Bash 和 Node.js 22（容器启动器回归），依次执行文档检查、rustfmt、Clippy、独立引擎单元测试和工作区测试。安装 Docker Compose 时还会运行 `scripts/test_deployment_config.py`，仅渲染两份配置，验证自定义管理员及未设置密码的四种情况，不启动容器或输出凭证；没有 Compose 时明确跳过。完整检查中的真实服务用例会监听临时本地端口。

PostGIS 回归通过环境中的 `GL_TEST_DATABASE_URL` 启用，目标库名为 `geoledger_test`。测试服务账号需要对应隔离库的建表和事务权限。Web 检查命令见 [Web 构建与测试](../web/README.md#构建测试与部署)。

生产构建：

```sh
cargo build --release --locked --bins
```

## 生成 SDK

SDK 业务层手工维护，公开接口提供业务客户端、业务模型和业务错误。Rust 内部绑定由 Cargo build 从 proto 生成；其余语言的内部生成结果提交在源码中；修改 proto 后执行 [generate-sdk.sh](../scripts/generate-sdk.sh)。工具版本：Go、Python、TypeScript 共用 grpcio-tools 内置 protoc，protoc-gen-go 1.36.12、protoc-gen-go-grpc 1.5.1、grpcio-tools 1.78.0、ts-proto 2.25.2。

```sh
go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.12
go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.5.1
python3 -m venv .venv
. .venv/bin/activate
python -m pip install grpcio-tools==1.78.0
export PATH="$(go env GOPATH)/bin:$PATH"
npm ci --prefix sdk/ts
./scripts/generate-sdk.sh
```

生成工具需在 PATH 上。Python 脚本可用 `PYTHON` 指定含 grpcio-tools 的解释器。Go 模块要求 Go 1.27.5+；TypeScript 构建/运行推荐 Node.js 22；Python 客户端要求 3.10+。

TS SDK 的构建启用 `noUncheckedIndexedAccess`、`exactOptionalPropertyTypes` 和 `noImplicitOverride`，手写业务源码另以 `npm --prefix sdk/ts run lint` 执行 Oxlint 类型感知 Promise 检查。控制台保留原有 Oxlint 规则，增加同类检查；严格选项的迁移范围见 [Web 检查说明](../web/README.md)。

项目内另有可手动执行的 [ast-grep 结构提示](../.ast-grep/README.md)：`ast-grep test -c sgconfig.yml` 验证规则，`ast-grep scan -c sgconfig.yml` 扫描源码。warning/hint 供人工审查，不作为新增 CI 门禁；与已有 Web Oxlint 检查按路径去重。

## 四语言联调

启动一个隔离服务，设置 `GL_ENDPOINT` 和 `GL_API_KEY_FILE`，运行 [test-sdks.sh](../scripts/test-sdks.sh)。脚本首先执行只读 Go 格式检查、`go vet` 和 `go test -race`；格式差异或工具失败会阻止后续联调。API Key 通过私有文件读取，脚本通过公开业务接口创建独立项目、保存精确数字、发布、重复原请求和读回。分别对 SQLite/PostGIS 地址运行。

在一个终端启动专用服务：

```sh
./target/debug/geoledger-server --data-dir ./target/sdk-test
```

另一个终端准备 Python 环境、TS 依赖并运行联调（Go 1.27.5+ 已在 PATH）：

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ./sdk/python
npm ci --prefix sdk/ts
export GL_ENDPOINT=http://127.0.0.1:7882
export GL_API_KEY_FILE="$PWD/target/sdk-test/api-key"
python scripts/auth_test_support.py --base http://127.0.0.1:7881 --data-dir target/sdk-test --output "$GL_API_KEY_FILE"
./scripts/test-sdks.sh
```

SDK 示例与测试会写入新的测试项目，请使用专用测试服务。CLI 完全通过 Rust SDK 访问 gRPC；安装 CLI 后即可通过服务地址和凭证操作数据。

## 测试原则

新后端接入必须保持 [存储语义](storage.md)，运行同样的 conformance 测试；全部后端保持相同场景覆盖。单独测试存储期限、提交失败、持久化重启和发布幂等。

容量测试需要显式启用并记录环境、数据规模、几何类型、索引、请求模型和耗时分位数。分别记录 SQL 直接播种和公共接口导入的验证结果；生产 SLA 通过目标环境中的专项容量与延迟验收确定。

## 回归测试入口

| 入口 | 验证内容 |
|---|---|
| [存储一致性](../crates/engine/tests/conformance.rs) | SQLite/PostGIS 的授权、并发编辑、发布幂等、合并冲突、历史与分页语义 |
| [事务与持久化](../crates/engine/tests/durability.rs) | SQLite 锁等待期限、事务回滚、原请求重试与重启读取 |
| [存储契约](../crates/engine/tests/storage.rs) | 后端事务接口与不可变记录约束 |
| [真实服务](../crates/server/tests/service.rs) | HTTP/gRPC、身份校验、并发发布与重启 |
| [冲突分页](../crates/server/tests/rpc_errors.rs) | HTTP/2 错误摘要与完整冲突分页查询 |
| [多实例并发](../crates/engine/tests/multi_instance.rs) | 多个实例（各自连接池）共享 SQLite/PostGIS：无交集的发布全部落地且修订号唯一，原请求跨实例重试幂等，重叠编辑恰有一个胜出 |
| [导出与备份](../crates/engine/tests/portable.rs) | 导出导入往返、损坏文件拒绝、SQLite 在线备份、SQLite ⇄ PostGIS 互通 |
| [失败路径](../crates/server/tests/limits.rs) | 外部锁超过请求期限、执行槽耗尽（429 / RESOURCE_EXHAUSTED）、请求体停滞（408）、畸形凭证（401），失败后恢复 |
| [运维接口](../crates/server/tests/operations.rs)、[传输安全](../crates/server/tests/security.rs) | request ID 与指标、限流、排空与停机；TLS/mTLS、API Key 与 Session 认证 |
| [Rust SDK](../sdk/rust/tests/client.rs) | 发布结果确认与原请求恢复 |
| [Go SDK](../sdk/go/client_test.go)、[Python SDK](../sdk/python/tests/test_client.py)、[TS SDK](../sdk/ts/src/index.test.ts) | JSON 精度、显式编辑、工作区版本与发布重试 |
| [四语言联调](../scripts/test-sdks.sh) | SDK 连接实际服务完成创建、编辑、发布与读取 |

## 容量验证

[真实文件性能测试](performance.md) 提供 Rust 流式 RPC 客户端、固定速率 HTTP 压测、已有 PostGIS 表纳管测量，以及进程内存记录和复现命令。

[容量测试](../crates/engine/tests/capacity.rs) 在百万 Point 要素上运行 20 个独立身份的分页查询、草稿保存、发布、原请求重试与读取，并核对版本和历史一致性。

```sh
cargo test --locked -p geoledger-engine --test capacity -- --ignored --nocapture
GL_CONFORMANCE_BACKEND=postgis cargo test --locked -p geoledger-engine --test capacity -- --ignored --nocapture
# 仅在明确启用百万行 PostGIS 纳管测试时执行，使用独立的 geoledger_test。
cargo test --locked -p geoledger-engine --test postgis_table -- --ignored --exact million_row_enrollment_keeps_only_source_rows --nocapture
```

SQLite 用例使用临时目录并自动清理；PostGIS 用例使用 `GL_TEST_DATABASE_URL` 指定的隔离 `geoledger_test` 数据库。准备数 GB 可用空间。用例通过 SQL 播种建立数据集，操作耗时从播种完成后开始测量；公共接口导入、复杂几何和长期运行按目标业务模型单独验收。

## 模糊测试与负载

[编解码与几何](../crates/engine/src/fuzzing.rs) 的性质检查（解析→编码→再解析一致、几何规范化稳定、边界与相交计算不报错）在 `cargo test` 中以确定性变异样本运行；[cargo-fuzz 目标](../fuzz/Cargo.toml) 用 nightly 工具链做覆盖率引导的长时间运行：

```sh
cargo install cargo-fuzz
cd fuzz
cargo +nightly fuzz run codec -- -max_total_time=300
cargo +nightly fuzz run geometry -- -max_total_time=300
```

发现的崩溃样本写入 `fuzz/artifacts/`，修复后把最小化样本加入对应的单元测试。

[负载脚本](../scripts/load-test.sh) 启动临时服务，用 [k6](https://grafana.com/docs/k6/latest/) 运行 [HTTP 负载模型](../scripts/load/http.js)：每次迭代创建工作区、保存一批点要素、发布并做范围查询。脚本在 p95 延迟、失败率或繁忙率超过阈值，服务端出现内部错误，或已发布版本数与 k6 统计的成功发布数不一致时失败：

```sh
GL_LOAD_VUS=20 GL_LOAD_DURATION=60s ./scripts/load-test.sh
GL_DATABASE_URL='postgresql://...' GL_DATABASE_ALLOW_PLAINTEXT=true ./scripts/load-test.sh
```

阈值可用 `GL_LOAD_P95_READ_MS`、`GL_LOAD_P95_WRITE_MS` 调整；`GL_LOAD_SUMMARY` 保存 k6 汇总 JSON 供趋势对比。[nightly 工作流](../.github/workflows/nightly.yml) 每天运行容量测试、两种后端的负载脚本和两个 fuzz 目标。

## 控制台浏览器验证

[控制台说明](console.md) 包含登录、资源管理和发布结果确认与恢复流程。
Web 的安装、构建和单元检查见 [web/README.md](../web/README.md)。
真实浏览器验证需要 Python Playwright 和 Chromium：

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install playwright
python -m playwright install chromium
# 在独立终端用 --data-dir ./target/console-test 启动后端，按 Web 文档配置并启动控制台后：
python3 scripts/test-console.py \
  --url http://localhost:3000 \
  --api-key-file target/console-test/api-key \
  --screenshots artifacts
```

也可用 `--chromium /usr/bin/chromium` 指定已安装浏览器。
`test-console.py` 和 `test-console-shadcn.py` 共用开启沙箱的启动配置，
也支持 `--browser-channel chrome`（与 `--chromium` 互斥）。Ubuntu 24.04 CI
使用 runner 预装的 Chrome stable，其系统安装路径已有 AppArmor 配置允许沙箱所需的
用户命名空间；不关闭浏览器沙箱或修改系统安全限制。本地运行也需要支持浏览器沙箱的环境。
测试会写入新项目，验证登录、CSRF、精确数字、断线后原请求重试、分页、
撤销、权限、审计、退出与手机布局。只对隔离测试服务运行。
前端检查独立于 Rust 的 `check.sh`，CI 单独安装依赖并执行 Web 检查。

认证页面专项使用 `scripts/test-console-auth.py --url <测试控制台地址> --admin-file <0600初始化凭证文件> --output target/console-auth-browser`，在全新测试实例中完成初始管理员改密、用户和 Key 管理等真实操作。[认证重构验收记录](authentication-validation.md) 汇总三轮审查、双后端与 SDK 验证结果和复现入口。

截图由 `--screenshots artifacts` 生成：`artifacts/next-login.png`、`artifacts/next-projects.png`、`artifacts/next-mobile.png` 和 `artifacts/next-login-mobile.png`。这些是本地生成产物。

## 依赖与发布

PostGIS 发布演练执行 `python3 scripts/test-postgis-release.py --output <新的绝对目录>`。脚本创建一次性 TLS-only/SCRAM 与明文数据库，执行 `postgres_tls` 的两个真实连接用例，验证正确 CA、错误 CA、错误主机名、TLS-only 拒绝明文及客户端禁止降级；受限角色、原生恢复和恢复后发布均通过 `verify-full`。使用 `--web --chromium <浏览器路径>` 同时验收控制台。生成的私钥、凭据和数据库备份只保留在私有输出目录，不提交。

[audit.sh](../scripts/audit.sh) 是依赖安全门禁（需要网络）：`cargo audit --deny warnings`（RustSec，已接受的公告和理由写在 [.cargo/audit.toml](../.cargo/audit.toml)）、`web/` 与 `sdk/ts/` 的 `npm audit`（运行时依赖 moderate 及以上、全部依赖 high 及以上）、`sdk/go` 的 `govulncheck`、`sdk/python` 的 `pip-audit --strict`。所有扫描器均为必需；工具缺失、公告查询失败和策略命中都会返回非零状态，不再将部分扫描报告为整体通过。`govulncheck` 按运行它的 Go 版本判断标准库公告，使用当前受支持的 Go 版本运行。

[Dependabot](../.github/dependabot.yml) 每周为 Cargo、npm（web、sdk/ts）、Go、pip、GitHub Actions 与 Dockerfile 基础镜像提出更新。Actions 固定到完整 commit SHA；Dockerfile 基础镜像固定 digest，由 Dependabot 刷新。

发布流程：更新 `Cargo.toml`、`sdk/ts/package.json`、`web/package.json`、`sdk/python/pyproject.toml`（PEP 440 形式，如 `0.3.0a2`）及各自锁文件的版本，把 [CHANGELOG](../CHANGELOG.md) 的 `Unreleased` 段落改为同名版本，合并后在 main 上推送 `vX.Y.Z` 标签。发布 workflow（`.github/workflows/release.yml`）校验标签与各包版本一致，构建 Linux x86_64/aarch64 与 Windows x86_64 二进制（含 SHA256、源码 SBOM 和构建来源证明）、多架构服务与控制台镜像（推送到 GHCR，附 SBOM 与 provenance，cosign 无密钥签名），创建草稿 GitHub Release，发布 npm/PyPI SDK、为 Go 模块打 `sdk/go/vX.Y.Z` 标签；干净环境安装验证通过后公开 Release。发布前预检 npm/PyPI 配置。协议由 CI 验证生成代码与 SDK 联调，规则见 [当前版本契约](api.md#当前版本契约)；漏洞处理见 [安全策略](../SECURITY.md)。

## 贡献流程

1. 在 [GitHub Issues](https://github.com/mapseekai/geoledger/issues) 描述需求或问题，提供服务版本、存储后端、复现步骤和期望结果；日志使用脱敏内容。
2. 获取仓库，阅读 [AGENTS.md](../AGENTS.md)，创建针对单个问题的工作分支。
3. 保持 core、Application、存储适配器和传输层的职责；业务操作统一经过 Application，SQL 封装在 session 适配器。
4. 为行为修改增加对应回归，运行 `scripts/check.sh`；Web 修改完成 Web 检查及相关浏览器场景，PostGIS 修改完成隔离库回归。
5. 提交 Pull Request，说明问题、最终行为、验证命令与范围。主 [CI](../.github/workflows/ci.yml) 覆盖 Linux、Windows、Rust 最低版本、Web、双后端 SDK 联调、TLS 网关、依赖审计与协议生成一致性。

协议以 `proto/geoledger/v1/geoledger.proto` 为统一来源，生成绑定按本页工具版本更新。存储结构变化使用显式格式版本，新库直接初始化当前结构，格式与恢复要求见 [存储接口](storage.md)。文档保持主题集中、仓库相对链接与当前行为说明；项目使用 [MIT 许可证](../LICENSE)。

SQLite 原生空间存储要求 SpatiaLite 5。Ubuntu/Debian 安装 `libsqlite3-mod-spatialite`；自定义安装路径设置 `GL_SPATIALITE_EXTENSION`。测试与服务使用相同依赖，缺失时明确报错。`crates/spatialite` 仅封装受控的原生扩展加载，其他业务 crate 保持禁止 unsafe。其公开入口为 `load_configured(connection)`；原来的 `load(connection, path)` 已移除，任意路径加载实现保持私有并声明 unsafe 前提。进程操作者负责配置可信的 SpatiaLite、依赖与原生搜索路径，不能把请求数据提升为进程加载配置。

### 用真实面文件验证原生空间存储

准备一个非空的 GeoJSON `FeatureCollection`，使用二维 `Polygon` 或 `MultiPolygon`。用例按 `[-180, -90, 180, 90]` 分页读回全部要素。选用经纬度数据，确保每个要素都与该范围相交。

每个 `Feature` 的顶层只允许 `type`、`id`、`properties` 和 `geometry`。`properties` 必须是对象。用例会为每个要素生成 `id`，覆盖输入中的同名字段。集合的 `bbox` 不参与保存，但单个要素带有 `bbox` 等额外成员时，保存会返回 400 `invalid_argument`。

在仓库根目录执行以下命令。先用 `jq` 检查 `polygons.geojson` 中的要素。结果为 `[]` 表示没有额外字段。

```sh
jq '[.features[] | keys[]] | unique - ["type", "id", "properties", "geometry"]' "$PWD/polygons.geojson"
```

如果有额外字段，请另选文件，或保留原件并在副本中明确移除这些字段。重新检查选定的文件。

Cargo 在 `crates/engine` 目录中运行这项集成测试。用 `GL_LARGE_GEOJSON` 传入已检查文件的绝对路径，确保测试读取同一份文件。

```sh
GL_LARGE_GEOJSON="$PWD/polygons.geojson" cargo test --release --locked -p geoledger-engine --test native_large_file -- --ignored --nocapture
```

该用例在临时 SQLite/SpatiaLite 库保存、发布整份面数据，检查原生 BLOB 数量、变更统计、带 bbox 的全量分页，并逐要素对比原始属性与坐标；不会修改输入文件或运行中的业务库。耗时输出仅代表本机存储路径，不包含浏览器上传与网络传输。

2026-10-09 本机隔离验证：SpatiaLite 5.1.0、release 构建，LUCC 文件 133,151,432 字节、9,384 个 MultiPolygon。保存 144.88 秒，发布 100.63 秒，提交统计 36.46 毫秒，带全范围 bbox 的完整分页与逐要素数值核对 12.53 秒。所有要素的坐标与属性数值一致（JSON 的 `112.0` 与 `112` 按精确数值等价比较），全部具有原生几何 BLOB。上述为单次本机存储验证，现有格式 7 业务库及服务保持不变。

### 已有 PostGIS 表回归

`./scripts/check.sh` 在设置 `GL_TEST_DATABASE_URL` 后执行 `postgis_table` 专项测试，覆盖不复制数据的初始纳管、管理员权限、原表增删改、约束失败回滚、重复发布、撤销、外部修改检测、逻辑导入独立副本和解绑保留。

`scripts/test-console-postgis.py` 验证完整 Web 纳管与发布。使用隔离 PostGIS 服务，在当前数据库准备 `business.roads(id bigint PRIMARY KEY, name text NOT NULL, geom geometry(LineString,4326))` 及一条要素，并使用数据库平台管理员授权测试操作。脚本接收与上传测试相同的 `--url`、`--api-key-file`、`--chromium` 和 `--screenshots` 参数。

2026-10-10 本机隔离验证：Node.js 22.23.2、Web 生产构建、PostgreSQL 17.10 / PostGIS 3.6.1；服务使用非超级用户并拥有测试业务表。浏览器纳管一条 LineString，编辑属性与几何并发布 r2，直接 SQL 核对原表写回。对该库执行 `pg_dump -Fc` / `pg_restore` 到独立新库后，确认绑定和 r2 快照保留；继续发布 r3、重放原请求，再直接核对原表写回。该验证仅覆盖小规模功能恢复，不代表目标环境的容量、RPO、RTO 或高可用验收。

## 身份认证验收

`cargo test -p geoledger-engine --test authentication` 覆盖初始化、Argon2、强制改密、用户与 Key 生命周期、Session 失效、并发管理员不变量、UUID 历史与审计。`cargo test -p geoledger-server --test credentials` 覆盖共享 HTTP/gRPC 认证、重复凭证和限速。PostGIS 使用专用 `geoledger_test`，执行 `cargo test -p geoledger-engine --test authentication -- --ignored --test-threads=1`，测试会清理该专用库中的夹具。

Console 真实 BFF 回归使用 `scripts/test-console-auth-http.py --url <Console地址> --admin-file <0600测试账户文件>`；真实浏览器使用 `scripts/test-console-auth.py`，参数相同。测试账户文件包含 `username`、`password`，仅用于隔离环境。浏览器脚本覆盖全部身份管理页面及 Cookie、CSRF、会话轮换与来源 Key 失效；运行结果以实际测试报告为准。

## 评审回归

当前版本的验证入口与运行边界见 [发布验收](release.md)。`scripts/check.sh` 包含独立 SpatiaLite 构建检查；配置 `GL_TEST_DATABASE_URL` 时同时运行连接清理、锁顺序和热空间查询计划回归。


### 发布前置检查与原生产物

正式发布和 Docker Hub 重建均先将目标解析到完整 commit SHA，然后复用同一套 CI：Linux/Windows、MSRV、Web 与浏览器、双后端及 SDK、安全扫描。镜像先构建为本地 OCI 产物，按 amd64/arm64 的准确 manifest 扫描系统包和语言依赖，HIGH/CRITICAL（包括暂无修补版本的公告）阻断发布。通过后使用 `skopeo --all --preserve-digests` 复制同一产物，不重新构建；签名、扫描凭据、发布清单绑定同一 digest。

[发布策略检查](../scripts/check-release-policy.py) 和 [失败注入测试](../scripts/test_supply_chain.py) 随 `scripts/check.sh` 执行。完整工作流使用 actionlint 检查语法。Windows 原生依赖通过 [安装器](../scripts/install-spatialite.py) 和 [版本锁](../.security/windows-spatialite.lock.json) 校验到隔离目录；二进制在打包前执行真实初始化、XYZ 保存发布、bbox 查询与重启测试，而非只检查 `--version`。

[镜像复审工作流](../.github/workflows/image-audit.yml) 每天选择最新需要复审镜像的非草稿 Release，从 `*-images.json` 清单读取镜像 digest，并重扫两个架构。已明确确认仅发布源码和 Go SDK 的历史版本（目前仅 v0.4.1，固定标签及提交 SHA，且无上传资产）标记为 `not_applicable`，自动复审继续选择前一个版本；手动指定该版本时仅记录不适用，不表示镜像通过。其他版本缺失清单或无法确认版本身份时不得跳过。复审将 Release 标签解析为完整提交 SHA，要求镜像清单与该 SHA 一致，再从该 SHA 获取 `Cargo.lock` 作为依赖完整性基线；执行的审计脚本、扫描器版本和漏洞阻断规则仍使用当前检出版本。诊断产物保留源锁文件、SHA256、镜像 digest、逐架构报告和审计状态。无清单、源锁文件获取失败、拉取失败、扫描失败均作为失败处理。历史重建所选提交也必须具备当前发布门禁所需的脚本和依赖配置，缺失时停止发布。发布交付验收见 [发布验收](release.md)。

### 容器构建工具链维护

基础镜像由 Dependabot 更新。容器控制台构建单独使用固定版本的 pnpm：两个 musl 架构的二进制、JavaScript 支持包及对应的 Rust 依赖清单都固定摘要，构建镜像仍扫描 HIGH/CRITICAL。日常开发和 SDK 发布继续使用 npm。改动 `sdk/ts` 或 `web` 的依赖时，除了更新 `package-lock.json`，还应使用构建锁中的 pnpm 版本分别进入这两个目录运行 `pnpm import`，审阅 `pnpm-lock.yaml` 的版本变化。镜像构建使用冻结的 pnpm 锁且禁用安装脚本。

原生 TypeScript 的源码、Go SDK 和模块文件仍由 `.security` 固定，编译器在任何前端编译之前替换。验证环境若已下载同一份编译器源码和 Go SDK，可用 BuildKit 的 `--build-context compiler-archives=<目录>` 输入提供它们（文件名为 `src.tgz` 及 `amd64.tgz` 或 `arm64.tgz`），仍执行原有大小和 SHA-256 校验。当前设计、回归命令与平台验收范围见 [发布验收](release.md)。

## 测试布局检查

`./scripts/check.sh` 首先运行 `python3 scripts/check-test-layout.py`、目录检查器回归与 ast-grep YAML 样例。Web/TS SDK 的 test/lint 和 `scripts/test-sdks.sh` 也执行同一布局门禁。安装 ast-grep 0.51.0：`npm install --global @ast-grep/cli@0.51.0`；CI 固定相同版本，缺少工具、版本不符或规则加载失败均退出非零。

Go `foo.go` 对应唯一 `foo_test.go`（Example 同文件）；TS `foo.ts`/`foo.tsx` 对应唯一 `.test.ts`/`.test.tsx`；Rust 单元测试集中在源码内唯一 `#[cfg(test)] mod tests`。真实集成分别使用 Go/TS 包的 `test/`、Cargo crate 的 `tests/`。Go/TS 集成入口与辅助 fixture 在 `test-layout.json` 写明理由，生成协议目录显式排除。没有测试的源码不会因此被判违规；静态检查不证明覆盖率或集成分类正确。

TS SDK 既有 CommonJS 消费者回归仍以 Node.js 22 的类型剥离模式运行，现归入源码对应的 `.test.ts`；生产 tsc 和类型感知 lint 保持原来的生产源码范围，显式排除这些从 CJS 迁移的运行时测试。Web 测试继续参加完整类型检查。

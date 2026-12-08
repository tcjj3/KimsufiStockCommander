# 从旧 PowerShell watcher 到 Stock Commander

## v0.25.7-dev -> v0.25.8-dev

本轮重点不是功能扩张，而是把早期 watcher 到当前 Commander 的历史事故重新映射为可执行不变量，并修复恢复链中仍存在的缝隙。

### REVIEW 恢复协议变更

v0.25.8 不再接受含糊的“清除 REVIEW”。使用者在 OVH 侧核查后必须明确选择：

- **确认未成交（`no_order`）**：不创建新的成功 receipt；已有的完整成功凭据仍会按事实补齐数量与预算；
- **确认已成交（`order_confirmed`）**：若当前模糊尝试缺少完整 success receipt，会先从仍存的 active marker 重建人工确认 receipt、预算 ledger 与 `completedQty`，全部持久化成功后才解除 REVIEW/active。

旧客户端只发送 `id` 而没有 `resolution` 时，服务端会拒绝解除 REVIEW。

### 旧 success receipt 迁移

v0.25.8 会验证历史 `*-success-*.txt` 的最小完整性：`SUCCESS`、正确 Target、可解析 Time、Currency、非负 BudgetReserve，以及 `Confirmation` 或 `OrderId` 至少一项。

- 文件名像成功但内容不完整时，不再直接计入 `completedQty` 或预算；
- 目标进入持久 REVIEW，目标 AutoOrder 与全局 AutoOrder 都会关闭；
- 人工处理后，原异常 receipt 改名为 `.invalid` 留证，而不是删除；
- 若旧版曾把异常 receipt 错计入 `completedQty` / `budget-ledger.json`，人工 resolution 会按剩余有效证据纠正。

### 其它安全收口

- safety marker / receipt 改为原子发布，不再直接覆盖最终文件；
- budget ledger 采用 copy-on-write，磁盘写失败不会留下 RAM-only“幽灵已记账”；
- 重启发现 active/REVIEW 时立即关闭全局 AutoOrder；
- active marker、本地 pre-run audit log、可证明的 CLI spawn 失败属于 **precheckout**，不制造金融 REVIEW；
- 无法证明子进程未开始交易的未知异常仍保留 active 并进入 REVIEW；
- notifier 指定机房的当前稳定参数是 `-d <dc>`，不是旧文档中的 `--datacenter <dc>`。


## v0.25.6-dev -> v0.25.7-dev

本轮是回归收口，不改变“单一可选 API Token 边界”的设计，但修正了一个关键安全回归：

- 如果 `authEnabled=true`，而配置明确指定的 Token 环境变量中没有有效凭据，Commander 现在会拒绝启动（exit 3），**不会再静默退回无鉴权模式**；
- 新配置仍只自动读取 `KSC_API_TOKEN`；Windows User 环境中遗留的 `KSC_READ_TOKEN` / `KSC_ADMIN_TOKEN` 不会被偷偷重新启用；
- 旧配置只有在 JSON 中显式保留 `readTokenEnv` / `adminTokenEnv` 时，才继续把对应变量作为等权全权限 Token 读取；
- `KimsufiTray.remote-example.json` 已统一到 `KSC_API_TOKEN`；
- Tray 只把 HTTP 401 判定为 Token 无效；403 不再误报成凭据错误；
- 公共 pricing cart/API 暂时不可用时，产品表可以从 catalog 月价给出明确标记的参考投影；该投影保持 `complete=false`，不会放宽自动下单价格预检。

## v0.25.5-dev -> v0.25.6-dev

认证模型完成从 v0.21 Read/Admin 双层权限到单一可选 API Token 边界的迁移。

新配置：

- `KimsufiServer.json` 默认只保留 `authTokenEnv=KSC_API_TOKEN`；
- `KimsufiTray.json` 默认只读取 `KSC_API_TOKEN`；
- `KSC_READ_TOKEN` / `KSC_ADMIN_TOKEN` 不再被新配置自动扫描；
- 旧配置若显式保留 `readTokenEnv` / `adminTokenEnv`，对应变量仍作为全权限 Token 兼容；
- Web 和 Tray 不再存在 Read→Admin 提权、一次性 Admin Token 或“降回 Read”；
- Tray 的 3 秒通知轮询从完整 `/api/state` 改为轻量 `/api/state/core`。

`generate-api-token.ps1` 的默认行为也改变：现在只生成一个 `KSC_API_TOKEN` 并打印，**不会写入 Windows User Environment**。只有显式传入 `-SetUserEnvironment` 才持久写入。

如果曾使用 v0.21 token helper，可先清理历史 User 环境变量：

```powershell
powershell -File .\generate-api-token.ps1 -ClearUserEnvironment
```

之后重新打开终端。若部署位于可信 VPN/LAN 边界且不需要应用层认证，可保持 `authEnabled=false`。


旧脚本保存在 `legacy/watch-kimsufi-autoorder-P1Y.ps1`，用于对照，不由新程序自动执行。

## 旧逻辑 -> 新逻辑

- `$targets` 写死数组 -> GUI 中动态目录 + `data/targets.json`
- 单一 `$orderSuccessLock` -> 每个目标独立成功 receipt + `completedQty`
- 单一 `$orderReviewLock` -> 每个目标独立 REVIEW lock
- `$orderActiveGuard` -> 全局 checkout guard + 每目标 `.active.order`
- `quantity=1` -> 保留；GUI 的目标数量是最终数量，逐台下单
- `datacenters=any` -> GUI 机房策略先决策出具体 DC，再以 `-d <dc>` 下单
- 固定 P0/P1 -> 任意精确 RAM/storage 变体可单独监控/自动下单

## 为什么不自动导入旧 P0

旧脚本中的 P0 是真实可自动支付的 KS-5 订单。为了避免第一次打开新 GUI 时误把历史 P0 一起武装，新程序默认不导入任何自动下单目标。需要的目标请在目录表中重新勾选。


## v0.3 -> v0.4

`settings.json` 自动合并新的 `notifications` 默认配置。升级后通知总开关默认启用，但 Telegram 默认关闭；只有运行 `KimsufiTray.ps1` 时才会显示桌面气泡。

新增：

- `data/notification-history.json`
- `KimsufiTray.ps1`
- `start-tray.cmd`
- `install-autostart.ps1`
- `uninstall-autostart.ps1`


## v0.4 -> v0.5

无需修改旧 `settings.json` 或 `targets.json`。

第一次启动 v0.5：

- 若已有 `data/events.csv`
- 且还没有 `data/stock-history.jsonl`

程序会把旧的 `AVAILABLE / DC_CHANGE / SOLD_OUT` 事件回填到新的历史文件。

旧事件没有历史 `pollIntervalSeconds`，因此统计页会保留该缺失信息，而不会用当前轮询周期冒充过去的周期。


## v0.5 -> v0.6

无需迁移数据文件。Watch Index 直接读取现有 `stock-history.jsonl`。

升级后：

- 不新增自动购买权限；
- 不修改现有 target 的 `orderPriority`；
- 不修改机房、付款周期或预算策略；
- 没有历史样本的目标只显示 `— / 样本不足`。

模型使用 UTC 星期/小时，并只作为雷达页和主服务器表的只读提示。


## v0.6 -> v0.7

不需要数据迁移。

v0.7 的策略回放直接读取现有 `data/stock-history.jsonl` 和当前 `dcStrategy`。不会修改历史记录，也不会写入自动下单策略。

旧于 v0.5 的历史因为缺少每个库存边界的 `pollIntervalSeconds`，可以参与名义回放，但保守/乐观边界的覆盖率会低于 100%。这是预期行为，不会自动猜测旧轮询周期。


v0.7 的组合采购回放也不新增持久化状态；它直接读取现有 targets、budgetPolicy 和 stock-history。修改回放输入不会写回自动采购配置。


## v0.7 -> v0.8

无需迁移数据格式。v0.8 只新增 `/api/optimizer` 与 GUI Pareto 优化区，不新增 live 配置字段，也不会在升级后自动运行优化或修改现有策略。


## v0.8 -> v0.9

新增 `data/price-cache.json`。旧 settings/targets 可直接继续使用。Endpoint 或 Country 变化时价格缓存自动清空。

升级后建议首次进入运行参数点击“扫描 OVH 付款组合”，让主表获得当前目录各 Plan 的结算价预览。


## v0.9 -> v0.10

新增：

```text
data/config-price-cache.json
```

旧的 `data/price-cache.json` 可继续保留。第一次运行 v0.10 后，请在目录加载完成后点击：

```text
扫描 OVH 付款组合 + 配置价格
```

以建立配置级 option 价格缓存。

v0.10 不改变已有 targets、自动下单武装状态、预算账本或库存历史。


## v0.10 -> v0.11

可以完整保留 v0.10 的 `data/`。

v0.11 新增 `ovh-pricing-cache.json`，旧的 `config-price-cache.json` 不再作为主价格源。第一次启动后请等待目录加载完成，再执行一次“扫描 OVH 付款组合 + 配置价格”。

无需删除：

- targets.json
- settings.json
- stock-history.jsonl
- budget-ledger.json
- notification-history.json
- receipts/

旧 price cache 可以保留；v0.11 的精确配置价格只有在新的 OVH 原始价格缓存存在时才会被标记为完整。


## v0.11 -> v0.12

无需删除既有 `data/`。升级后建议重新执行一次“扫描 OVH 付款组合 + 配置价格”，
让旧 SKU 使用新的 option matcher 重新建立价格映射。

若某个配置仍显示 `option_missing:*`，系统不会猜价或自动下单；可以继续从
`ovh-pricing-cache.json` 与内部 match diagnostics 定位该 SKU。


## v0.12 -> v0.13

保留现有 `data/`。升级后重新执行一次“扫描 OVH 付款组合 + 配置价格”，生成 `catalog-option-cache.json`。
基础默认配置将不再显示 `option_missing:*`；它们会显示 Plan + 配置 0.00，并在自动下单时省略对应 item-option。


## v0.13 -> v0.14

保留 `data/` 即可。旧 `catalog-option-cache.json` 条目会因为 schema 升级自动失效；启动后重新执行一次“扫描 OVH 付款组合 + 配置价格”。


## v0.14 -> v0.15

无需删除 `data/`。升级后重新执行一次“扫描 OVH 付款组合 + 配置价格”，程序会根据
availability 配置与当前 cart option 集合计算 `orderable / availability_only / unknown`。

已有目标若对应 availability-only 配置，监控状态仍可保留，但自动下单会被后端阻止。


## v0.15 -> v0.16

不需要迁移数据。直接保留现有 `data/`。

这是纯 Web UI 状态同步修复。升级后浏览器建议执行一次强制刷新
（Ctrl+F5），避免旧 `app.js` 被浏览器缓存。


## v0.16 -> v0.17

无需迁移数据，保留原有 `data/` 即可。

这是 Web state pipeline 与后端快照并发修复。升级后请：

1. 完全停止旧 v0.16 进程；
2. 覆盖程序文件但保留 `data/`；
3. 重新运行 `start-live.cmd`；
4. 浏览器执行一次 **Ctrl+F5**，确保加载 v0.17 `app.js`。

如果需要观察后端状态，可直接打开 `/api/health`，查看完整 state 快照最后构建耗时与当前是否正在构建。


## v0.17 -> v0.18

保留现有 `data/` 即可。

无人值守使用 `--auto-pay` 前必须在“预算策略”中：

1. 勾选“启用自动下单预算闸门”；
2. 设置 `自动购买总预算 > 0`；
3. 建议同时设置“单次预算占用上限”和足够的百分比/固定缓冲。

否则 v0.18 会以 `finite_budget_required` 阻止自动支付。

任何 checkout 进入 REVIEW 时，v0.18 起会自动关闭“自动下单总开关”。在当前 v0.25.8 中，核查 OVH 后必须明确选择“确认未成交”或“确认已成交”；后者会先补齐成功 receipt / 预算 / completedQty，再允许解除安全锁。

启动 v0.18 前请完全退出所有 v0.17 及更早版本；新的用户级全局 instance lock 只能约束 v0.18+ 实例。


## v0.18 -> v0.19

保留现有 `data/` 即可。新增 `KimsufiTray.json` 和 `KimsufiServer.json`。
本机一体模式保持默认配置即可。远程 Tray 将 `startBackend=false`、`allowStopBackend=false`，并把 `serverHost/serverPort` 指向 Commander 所在主机。
浏览器升级后建议 Ctrl+F5 一次。


## v0.19 -> v0.20

无需迁移 `data/`。鉴权默认关闭。远程部署建议生成 `KSC_API_TOKEN`，将 `KimsufiServer.json` 的 `authEnabled` 改为 true，然后重启 Commander；每台远程 Tray 设置同一环境变量并重启。浏览器首次访问会弹 Token 输入框。升级后建议 Ctrl+F5。


## v0.20.1 -> v0.20.2

无需迁移数据。此版本只整理浏览器认证 UI/状态机。升级后建议 Ctrl+F5 强制刷新前端资源。


## v0.20.2 -> v0.20.3

无需迁移数据。认证逻辑没有变化；仅调整浏览器认证弹窗布局与样式。升级后建议 Ctrl+F5。


## v0.20.3 -> v0.21.1

无需迁移 `data/`。

旧版单 Token 配置仍兼容：如果 `KSC_READ_TOKEN` / `KSC_ADMIN_TOKEN` 都没有设置，且 `KSC_API_TOKEN` 有效，v0.21 会进入 `legacy-single` 模式，并把该 Token 视为 Admin。

推荐迁移到双 Token：

1. 运行 `generate-api-token.ps1`；
2. `KimsufiServer.json` 保留/加入 `readTokenEnv=KSC_READ_TOKEN` 与 `adminTokenEnv=KSC_ADMIN_TOKEN`；
3. 重启 Commander；
4. 远程 Tray 默认改用 `KSC_READ_TOKEN`；
5. 浏览器 `Ctrl+F5`；
6. 平时以 Read 登录，需要修改真实状态时按需执行单次 Admin 授权或会话提权。

只配置 Read Token 也是受支持的 read-only server；不会因为缺少 Admin Token 而拒绝启动。
如果同时配置 Read/Admin，两者必须是不同值，且每个非空 Token 至少 24 字符。


## v0.21.0 -> v0.21.1

No data migration is required.

The token helper was rewritten to avoid a Windows PowerShell 5.1 parameter-binding bug that could coerce the default Role into `Both False` and fail `ValidateSet`. The helper now parses arguments manually.

Recommended command:

```powershell
powershell -File .\generate-api-token.ps1
```

This generates Read + Admin tokens and writes both to the current user's environment variables. Use `-NoSetUserEnvironment` to generate without persisting them.


## v0.21.1 -> v0.21.2

无需迁移 `data/` 或重新生成 Token。

此版本仅把 Tray 的 Admin 操作从“Read 模式禁用”升级为 UAC 式 Step-up：

- Read Tray 的 `立即轮询 / 刷新目录` 保持可点击；
- 可选择仅执行一次，或提升当前 Tray 会话；
- 会话 Admin Token 只存在进程内存，退出 Tray 后自动失效；
- 提升后可通过 `降回 Read` 主动清除临时 Admin Token。

远程 Tray 仍建议让 `apiTokenEnv` 指向 `KSC_READ_TOKEN`。无需把 Admin Token 长期保存到 Tray 环境变量。


## v0.21.2 -> v0.21.4

修复 Windows PowerShell 5.1 在解析 Tray Admin Step-up 对话框文案时，因中文弯引号被当作字符串定界符而产生 `UnexpectedToken` 的启动失败。

不需要迁移配置或 `data/`。远程 Tray 用户只需替换 `KimsufiTray.ps1`（或直接使用 v0.21.4 Tray-only 包）。


## v0.21.4 -> v0.21.5

不需要迁移配置。仅 Tray 授权弹窗标题图标改为 Windows 原生 Shield 图标。远程 Tray 用户只需替换 `KimsufiTray.ps1`。


## v0.21.5 -> v0.21.6

不需要迁移 `data/`、Token 或 Tray 配置。

该版本只重构 Tray 的运行期网络请求：从 WinForms UI 线程同步 `Invoke-RestMethod` 改为异步 `HttpClient` Task + single-flight。
现有 `requestTimeoutSeconds` 继续生效。

远程 Tray 用户可直接覆盖 `KimsufiTray.ps1` 后重新启动 Tray。


## v0.21.6 -> v0.21.7

无需迁移数据或重新生成 Token。

本版本只修复 Tray 对 HTTP/网络错误的分类与提示：后端离线或超时时，Admin Step-up 会提示请求超时/无法连接，而不是错误地提示 Admin Token 无效。


## v0.21.7 -> v0.21.8

无需迁移 `data/` 或 Token。

Tray 新增：

- 同一 Commander 地址的单实例互斥；
- Admin 验证 generation 去重；
- 只有明确 HTTP 401 才会把 Admin Token 判定为无效。

升级前建议完全退出旧 Tray；如果旧进程仍在运行，新 Tray 会提示已有实例而不再启动第二份。


## v0.21.8 -> v0.21.9

无需迁移配置或 Token。

仅修复 Windows Tray 单实例 Named Mutex 的名称构造。v0.21.8 使用了双反斜杠
`Local\\...`，在 Windows 上会导致 Mutex 构造器报“文件名、目录名或卷标语法不正确”。
升级后直接替换 Tray 文件即可。


## v0.21.9 -> v0.21.10

无需迁移 data。此版本修复磁盘空间耗尽后 stock-worker 被二次日志写入异常终止的问题。存储恢复后监控会自动恢复，但自动下单总开关保持关闭，需要人工重新确认后再开启。


## v0.21.10 -> v0.21.11

无需迁移 `data/`。v0.21.11 已正式合并 datacenter 参数热修（`--datacenter` -> `-d`）。

本版本针对 32 位 Python 下 `/api/state` 可能出现的 `MemoryError` 做了内存峰值与高频状态流量优化：

- JSON 改为流式输出；
- Web UI 的 3 秒轮询改用轻量 `/api/state?light=1`；
- 历史缓存命中不再整表复制；
- MemoryError 会解除自动下单武装并释放完整 snapshot cache；
- 启动脚本优先选择 64 位 Python。

Windows 建议安装 64 位 Python 3。升级后浏览器执行一次 Ctrl+F5。


## v0.21.11 -> v0.22.0-dev

无需迁移或删除现有 `data/`。

v0.22 将单一 `category` 扩展为 `categories` 多选列表，支持同时聚合：

- `kimsufi`
- `soyoustart`
- `rise`

旧设置只有 `category` 时会自动转换为单元素 `categories`。既有 Kimsufi target ID 保持原格式，因此旧 receipt、REVIEW lock、预算记录和历史 target 引用不会改名。

新增 So you Start / Rise target 使用 category 前缀 ID，以避免不同产品系列出现 Plan/配置碰撞。

产品系列范围变化后会触发目录刷新；Web UI 不会在新目录尚未生成时用旧 catalog 立即重扫配置价格。


### v0.22 live compatibility hardening

无需迁移已有数据。

上游 `kimsufi-notifier list` 在“当前没有任何匹配现货”时会在打印完整 catalog 后以 exit code 1 结束。v0.22 现在先解析输出，0/1 都可作为有效目录结果；只有真正的 CLI/API 错误才标记 category refresh 失败。

对于 So you Start / Rise，启用 AutoOrder 时会额外执行：

```text
kimsufi-notifier order --plan-code <PLAN> --list-configurations ...
```

上游会自动处理 `dedicated_datacenter` 与 `region`；如果还存在其它多值 required configuration，上游正式 `order` 会进入 stdin 交互。Commander 因此 fail-closed 拒绝启用该目标的 AutoOrder。

Endpoint/Country 变化会令已有 SYS/Rise configuration preflight 失效，并自动关闭这些目标的 AutoOrder，要求在新上下文重新验证。Kimsufi 保持 v0.21.x 的既有下单行为。


### Upstream kimsufi-notifier capability baseline

v0.22 会在首次目录刷新时探测：

- `version`
- `list --help`
- `check --help`
- `order --help`

已知官方版本低于 **v1.3.0** 时，So you Start / Rise 会 fail-closed，因为上游 v1.3.0 才加入 planCode short-code category fallback，修复部分计划 category 缺失导致的漏分类。

对于开发版/自编译版，如果 `version` 返回 `n/a`，Commander 不会仅因版本未知而拒绝运行；它会根据实际 flags 判断 capability，并在 Web 状态栏显示“版本未知 · 多系列能力已探测”。

更换 `kimsufi-notifier.exe` 路径会清除 capability cache，同时使 SYS/Rise 的 required-configuration preflight 失效并解除相关 AutoOrder 武装。


### OVH Eco 真实兼容性自检

v0.22 Web UI 的“运行参数”区域新增 **OVH Eco 真实兼容性自检**。

自检使用当前已经保存的：

- `kimsufi-notifier.exe`
- Endpoint
- Country
- 产品系列

默认每个系列只抽样 1 个 Plan（最多可由 API 请求提高到 3），优先覆盖当前有货 Plan，并在可用时再覆盖缺货 Plan。检查内容包括：

- CLI version / capability probe；
- category `list` 与 exit-code 语义；
- Plan availability / memory / storage variants；
- `order --list-configurations` required configuration；
- OVH public cart base pricing 与 mandatory options；
- `check --list-options` catalog option metadata；
- availability variant 到 cart option 的 orderability 映射。

安全边界是显式的：自检**不会读取 OVH 凭证，不会 assign cart，不会 checkout，不会支付，也不会改变 AutoOrder 状态**。

为了读取 Eco pricing/options/requiredConfiguration，自检会创建匿名公共 cart；这些 cart 不会绑定账号并会自动过期。自检还会预热 Commander 的 public pricing / catalog option 缓存。


## v0.22.0-dev -> v0.23.0-dev

无需删除或重建现有 `data/`。

### 默认行为保持 Eco-only

v0.23 新增：

```json
"productFamilies": ["eco"]
```

旧安装没有该字段时会自动得到 `["eco"]`。因此升级后不会因为新代码存在而自动开始扫描 VPS 或标准 Bare Metal，也不会产生新的非 Eco 目标。

Web UI 中可以显式开启：

- `vps`
- `baremetalServers`

产品族变化会触发目录刷新。

### VPS

VPS adapter 使用 OVH 的 `vps` cart product，并通过 VPS order-rule availability 获取 Plan×Datacenter 可用性。VPS target 需要选择操作系统，真实 AutoOrder 继续使用：

- 全局 datacenter strategy；
- global order mutex / file guard；
- persistent active-order marker；
- receipt 与 desiredQty；
- REVIEW；
- price profile 与有限预算；
- 默认支付方式。

### Standard Bare Metal

标准独服使用 `baremetalServers` cart product，并用 `/dedicated/server/datacenter/availabilities` 的 exact configuration 追踪 memory/storage/FQN。

当前统一覆盖由该产品目录暴露的标准系列，例如 Advance / Storage / Game / Scale / High Grade。自动下单会解析精确 memory/storage cart option，并补齐其它 mandatory family；无法唯一判定时 fail-closed。

availability 的交付梯度不会被当作同一种“现货”：

- `1H` / `1H-high` / `1H-low`：默认可进入自动下单；
- `24H` / `72H` / 更长期：仍显示为可订，但默认不会触发抢购；
- 只有目标显式启用 `allowDelayedAvailability` 后，延迟交付库存才进入 eligible datacenter。

### 真实订单与测试边界

VPS / Bare Metal 真实订单使用 OVH generic cart workflow，并要求与既有 Eco AutoOrder 相同的三个环境变量：

- `OVH_APP_KEY`
- `OVH_APP_SECRET`
- `OVH_CONSUMER_KEY`

密钥仍只从 Commander 进程环境读取，不写入浏览器、settings 或仓库。

CI 对 VPS/Bare Metal 的 assign / add plan / configurations / options / checkout / pay 链全部使用 mock；**CI 不会创建真实付费订单**。因此第一次在真实 OVH 环境武装 VPS/Bare Metal AutoOrder 前，应先完成目录、availability、pricing、OS/region/mandatory-option 的只读实机验收。

### 缓存兼容

Eco 的历史 price cache key 保持原格式。VPS / Bare Metal 新缓存才加入 product-family namespace，避免不同产品族相同 PlanCode 串价。


## v0.23.0-dev -> v0.24.0-dev

无需删除或重建既有 `data/`。

### Public Cloud 默认关闭

v0.24 扩展了 `productFamilies`，新增：

```text
publicCloud
```

旧安装没有显式勾选时仍保持 Eco-only，不会自动访问任何 Public Cloud Project。

### Project ID

启用 Public Cloud 后，需要通过以下任一方式提供项目 ID：

```json
"cloudProjectService": "<project-id>"
```

或环境变量：

```text
OVH_CLOUD_PROJECT_SERVICE
```

settings 中的值优先于环境变量。

### 只读 API

v0.24 只使用 signed GET：

```text
/v2/publicCloud/project/{projectId}/reference/productAvailability?type=INSTANCE
/v2/publicCloud/project/{projectId}/reference/instance/flavor
```

因此仍需要 Commander 进程环境中的：

- `OVH_APP_KEY`
- `OVH_APP_SECRET`
- `OVH_CONSUMER_KEY`

但**不会创建、修改、删除 Public Cloud instance**。

### 库存语义

不要把单一 `stockStatus` 当作最终“可创建”结论。Commander 会分别保留：

- `stockStatus`：该 flavor 在具体 AZ 的容量状态；
- `regionActivated`：项目是否已激活该 region；
- `quotaStatus`：项目 quota 是否足够；
- `quotaLimitedBy`：quota 受哪些资源约束。

当 `quotaStatus=INSUFFICIENT` 时显示 `quota_blocked`；region 未激活时显示 `region_inactive`。只有这些项目级条件和 stock 都满足时，未来的 AutoCreate 才有资格进入下一阶段。

### 当前边界

v0.24 只完成 Public Cloud Compute/GPU **发现与库存观察层**。Web 产品视图会展示 CPU/RAM/disk/GPU 与 region/AZ，但操作列保持“只读库存”。

Cloud instance AutoCreate 将在真实项目的 read-only 数据结构、image/network/SSH key 和 quota 行为通过实机验收后再单独开放。


### Public Cloud 项目兼容性自检

v0.24 的运行参数区域提供 **“Public Cloud 项目兼容性自检”**。

该自检读取：

```text
/v2/publicCloud/project/{projectId}/reference/productAvailability?type=INSTANCE
/v2/publicCloud/project/{projectId}/reference/instance/flavor
/v2/publicCloud/project/{projectId}/reference/instance/image
```

并交叉验证：

- stock / region activation / quota；
- availability row 是否能映射到真实 flavor ID；
- 对应 region 是否存在可用 image；
- GPU flavor 的实际 region / AZ stock。

报告中的 `actionableCandidateRows` 只是“具备未来进入创建预检的基础条件”，**不是创建动作**。v0.24 自检仍然只有 signed GET；不会调用 `/compute/instance` POST，不会修改实例，也不会改变 AutoOrder 状态。

CI 对这条安全边界做了行为检查：测试 mock 会拒绝任何不是 GET 的 OVH 调用。

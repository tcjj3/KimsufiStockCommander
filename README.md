# Kimsufi Stock Commander v0.25.8-dev

这是基于原来的 `watch-kimsufi-autoorder-P1Y.ps1` 持续演化的本地可视化控制台。

> 稳定 Release：**v0.21.11**  
> 当前 main 开发线：**v0.25.8-dev**

## v0.25.8-dev：历史事故回收 / REVIEW 结算 / 持久化安全

这一开发线把原始 watcher 到 v0.25.x 实际发生过的故障重新映射为可执行回归，而不是只保留“修过”的记忆。

当前新增/强化的不变量包括：

- success receipt / active / REVIEW 安全文件使用原子发布，避免崩溃留下“文件名像成功、内容却只写了一半”的证据；
- success receipt 只有通过历史兼容完整性校验后才计入数量和预算；旧版 malformed receipt 会强制进入 REVIEW，并关闭目标与全局 AutoOrder；
- REVIEW 不再有一个含糊的“清除”动作：必须明确选择 **确认未成交** 或 **确认已成交**；
- “确认已成交”若缺少 durable success receipt，会先从 surviving active marker 重建人工确认 receipt、预算 ledger 与 completedQty，全部持久化成功后才解除锁；
- budget ledger 写入/重建采用 copy-on-write，磁盘失败不会留下 RAM-only 的“幽灵已记账”；
- 重启恢复 active/REVIEW 时立即关闭全局 AutoOrder；有效 receipt 达到 desiredQty 时立即收敛到 `quota_reached`；
- 可证明发生在 checkout 之前的本地失败（active marker、pre-run audit log、CLI spawn）不会伪造金融 REVIEW；无法证明交易未开始的异常继续保留 active 并进入 REVIEW；
- 价格链明确钉住 exact duration/mode、mandatory option family、未知配置月价 + cap；库存链明确钉住 delayed 72H ≠ immediate stock、aggregate API 不得退化成请求风暴；
- CI 除了逐文件执行回归外，还会自动发现并执行所有零参数 `test_*` 函数，防止“测试写了但实际上没跑”。

完整历史事故映射见 `REGRESSION_INCIDENTS.md`.

## v0.25.7-dev：回归收口 / 单 Token / 价格降级展示

当前 main 的应用层鉴权已经收敛为一个可选边界：

- 本机或可信 VPN/LAN 内部若不需要 Commander 再套认证，保持 `authEnabled=false`；
- 需要鉴权时使用单一 `KSC_API_TOKEN`；所有被接受的 Token 权限相同；
- `authEnabled=true` 且配置的 Token 缺失/无效时直接拒绝启动，绝不静默降级为无鉴权；
- `generate-api-token.ps1` 默认只生成并打印 Token，不写 Windows User Environment；只有显式 `-SetUserEnvironment` 才持久化，`-ClearUserEnvironment` 可清理历史 KSC Token 变量；
- VPS/Bare Metal 的 public pricing cart 临时不可用时，界面可基于 catalog 月价显示明确标记的参考投影；该数据始终 `complete=false`，不会作为自动下单价格确认；
- Windows 回归 CI 会执行完整 `tests/test_*.py`，防止旧 Read/Admin、库存语义、REVIEW/数量/价格等行为被后续改动悄悄复活。

> 下方 v0.21.x 的 Read/Admin 与 Step-up 章节仅用于**历史版本说明**；不要把其中的双 Token 配置用于当前 main。

## v0.24.0-dev：Public Cloud Compute / GPU 库存层

在 v0.23 的 Eco + VPS + Standard Bare Metal 基础上，新增 **OVH Public Cloud** 项目级只读 availability adapter。

当前 Public Cloud 只读层使用已认证的 OVH v2 reference API：

- `/v2/publicCloud/project/{projectId}/reference/productAvailability?type=INSTANCE`：读取 Compute/GPU 产品在 region / availability zone 上的 `stockStatus`、`regionActivated`、`quotaStatus` 与 `quotaLimitedBy`；
- `/v2/publicCloud/project/{projectId}/reference/instance/flavor`：补齐 flavor ID、vCPU、RAM、磁盘、ephemeral 与 GPU 数量。

v0.24 的边界是故意明确的：

- `publicCloud` **默认不启用**；旧配置仍保持 Eco-only；
- 启用后必须设置 `cloudProjectService`，或通过环境变量 `OVH_CLOUD_PROJECT_SERVICE` 提供项目 ID；
- 读取需要现有 `OVH_APP_KEY / OVH_APP_SECRET / OVH_CONSUMER_KEY`，但本版本只发起 signed GET；
- `AVAILABLE` 不等于“你的项目一定能创建”：`quotaStatus=INSUFFICIENT` 会显示为 `quota_blocked`，未激活 region 会显示为 `region_inactive`；
- GPU flavor 会在产品视图中优先排序并显示 GPU 数量；
- **本版本不会 POST 创建 Cloud instance，也没有 Cloud AutoOrder/AutoCreate。** 在真实项目完成只读验收之前，不开放自动创建实例；
- Web UI 新增 **“Public Cloud 项目兼容性自检”**：只执行 signed GET，交叉读取 availability / flavor / image，输出真正可进入未来创建链的 candidate 行；GPU 行单独汇总。

## v0.23.0-dev：OVH 多产品服务器适配层

Commander 已不再把所有服务器都假设为 Eco。内部新增 product-family adapter，当前三条产品线为：

- **Eco**：Kimsufi / So you Start / Rise，继续使用既有成熟监控与 `kimsufi-notifier` 下单链；
- **VPS**：读取 OVH `vps` cart catalog 与 Plan×Datacenter availability，支持 OS 选择、Watch、全局机房策略、预算/REVIEW 和 generic cart AutoOrder；
- **Standard Bare Metal**：读取 `baremetalServers` catalog 与 dedicated exact-config availability，覆盖 Advance / Storage / Game / Scale / High Grade 等标准独服系列，并支持精确 memory/storage target、mandatory option 解析、Watch 和 AutoOrder。

v0.23 的安全边界：

- 旧配置升级后默认仍只有 `productFamilies=["eco"]`，不会自动开始扫描 VPS/Bare Metal；
- Eco 原价格缓存键保持不变，新产品族才加入 namespace；
- VPS/Bare Metal 真实订单都复用全局 order lock、persistent active marker、receipt、REVIEW、desiredQty 与有限预算保护；
- VPS/Bare Metal generic cart 流程与 OVH 官方 Terraform Provider 对齐：create cart → assign → add/config/options → checkout → pay；
- 标准 Bare Metal 默认只有 **≤1H** 的真正现货可触发 AutoOrder；24H/72H/更长期可订库存必须显式打开“允许延迟交付”；
- mandatory option 无法唯一判定或存在等价歧义时 fail-closed，不替用户猜；
- 本仓库 CI 的真实交易链只用 mock 验证，不会触碰 OVH 账户；首次 live 前应先做只读目录/兼容性验收。

## v0.22.0-dev：OVH Eco 多产品系列

目录层现在可以同时启用 **Kimsufi / So you Start / Rise**：

- 一个 Commander 同时聚合多个 category，不再需要在三套实例之间切换；
- catalog 行和 target 显式携带 category；
- Kimsufi 继续使用旧 target ID，既有 receipt / REVIEW lock / 历史数据不改名；
- So you Start / Rise 使用带 category 前缀的新 target ID，避免跨系列冲突；
- Web UI 新增产品系列多选设置、系列筛选与系列标识；
- 价格、orderability、预算、机房策略、REVIEW 与 fail-closed 下单安全链继续复用现有逻辑；
- 兼容上游 `list` 的特殊退出语义：即使当前全系列缺货、CLI 以 exit 1 结束，只要已经打印出有效目录就继续保留 catalog；
- So you Start / Rise 启用 AutoOrder 前会执行 `order --list-configurations` 无人值守预检；若上游仍需要 stdin 人工选择额外 required configuration，则拒绝武装，而不是在抢货瞬间卡住；
- 启动后会探测上游 CLI 版本与 flags。官方 **v1.3.0+** 是多系列可信基线；已知旧版会阻止 SYS/Rise，版本为 `n/a` 的自编译版本则按实际 capabilities 运行并在 UI 标记“版本未知”；
- Web UI 提供 **“OVH Eco 真实兼容性自检”**：在当前真实 CLI / Endpoint / Country 下按系列抽样目录、availability、required configuration、public pricing/options 与 orderability，并输出结构化 JSON 报告。自检不会读取 OVH 凭证、不会 assign cart、不会 checkout 或支付；但会创建会自动过期的匿名公共 cart，并可能预热价格/option 缓存。




## v0.21.4：Windows PowerShell 5.1 Tray 解析修复

修复 Tray Admin Step-up 对话框文案中的中文弯引号被 Windows PowerShell 5.1 当作字符串定界符，导致 `KimsufiTray.ps1` 在启动阶段直接 `UnexpectedToken` 的问题。

不改变 v0.21.2 的权限模型或交互逻辑。

## v0.21.2：Tray Step-up Admin

Tray 的权限体验现在与 Web 控制台统一：默认继续使用 `KSC_READ_TOKEN`，但管理员菜单不再在 Read 状态下直接禁用。

Read Tray 中：

- `🛡 立即轮询（需要 Admin）` 与 `🛡 刷新目录（需要 Admin）` 保持可点击；
- 点击后弹出本地 WinForms 管理员授权窗口；
- **仅执行此次**：Admin Token 只用于当前这一个 POST，请求结束后立即丢弃，Tray 仍保持 Read；
- **提升为 Admin（本次会话）**：Admin Token 只保存在当前 Tray 进程内存，状态变为 `Admin（本次 Tray 会话）`；
- 会话提升后菜单出现 `🛡 降回 Read`，可主动清除临时 Admin Token；
- 退出 Tray 后临时 Admin 权限自然失效。

如果服务器只配置 Read Token、没有 Admin Token，管理员菜单会显示“服务器未配置 Admin”并保持不可用。
Admin Token 不写入 `KimsufiTray.json`，也不会因为单次授权而写入环境变量。

## v0.21.1：Read / Admin 双 Token + Step-up 提权

v0.21 把 v0.20 的“是否认证”升级为能力分级：

- `KSC_READ_TOKEN`：日常查看库存、状态、分析、回放、诊断；
- `KSC_ADMIN_TOKEN`：修改设置、目标、预算、通知、轮询/刷新、REVIEW 与自动化控制；
- `KSC_API_TOKEN`：继续作为旧版单 Token 兼容模式，等价于 Admin。

推荐服务器配置：

```json
{
  "bindHost": "0.0.0.0",
  "port": 8765,
  "openBrowser": true,
  "authEnabled": true,
  "readTokenEnv": "KSC_READ_TOKEN",
  "adminTokenEnv": "KSC_ADMIN_TOKEN",
  "authTokenEnv": "KSC_API_TOKEN"
}
```

生成双 Token：

```powershell
.\generate-api-token.ps1
```

### 浏览器权限模型

Read 是默认长期身份。Read 模式下管理员控件不会隐藏或禁用，而是以 `🛡` 标识。
点击这类控件时，后端返回 `403 admin_required`，浏览器自动弹出管理员授权窗口：

- **仅执行此次操作**：Admin Token 只用于重放刚才的一个请求，请求完成即丢弃；
- **提升为 Admin（本次会话）**：Admin Token 只写入 `sessionStorage`，关闭浏览器会话后自动失效；
- Admin 状态可从顶部认证按钮主动 **降回 Read**。

双 Token 模式下 Admin Token 不会写入 `localStorage`。Read Token 可由用户选择是否长期保存。

### 后端 capability

Read 能力包括：

```text
state:read
notifications:read
analytics:read
pricing:read
replay:run
optimizer:run
```

Admin 在此基础上增加：

```text
settings:write
runtime:control
notifications:test
targets:write
pricing:scan
orders:control
automation:control
```

权限判断始终由后端执行；前端盾牌/UAC 只是交互层，不能通过 DevTools 绕过。

### Read-only server

只配置 `KSC_READ_TOKEN` 是合法模式。此时服务器正常提供只读 API，但所有 Admin 请求都会返回：

```json
{
  "error": "admin_required",
  "adminAvailable": false
}
```

不会把 Read Token 自动提升成 Admin。

### Tray

v0.21 新安装的 Tray 默认读取 `KSC_READ_TOKEN`。Read Tray 可以看状态和收通知；v0.21.2 起，“立即轮询 / 刷新目录”仍标记为 Admin 功能，但可点击并按需弹出 Step-up 授权。
如果确实需要某台 Tray 永久以 Admin 身份运行，仍可显式把 `apiTokenEnv` 改成 `KSC_ADMIN_TOKEN`，但默认更推荐临时提权。



## v0.2：付款周期 / 价格模式

`kimsufi-notifier order` 原生提供：

```text
--list-prices
--price-duration
--price-mode
```

v0.2 不再把付款周期仅作为自由文本：

- 全局默认可选：
  - `P1M / default`（CLI 默认）
  - `P1Y / upfront12`（沿用旧 P1Y 脚本）
  - 自定义 duration / mode
- 每个监控目标可以选择“继承全局”或“单独覆盖”。
- 单独覆盖时，点击“读取付款周期”，后台执行该 Plan 的 `order --list-prices`，GUI 从真实返回列表里选择组合。
- **每次真实 checkout 前再次调用 `--list-prices`，必须精确匹配 duration + mode 才允许下单。**

这最后一条是故意加的保护：当前 `kimsufi-notifier` 内部如果请求的价格配置无效，会尝试回退到默认价格配置。Stock Commander 不允许这种静默回退；找不到你选定的组合时，它只会把目标标记为 `price_config_unsupported` 并停止本次下单。

## 这一版已经做了什么

- 动态调用 `kimsufi-notifier list --category kimsufi` 读取当前目录。
- 低频枚举每个 plan 的 RAM / storage 组合并缓存。
- 可按：
  - 关键词
  - 当前库存
  - RAM 大小（多选）
  - 硬盘类型：NVMe / SATA SSD / HDD（多选，支持 ANY / ALL）
  - 月价区间
  过滤。
- 机房策略：
  - 任意机房
  - 固定机房
  - 白名单
  - 优先级 + 可选回退
  - 排除列表
- 每个**精确配置**独立选择：
  - 监控
  - 自动下单
  - 目标总数量
- 自动下单按 **1 台一单**递增完成数量，而不是一次直接请求 N 台。
- 原脚本的保守判定保留并加强：
  - 只有输出出现 `order completed:` 才算成功；
  - 只有纯 `datacenter ... not available` 的库存竞争失败允许自动重试；
  - 其他认证 / 支付 / 网络 / API / 配置不明确结果全部进入 **REVIEW**；
  - REVIEW 只冻结对应目标，不冻结其他监控目标。
- 下单前写 `.active.order`。如果进程在 checkout 中途崩溃，下次启动自动把该目标转成 REVIEW，避免“订单其实成功了但本地没记下来”后重复购买。
- 每次成功写独立 receipt；启动时用 receipt 数量和 `completedQty` 对账。
- 全局 checkout mutex + 整个应用 single-instance 文件锁。
- OVH key **不保存到浏览器 / JSON**，只读进程环境变量。
- Web UI 默认只监听 `127.0.0.1`。

## 运行要求

1. Windows
2. Python 3.10+（只用标准库，不需要 pip install）
3. `kimsufi-notifier.exe`
4. 真正自动下单时需要：
   - `OVH_APP_KEY`
   - `OVH_APP_SECRET`
   - `OVH_CONSUMER_KEY`

默认 CLI 路径沿用旧脚本：

```text
%USERPROFILE%\go\bin\kimsufi-notifier.exe
```

可以在界面底部修改。

## 第一次先用 DEMO 看界面

双击：

```text
start-demo.cmd
```

或：

```powershell
py -3 KimsufiStockCommander.py --demo --open-browser
```

DEMO 后端会**强制阻止 checkout**。

## Live 模式

双击：

```text
start-live.cmd
```

默认打开：

```text
http://127.0.0.1:8765/
```

第一次启动时“自动下单总开关”为关闭。

## 自动下单前

在新 PowerShell / CMD 中确保环境变量已经存在。示例仅说明变量名，不要把 key 写进项目文件：

```powershell
$env:OVH_APP_KEY="..."
$env:OVH_APP_SECRET="..."
$env:OVH_CONSUMER_KEY="..."
py -3 .\KimsufiStockCommander.py --open-browser
```

如果你以前用 `setx`，要重新打开一个 shell 后再启动。

## 目录刷新 vs 库存轮询

这版故意拆成两条链：

- **目录发现**：默认 900 秒一次。读取所有 Kimsufi plan，并枚举 RAM / storage 变体。
- **目标库存轮询**：默认 30 秒一次，只调用你已经勾选“监控”的精确配置。

所以不会每 30 秒把整个目录几十个 plan 全扫一遍。

## 目标数量语义

例如你对 KS-LE-6 设置：

```text
目标数量 = 3
```

后台行为是：

```text
命中库存
→ 下 1 台
→ 明确看到 order completed:
→ completedQty = 1
→ 下一轮仍有库存再下第 2 台
→ ...
→ completedQty = 3 后停止
```

不是一次 `--quantity 3`。

这是刻意设计的：如果第 2 单返回结果模糊，只会进入 REVIEW，而不会面对“到底买成了几台”的不确定状态。

## `--list-options` 自动解析

`check` 返回的是类似：

```text
ram-64g-ecc-2400
softraid-2x450nvme
```

但 `order --item-option` 往往需要完整 addon plan code。

当某配置第一次启用“自动下单”时，后端会调用：

```text
kimsufi-notifier order --plan-code <PLAN> --list-options
```

尝试把 memory / storage 映射为完整 order option。

如果自动解析失败：

- **不会下单**
- 表格显示“下单选项待确认”
- 点“设置”可以看到/手工填写完整 memory/storage option
- 也可以再次点击“自动解析下单选项”

## 订单价格

界面的“目录月价下单上限”是第二层防呆，用于阻止明显超过预算的 plan 自动下单。

它**不是 OVH 最终首张账单总额校验**，因为：
- setup fee
- VAT
- `P1Y/upfront12`
- 特殊 option
都可能改变最终账单。

当前默认保留旧脚本的：

```text
priceDuration = P1Y
priceMode = upfront12
autoPay = true
```

正式武装前建议对目标点“设置”，确认该 plan 确实支持对应 price duration / mode。

## REVIEW

REVIEW 不能自动猜测或自动解除。它表示 Commander 无法从本地证据确定某次交易最终是否成交；进入或恢复 REVIEW 时，**全局 AutoOrder 会解除武装**，但库存监控仍继续。

你需要先登录 OVH / Kimsufi 核查订单与付款，然后在目标“审核 / 设置”里明确选择一种结论：

- **确认未成交 · 解除 REVIEW**：本次模糊尝试没有产生新的订单/付款。Commander 不会凭空创建 success receipt；若本地已经存在完整 durable success evidence，仍会按事实补齐 completedQty / 预算；
- **确认已成交 · 登记并解除 REVIEW**：本次确实成交。若正常 success receipt 没能写完整，Commander 会先依据 surviving active marker 建立人工确认 receipt、预算 ledger 和 completedQty；这些状态全部持久化成功后才删除 REVIEW/active。

对于旧版本可能留下的半截 `*-success-*.txt`，v0.25.8 不会仅凭文件名当作成功。异常 receipt 会保留并进入 REVIEW；人工结算后旧文件以 `.invalid` 形式隔离留证。

## 数据目录

运行后生成：

```text
data/
  settings.json
  targets.json
  catalog-cache.json
  events.csv
  orders.log
  errors.log
  instance.lock
  order-active.guard
  locks/
  receipts/
```

不要把 `data/` 里的状态文件随便复制到另一台同时运行的机器上。

## 当前 v0.5 的刻意限制

- 默认只绑定 loopback，不提供公网账号系统。
- 目录表中的 CPU 只能使用 `kimsufi-notifier list` 返回的名称信息；LE 型号如果目录名称本身没写 CPU，这版不会凭空补。
- 自动 order option 解析做了保守匹配；解析不确定就停，不猜。
- 已支持 Telegram 和 Windows 托盘通知；尚未内置邮件通道。
- 已支持当前用户登录自启；尚未把自动下单凭证迁移到 SYSTEM Service 的安全凭证存储。

## 旧脚本

原始 watcher 已随包保留在：

```text
legacy/watch-kimsufi-autoorder-P1Y.ps1
```


## v0.4：通知与 Windows 无人值守外壳

### 事件通知

新增本地通知历史与事件分级。默认推送：

- `AVAILABLE`：监控目标从缺货变成有货
- `DC_CHANGE`：有货机房集合变化
- `ORDER_SUCCESS`：明确出现 `order completed:`
- `ORDER_REVIEW`：订单结果不明确；目标进入持久 REVIEW，并解除全局 AutoOrder 武装
- `BUDGET_BLOCKED`：预算闸门阻止下单
- `PRICE_BLOCKED`：付款周期/模式不受该 Plan 支持
- `CREDENTIALS_MISSING`：已武装目标有货，但 OVH API 环境变量不完整

`ORDER_MISS`、`SOLD_OUT`、`POLL_ERROR`、`HEARTBEAT` 可在 GUI 中自行勾选。

### Telegram

后台直接调用 Telegram Bot API `sendMessage`。Bot Token 不写入 JSON，而是从环境变量读取，默认变量名：

```text
KSC_TELEGRAM_BOT_TOKEN
```

Chat ID 可以写在 GUI 中；它不是 Bot Token。

PowerShell 示例：

```powershell
setx KSC_TELEGRAM_BOT_TOKEN "123456:ABC..."
```

执行 `setx` 后需要重新启动 Commander/托盘进程才能读取新环境变量。

GUI 中可点“发送测试通知”。

### Windows 托盘

运行：

```text
start-tray.cmd
```

托盘会：

1. 检查 `127.0.0.1:8765` 是否已经有 Commander；
2. 没有则用 `pyw.exe`（优先）或隐藏的 `py.exe` 启动后台；
3. 轮询 Commander 的本地通知历史并显示 Windows 气泡通知；
4. 提供“打开控制台 / 立即轮询 / 刷新目录 / 退出托盘”菜单。

托盘**故意没有“武装自动下单”菜单**，避免系统托盘误点触发真实采购。

### 当前用户开机登录自启

运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1
```

它只在当前用户 Startup 文件夹创建一个启动项：

- 不需要管理员权限；
- 登录 Windows 后启动托盘；
- 托盘再负责保证后台存在。

卸载：

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall-autostart.ps1
```

### 为什么这一版没有强行注册 SYSTEM Windows Service

自动下单依赖用户环境中的 `OVH_APP_KEY / OVH_APP_SECRET / OVH_CONSUMER_KEY`，而 LocalSystem 服务不会自然继承当前用户环境变量，也没有交互式桌面可显示托盘。

v0.4 因此默认选择“当前用户登录后托盘 + 隐藏后台”这一条更可控的路径。真要部署为系统启动即运行的 Service，建议先明确凭证存储模型，再单独做 Service wrapper，而不是把用户级 secret 悄悄搬到机器级环境变量。

### 新增数据文件

```text
data/notification-history.json
```

只保存通知标题、事件和状态，不保存 Telegram Bot Token。


## v0.5：库存雷达 / 补货历史分析

v0.5 新增独立分析层。它只消费库存事件，不参与 checkout 决策，因此即使分析页或历史文件损坏，监控与自动下单主链仍然独立运行。

### 新增 `stock-history.jsonl`

v0.5 起每次以下事件都会额外写入：

- `AVAILABLE`
- `DC_CHANGE`
- `SOLD_OUT`

每条记录包含当时的 `pollIntervalSeconds`。从 v0.4 升级后，程序会把 `events.csv` 中缺失于 `stock-history.jsonl` 的库存事件做去重回填；旧记录因为当时没有保存轮询周期，所以边界误差信息会显示为未知。以后每次启动也会轻量对账，用于修复极端崩溃窗口造成的单条历史遗漏。

### “补货窗口”的定义

```text
第一次检测到 AVAILABLE
        ↓
期间 DC_CHANGE 只更新机房集合
        ↓
第一次检测到 SOLD_OUT
```

如果中间只是 API/网络错误，恢复后又检测到 AVAILABLE，而尚未观测到 SOLD_OUT，则不会强行切成两次补货。

初始启动时直接检测到 `SOLD_OUT` 的孤立记录不会生成窗口。

### GUI 雷达

可以按目标和时间范围查看：

- 补货窗口次数
- 已闭合 / 当前开放窗口
- 中位 / 平均 / 最短 / 最长观测存活时间
- 最活跃机房
- 星期 × 小时补货热力图
- 各机房出现频率
- 最近窗口及 DC 变化次数
- CSV 导出

### 关于“存活时间”

这是**轮询检测到的观测跨度**，不是 OVH 服务器真实库存的精确生命周期。

v0.5 对新记录保存两个边界各自的轮询周期，所以一个闭合窗口可以显示：

```text
观测跨度 = 83 秒
边界误差 = -30 秒 / +30 秒
```

意思是：真实结束可能比检测到 SOLD_OUT 更早，真实开始也可能比检测到 AVAILABLE 更早。系统不会把这个统计结果伪装成精确库存寿命。

开放窗口不会进入中位数、平均值等闭合窗口时长统计，因为如果程序曾经离线，无法证明它在整个离线期间持续有货。
\n\n### 重启盲区处理\n\nv0.5 还会在每次 Commander 启动时写入 `SESSION_START`。如果一个补货窗口从上一次进程跨到下一次进程，系统无法证明离线期间库存一直存在，因此该窗口会标记为 `continuityUncertain`：\n\n- 仍然显示在历史窗口中；\n- 仍然保留机房和时间信息；\n- **不会进入平均值 / 中位数 / 最短 / 最长存活时间统计**。\n\n这样不会把“程序没在看”误写成“服务器一直有货”。\n

## v0.6：Watch Index / 补货规律模型

v0.6 在 v0.5 的库存雷达上增加一个**只读预测层**。它不会改变监控、下单、预算或 REVIEW 状态。

### Watch Index 不是概率

界面显示 `Watch Index 0–100`，含义是“按照当前已经观察到的历史，此刻/未来某个时段有多值得重点蹲守”的经验排序。

它不是：

- “未来一小时有 73% 概率补货”；
- OVH 的真实库存预测；
- 自动下单触发条件。

### 四个分量

当前指数由四个 0–100 分量组合：

```text
40%  星期/时段活跃度
30%  补货间隔到点程度
15%  当前机房策略与历史 DC 的匹配度
15%  典型库存窗口相对轮询周期的捕获余量
```

历史样本按时间衰减。默认衰减半衰期与分析窗口联动：

- 7 天范围：3.5 天
- 30 天范围：15 天
- 90 天范围：45 天
- 全历史：30 天

最长限制为 60 天，避免很久以前的补货模式长期压过新模式。

### Confidence

`Confidence` 单独根据：

- 补货窗口样本数量；
- 可计算的补货间隔数量；
- 可用于窗口寿命统计的闭合窗口；
- 是否跨 Commander 重启盲区；

生成。样本少时界面会标记“样本不足”，不会把一个偶然补货渲染成高可信规律。

### 未来 24 小时曲线

雷达页会为当前选择的目标计算未来 24 个整点的 Watch Index。

模型时钟固定使用 **UTC**，避免 VPS/浏览器所在时区变化或夏令时切换把历史星期/小时格子混在一起。界面峰值也以 `Z` 标记显示。

### 机房策略会影响预测，但预测不会影响下单

例如当前策略是：

```text
只接受 GRA / RBX
```

而某个型号历史补货绝大部分只出现在 BHS，那么它的 `DC 匹配` 分量会降低。

反过来，改变机房策略后 Watch Index 会重新计算；但自动下单链仍然只根据**真实实时库存**执行：

```text
真实 AVAILABLE
→ DC 策略
→ 付款周期
→ 预算
→ checkout
```

不会出现“预测分高，所以没库存也去下单”的行为。


## v0.7：策略回放实验室

v0.7 在库存雷达之上增加一个完全独立的历史回放层。它不会参与真实 checkout，也不会改变监控/自动下单状态。

### 可以比较什么

- 同一目标的不同轮询间隔，例如 `5,10,15,30,60,120` 秒；
- 当前真实 DC 策略；
- 任意机房；
- 固定机房；
- 白名单；
- 优先集合 + 是否允许回退；
- 排除列表；
- “至少保留最佳历史捕获率 X%”的推荐间隔；
- 每目标每天最大 API 调用次数约束。

### 相位回放，不是随机抽样

固定间隔轮询存在一个相位问题。例如 30 秒轮询可能落在每分钟的 `:00/:30`，也可能落在 `:17/:47`。

v0.7 不随机选某一个相位，而是解析计算一个完整轮询周期内**所有可能相位**中，有多少比例会命中历史库存窗口。因此输出的是 phase-averaged capture rate。

如果一个窗口持续 10 秒，而假设每 30 秒轮询一次，在没有其他信息时，单窗口的名义相位捕获比例约为 `10 / 30 = 33.3%`。如果窗口跨越一个完整轮询周期，则所有相位都会命中，捕获比例为 100%。

多个分离的可用时间段会在轮询相位圆上做区间并集，而不是简单把持续时间相加后截断。

### DC_CHANGE 按时间段参与回放

例如历史窗口：

```text
10:00:00  AVAILABLE  GRA
10:00:30  DC_CHANGE  RBX
10:01:30  SOLD_OUT
```

模拟“固定 GRA”时，只把前 30 秒视为符合 DC 策略；后 60 秒不会错误地当成 GRA 仍然可用。

### 保守 / 名义 / 乐观边界

v0.5+ 的历史事件记录了检测边界当时的轮询周期。回放会构造：

```text
保守窗口：从 SOLD_OUT 检测边界向前扣除一个 end poll interval
名义窗口：第一次 AVAILABLE 检测 → SOLD_OUT 检测
乐观窗口：第一次 AVAILABLE 检测边界向前扩一个 start poll interval
```

这是检测边界不确定性的包络，不是对真实库存寿命的断言。

旧日志如果没有 poll interval 元数据，仍可参与“名义”回放，但不会伪造保守/乐观边界；界面会显示边界覆盖率。

### 推荐轮询间隔

默认判据：

```text
在测试过的间隔中，选择仍保留最佳名义捕获率至少 95% 的最慢间隔。
```

例如：

```text
5s   100%   17,280 calls/day/target
15s   99%    5,760 calls/day/target
30s   96%    2,880 calls/day/target   ← 推荐
60s   80%    1,440 calls/day/target
```

这样不会因为 5 秒比 30 秒只多一点历史捕获收益，就默认把 API 请求量放大 6 倍。

还可以设置 `每目标最大 API 调用/天`，让推荐结果同时满足调用预算。

### 一个非常重要的限制

策略回放只对**历史 watcher 已经观察到的补货窗口**进行模拟。

它可以回答：

> 对这些已知窗口，如果当时改成 60 秒轮询，会有多大相位概率错过？

但不能回答：

> 如果当时用 5 秒轮询，是不是还会发现 17 个历史上完全没记录过的短窗口？

后者没有观测证据，v0.7 不会补造数据。因此“更快轮询”的回放收益只能解释为**对已知窗口的捕获能力**，不能当成历史真实漏单率。

### CSV

策略回放结果可以从浏览器直接导出 CSV，包含：

- interval
- calls/day/target
- comparable episodes
- DC eligible episodes
- conservative / nominal / optimistic capture rate
- boundary coverage
- recommendation flag


### 组合采购回放：priority + budget

同一页面还提供“组合采购回放”，只读取**当前已经勾选 `autoOrder` 的目标**：

- 当前 `orderPriority`
- 当前 `desiredQty`
- 当前 DC 策略
- 已知的每单预算预留
- 指定的模拟总预算

然后对所选轮询间隔的所有整数秒相位逐一重放。

例如：

```text
KS-LE-6  priority=100  desiredQty=1  reserve=€100
KS-LE-5  priority=50   desiredQty=1  reserve=€100
模拟预算=€100
```

如果两个目标在同一个轮询时刻都被捕获，LE-6 会先处理并占用预算；LE-5 会记为 `budgetBlocked`。

注意：priority 只决定同一执行时刻的处理顺序。一个低优先级目标如果在更早的历史时间先出现，真实逻辑本来也可能先购买并消耗预算，所以组合回放同样保留这个行为；它不会把预算永久预留给未来的高优先级目标。

为了避免伪造金额，有限预算回放只接受以下已有预算证据：

1. 目标手工设置的 `budgetReserveOverride`；
2. 之前预算预检保存的 `budgetReserveAmount`；
3. 已解析的 `resolvedPriceAmount` 加当前预算缓冲。

如果目标没有任何可辩护的预算金额，在有限预算模拟中会记为 `reserveUnknownBlocked`，而不是用目录月价乱猜。

组合回放同样不会调用 `order`，不会修改 `completedQty`，并且从 0 台模拟购买到当前 `desiredQty`；这是“如果当时用现在这套策略”的 backtest，而不是恢复现实订单状态。


## v0.8：自动策略优化器 / Pareto 前沿

v0.8 在 v0.7 回放引擎上增加只读的自动策略搜索。优化器不会修改任何 live settings，不会改变 target，也不会调用 `order`。

搜索维度：

- poll interval
- DC policy
- execution priority profile
- simulated budget limit

默认 DC 候选包括当前策略、any、历史中实际出现过的固定 DC，以及当前 selected 集合的 whitelist / priority + fallback 组合；扩展模式还会逐 DC 测试 exclude。

Priority 默认候选包括：

- 当前优先级
- 等优先级
- 低预算优先
- 高预算优先
- 稀缺目标优先
- 高频目标优先

自动下单目标不超过 5 个时，可选择 exhaustive，搜索全部目标顺序排列。候选总数受 `maxCandidates` 限制，避免组合爆炸。

预算候选留空时由当前数据推导：当前剩余预算（如有）、各目标已知 reserve 的累计断点，以及 unlimited。也可以手工输入如 `100,200,400,0`，其中 0 表示 unlimited。

### Pareto 目标

优化器不把所有东西压成一个不可解释的综合分。候选方案按以下多目标判断支配关系：

1. 最大化加权目标完成度；
2. 最大化平均买到台数；
3. 最小化总 polling API calls/day；
4. 最小化平均预算占用；
5. 最小化预算暴露上限（unlimited 被视为无限暴露）。

“加权目标完成度”的权重始终使用**当前真实 target priority**，即使优化器正在搜索另一种执行 priority 顺序。因此搜索执行顺序不会偷偷重新定义用户真正偏好的目标。

推荐点默认从 Pareto 前沿中选择：先保留至少 95% 的最佳加权完成度，再优先选总 API 调用最少的方案，其后比较平均预算占用、预算暴露和平均购买量。

和此前所有 replay/prediction 一样，优化器只能处理历史 watcher 已经观察到的窗口，不能恢复过去从未被记录的补货。


## v0.9：Live 测试修复

- 修复 `check` 在“全部无货”时 exit code=1 导致 RAM/storage 配置被丢弃。现在先解析输出，再看退出码。
- 精确目标轮询同样修复：可解析的 unavailable 行不再被错误标记成 POLL_ERROR。
- availability 完全没有行时，自动使用 `check --list-options` 从目录恢复 mandatory memory/storage 配置，因此售罄服务器仍能显示和预配置。
- 全局付款组合不再硬编码月付/12 月预付。点击“扫描 OVH 付款组合”会对当前目录 Plan 执行 `order --list-prices`，汇总实际 duration/mode，并持久缓存。
- 修复 Web 每 3 秒状态刷新覆盖正在编辑的运行参数；出现“● 有未保存修改”后，后台刷新不会重置表单。
- 价格拆分为“目录月价”和“结算价预览”。结算预览按当前全局/目标付款组合读取 `--list-prices`。
- 自动下单预算预检改为：当前付款组合 Plan 价格 + 已选 memory/storage option 的同周期价格，再应用预算缓冲。
- `catalogMonthlyPriceCap` 明确改名为“目录月租价格上限（初筛）”，它不是总付款预算。总预算/单次预算仍由预算策略控制。


## v0.10：配置级周期价格修正（Live Test Fix 2）

v0.9 主表的“结算价预览”实际上只读取 `order --list-prices` 的 **Plan 基础周期价**，因此同一个 Plan 下不同 RAM/storage 配置会错误地显示同一个数字。

v0.10 改为两级缓存：

```text
price-cache.json
  └─ Plan 的 duration/mode 基础价格

config-price-cache.json
  └─ Plan + duration + mode 的 mandatory option 价格
```

显式点击“扫描 OVH 付款组合 + 配置价格”后，Commander 会：

1. 扫描各 Plan 的 `--list-prices`；
2. 对当前全局付款组合以及目标覆盖组合读取 `--list-options`；
3. 按目录行的 memory/storage 精确映射 option；
4. 将其他 mandatory family 只有在价格无歧义时才计入；
5. 生成配置级周期商品价估算。

主表现在使用：

```text
Plan 周期价
+ 精确 memory option 周期价
+ 精确 storage option 周期价
+ 其他无歧义 mandatory option 周期价
= 配置周期价估算
```

如果 option 价格尚未读取或存在歧义，界面只显示 **基础 Plan 价格 +「配置加价待读取」**，不会再把基础价伪装成整套配置总价。

### 仍然不等于最终信用卡扣款

“配置周期价估算”是 OVH CLI 可见的商品周期价，默认按未税价格理解。以下项目如果 CLI 没有暴露，仍不会被猜测：

- VAT / 税费
- setup fee
- 其他一次性收费

因此列名不再使用“结算价”。真正自动下单预算会使用同一套配置级估价，再叠加用户设定的百分比/固定预算缓冲。

### 启动初期付款扫描

目录尚未加载时，“扫描 OVH 付款组合 + 配置价格”按钮保持禁用并显示“等待服务器目录…”。后端也会对目录加载状态进行显式检查，避免零 Plan 扫描产生误导性报错。


## v0.11：OVH 原始配置价格引擎

v0.11 不再把 `kimsufi-notifier list` 的 Plan 基础月价当作每个 RAM/storage 配置的月价，也不再依赖 `order --list-options` 的文本价格列来计算配置价格。

价格扫描直接使用 OVH 公共 Order Cart API：

```text
POST /order/cart
GET  /order/cart/{cartId}/eco?planCode=...
GET  /order/cart/{cartId}/eco/options?planCode=...
```

这些接口不需要 OVH 账户凭证；真实下单仍由 `kimsufi-notifier` 与现有 OVH key 链负责。

扫描后每个精确配置会得到两套互相独立但同源的价格：

```text
配置月价 = P1M/default 的 Plan + memory + storage + 其他 mandatory option
配置周期价 = 当前选择 duration/mode 的同一套配置价格
```

重要语义：

- API 明确返回 `0` 的 option = 免费，可以参与精确总价；
- API 没有对应 duration/mode 的 option price = **未知**，不会当作 0；
- 配置月价未知且启用了“配置月租价格上限”时，自动下单会保守阻止；
- setup fee、税和其他一次性费用仍不混进“配置月价/周期价”；预算 buffer 继续作为额外保护。

v0.11 新增：

```text
data/ovh-pricing-cache.json
```

升级后保留旧 `data/`，启动并等服务器目录加载完成后点击一次：

```text
扫描 OVH 付款组合 + 配置价格
```

即可建立新价格缓存。


## v0.12：旧 SKU option 语义映射

现场测试表明 OVH 某些旧 SKU 的 availability generic token 与 cart option planCode
并不是完全同名。v0.12 将配置识别统一为：

1. 完整 order option planCode 精确匹配；
2. generic + planCode 精确匹配；
3. 去 SKU/version 后缀的 canonical 匹配；
4. 语义匹配：
   - memory：GB 容量、ECC、频率；
   - storage：磁盘数量、单盘容量、NVMe/SSD/HDD/SAS，多组 hybrid 也分别匹配。
5. 如果最高候选与第二候选过近，拒绝猜测并保留 unknown。

价格预览和真实 order option 解析现在使用同一个 matcher，避免“UI 能认出配置，
checkout 却找不到 option”的分裂。

价格 breakdown 内部保留 `matchMethod / matchScore / matchReasons / genericValue`，
方便后续诊断 OVH 新的异形 SKU。


## v0.13：基础默认配置 + 跨 family option 识别

现场测试发现部分 OVH 老 SKU 的基础 memory/storage 不出现在 `/eco/options` 中。
程序现在对所有 Plan 缓存 `check --list-options` 的 `default=true` 元数据：
如果精确配置是 catalog 默认项且 cart 中没有对应 addon，则视为**已包含在基础 Plan**，加价为 0，真实下单时不传该 family 的 `--item-option`。

非默认项仍会在所有 raw mandatory options 中做跨 family 语义匹配；明显属于相反 family 的候选会被排除，模糊候选继续 unknown。

表格最后新增“诊断”按钮，可查看该行的 catalog defaults、raw cart options、Plan prices、月付/当前周期估价和 matcher 诊断。


## v0.14：修复空 description 导致 default=true 被读成 False

现场测试确认，部分旧 SKU 的 `check --list-options` 行在 description 为空时形如：

```text
storage=softraid-2x4000sa              true
```

v0.13 会把第二列 `true` 错当成 description，因此 `default` 被保留为 False，导致基础内存/硬盘继续显示 `option_missing:*`。

v0.14 改为从行尾先解析 `true/false`，再解析 option 与可选 description。

同时 `catalog-option-cache.json` 升级为 schema 2；v0.13 及更早生成的旧缓存会自动失效，避免升级后继续读取错误的 default=False。重新扫描一次付款组合/配置价格即可建立新缓存。


## v0.15：Availability ≠ Orderability

现场诊断确认 OVH availability 数据会返回当前 cart 中不存在的配置组合。例如：

- `24sk50-v1` availability 返回 `softraid-2x4000sa`，但 cart/options 不提供该 storage；
- `27skle03-v1` availability 返回 64GB memory，但 cart/options 只提供 32GB；
- 部分旧 SKU availability 还会返回旧频率或已消失的 storage token。

v0.15 不再把这类记录解释成“价格匹配失败”，而引入三态可下单性：

- `orderable`：配置能映射到 cart option 或明确的 catalog default；
- `availability_only`：库存接口中存在，但当前 cart 无法构造该配置；
- `unknown`：尚未完成 cart/price 扫描。

Availability-only 配置仍保留在目录里供观察，但：

- 主表明确标记 `Availability-only`；
- 不再显示误导性的“配置价未知”红色错误；
- 可以查看库存；
- 自动下单控件被禁用；
- 后端也会再次拒绝为这类目标启用/执行自动下单；
- 价格筛选不把基础 Plan 价冒充配置价。

“可下单性”筛选可单独查看这些上游幽灵记录。

诊断窗口现在也会返回该行的 `orderability` 结果。


## v0.16：Web 设置编辑态 / 3 秒刷新修复

v0.15 的 Web 前端存在一个全局状态 bug：`settingsInitialized` 从未设置为 `true`，
因此每 3 秒 `/api/state` 刷新都会无条件重新绘制设置表单。表现包括：

- Telegram Chat ID 输入后自动消失；
- Bot Token 环境变量名无法修改；
- 通知、预算、运行参数等输入被后端旧值覆盖；
- 部分自动保存设置存在请求进行中被旧状态重绘的竞态。

v0.16 改为按区域维护草稿状态：

- `runtime`
- `budget`
- `notifications`
- `strategy`

正在编辑的区域不会被后台刷新覆盖；库存、服务器表格、运行状态等仍继续刷新。
保存某一区域只清除该区域的 dirty 状态，不会覆盖其他区域尚未保存的内容。
机房策略自动保存期间也会锁住该区域的重绘。


## v0.17：State Pipeline / Pending 请求修复

v0.16 在大目录或较慢机器上可能出现：

- `/api/state`、`/api/analytics` 长时间 Pending；
- 保存设置后 UI 先跳回旧值并卡在“正在保存”；
- 浏览器继续每 3 秒发新的 `/api/state`，请求不断堆积；
- Chrome 同源 HTTP/1.1 连接槽被占满后，甚至新页面的 `app.js` 也会 Pending；
- `/api/health` 仍能返回 200，因为它不经过昂贵的完整状态构建。

v0.17 做了三层修复：

1. **后端 state snapshot stale-while-revalidate**
   - 完整快照构建不再长时间持有 `state_lock`；
   - 同一时刻只允许一个昂贵快照构建；
   - 其余并发 `/api/state` 立即返回最近一个完整快照，不排队重复计算；
   - orderability 只计算一次并复用于月价/周期价预览。

2. **前端 single-flight + timeout**
   - `/api/state` 同时最多一个请求；
   - `/api/analytics` 同时最多一个请求；
   - state 默认 8 秒超时，analytics 12 秒；
   - 长时间价格扫描使用独立 180 秒超时，不受普通 API timeout 影响。

3. **设置保存直接采用 POST 返回值**
   - 保存成功后立即用 `/api/settings` 返回的新 settings 更新前端；
   - 不再先清 dirty、再等待 `/api/state` 才确认保存；
   - 通知、预算、运行参数、机房策略都统一使用这一模式；
   - 后台 3 秒刷新仍然正常，但不会制造“旧值回跳窗口”。

`/api/health` 现在额外返回：

- `snapshotBuilding`
- `snapshotAgeMs`
- `snapshotLastBuildMs`

方便判断后端是不是正在构建完整 state。


## v0.18：无人值守自动下单安全加固

针对无人值守 + `--auto-pay` 做了金融安全审计，并修复一个真实的重复购买窗口：
如果 OVH 已返回 `order completed:`，但 success receipt / budget ledger / targets.json 之一随后发生 OSError，
v0.17 外层可能把这个 OSError 误当成“文件锁未取得”吞掉，从而在同一进程下一轮再次尝试。

v0.18：

- OSError 只在“取得文件锁”阶段作为正常竞争处理；checkout/persistence 内部 OSError 不再被吞。
- checkout 前重新检查持久 receipt、REVIEW marker、active-order marker。
- 残留 active marker 在当前进程也会立即进入 REVIEW，绝不自动重试。
- active/review/success receipt 均 fsync 后才继续。
- success receipt、预算账本、target quota 全部持久化成功后才删除 active marker。
- 达到 desiredQty 后自动把该目标 `autoOrder=false`。
- 任意模糊 checkout 进入 REVIEW 时，全局 `autoOrderArmed=false`，停止其他目标继续消费预算。
- `order completed:` 只有在 CLI exit code 0 时才接受为成功。
- 删除再添加相同 target 时，会从 success receipts 恢复 completedQty。
- v0.18+ 增加用户级全局 instance lock，避免从两个不同解压目录同时运行两份 Commander。
- 默认 `budgetPolicy.requireFiniteForAutoPay=true`：无人值守自动支付必须启用预算闸门且 `totalLimit > 0`。

注意：预算基于 OVH public pricing 的未税配置周期价 + 自定义 buffer。最终信用卡扣款中的税/setup/其他一次性费用仍需用 buffer 覆盖；程序没有 OVH 侧的最终 invoice hard ceiling。


## v0.19：目标控件稳定状态 + Tray/Backend 解耦

### 行级目标控件不再闪回旧状态

`监控 / 自动下单 / 数量 / 优先级 / 高级设置` 使用 per-target optimistic pending 状态。
POST 发出后，后台 3 秒刷新即使暂时返回旧 snapshot，UI 仍保留刚才的选择，直到服务端快照明确确认。
后端同时引入 snapshot generation：target/settings 修改会主动使缓存失效；修改过程中正在构建的旧 snapshot 不允许覆盖新缓存。

### Tray 与 Commander 解耦

`KimsufiTray.json` 单独定义 Tray 要连接的服务地址，以及是否允许启动本地后端。
远程模式示例见 `KimsufiTray.remote-example.json`：

```json
{
  "serverHost": "192.168.19.1",
  "serverPort": 8765,
  "startBackend": false,
  "allowStopBackend": false
}
```

远程模式下 Tray 不启动 Python 后端，也不显示“停止 Commander”菜单；如果服务暂时离线，Tray 会保持运行并自动重连。

Backend 的 bind host/port 也独立放在 `KimsufiServer.json`，`start-live.cmd` 会读取它。例如宿主机给 VM/LAN 使用：

```json
{ "bindHost": "0.0.0.0", "port": 8765, "openBrowser": true }
```

注意：当前 Web/API 没有登录鉴权。监听 `0.0.0.0` 时建议用 Windows Firewall 只允许指定管理机/VM IP 访问该端口。


## v0.20：Web/API Bearer Token 鉴权

v0.20 为远程 Web / Tray 增加可选的管理 Token。默认仍为关闭，以兼容本机升级；远程模式建议开启。

`KimsufiServer.json`：

```json
{
  "bindHost": "0.0.0.0",
  "port": 8765,
  "openBrowser": true,
  "authEnabled": true,
  "authTokenEnv": "KSC_API_TOKEN"
}
```

Token 本体只从进程环境变量读取，不写入 JSON。若 `authEnabled=true` 但环境变量缺失或短于 24 字符，Commander 会拒绝启动，而不是降级成无鉴权。

```powershell
.\generate-api-token.ps1
```

远程 Tray 只保存环境变量名 `apiTokenEnv`，不会把 Token 写入 JSON。浏览器默认把 Token 放 `sessionStorage`；只有勾选“在此浏览器记住”才进入 `localStorage`。

路由策略：静态 UI 与 `/api/health` 可公开；`/api/auth/check` 及其他业务 `/api/*` 均受 Bearer Token 保护。未认证 health 只暴露最小 liveness 信息。

Bearer Token 不加密 HTTP。可信 LAN/VM 网络可配合 Windows Firewall；跨不可信网络请使用 HTTPS、WireGuard 或 Tailscale。


## v0.20.1 test-build note

Fixes the authenticated API dialog UX: when authentication is already valid, the dialog can now be dismissed with the close button, the explicit Close action, Escape, or by clicking the backdrop. Mandatory authentication prompts remain non-dismissible until a valid token is supplied or the token is deliberately forgotten.


## v0.20.2：认证交互状态机整理

- 未认证且浏览器没有 Token：隐藏无意义的“忘记 Token”按钮，只保留连接操作。
- 未认证但浏览器仍保存失效 Token：显示“重新认证 + 清除已保存 Token”。
- 已认证：显示“更换 Token + 注销并清除本地 Token + 关闭”。
- API Token 输入框默认掩码，增加显示/隐藏按钮。
- Token 为空时禁用连接按钮；输入后自动启用，Enter 可提交。
- 认证失败在弹窗内给出持久错误提示。
- HTTP 明文警告仍根据浏览器实际 `location.protocol` 动态判断；HTTPS 会自动隐藏。


## v0.20.3：认证弹窗布局整理

纯前端视觉整理，不改变 Bearer Token、Tray 鉴权或自动下单逻辑。

- “记住 Token”改为左对齐的独立选项行，不再受全局 checkbox 布局影响。
- localStorage 风险提示作为次级说明显示。
- Token 输入框与显示/隐藏按钮统一高度和间距。
- 认证状态、操作按钮、HTTP 警告重新建立视觉层级。
- 小屏幕下按钮自动改为两列/整行布局。


## v0.21.4 Windows PowerShell 5.1 encoding hotfix

All PowerShell scripts are shipped as UTF-8 with BOM so Windows PowerShell 5.1 decodes Chinese UI text correctly. This fixes parser cascades where mojibake could make otherwise valid ASCII strings such as `"Process"`, `"Bearer"`, or `"admin"` appear as unexpected tokens.


## v0.21.5：Tray 授权弹窗原生盾牌图标

- 将 WinForms 标题中的盾牌 emoji 替换为 Windows 原生 SystemIcons.Shield。
- 避免 Segoe UI / GDI+ 字体回退把盾牌显示成方框、圆圈或 “O”。
- 仅调整 Tray 授权弹窗标题视觉，不改变 Read/Admin Step-up 权限逻辑。


## v0.21.6：Tray 网络 I/O 与 UI 线程解耦

修复后端卡住、退出或网络不可达时，Windows Tray 菜单和 Admin Step-up 窗口一起假死的问题。

运行期间的 Commander HTTP 请求改为基于 `System.Net.Http.HttpClient` 的异步 Task：

- WinForms UI 线程不再执行阻塞式网络请求；
- 100ms completion pump 只消费已经完成的 Task，不等待网络；
- `/api/state` 轮询采用 single-flight，前一个请求未完成时不会叠加新请求；
- Admin Token 验证、立即轮询、刷新目录全部异步执行；
- Admin 操作采用 single-flight，避免用户连续点击时堆积多个管理请求；
- `requestTimeoutSeconds` 继续作为网络超时上限；
- 后端离线时 Tray 菜单、退出、授权窗口仍保持响应；
- 后端恢复后自动重新探测并恢复 Read/Admin 状态；
- 主动“降回 Read”不再同步访问后端。

本地一体模式在 WinForms 消息循环启动**之前**仍保留一次有界的同步健康检查，用于避免重复启动本地 Backend；它不会影响 Tray 运行后的 UI 响应。


## v0.21.7：Tray 网络错误语义修复

修复 v0.21.6 在 Admin Step-up 验证时将网络失败误报为 Token 错误的问题。

Tray 现在区分：

- 请求超时：提示 Commander 未返回响应，Token 尚未验证；
- 网络不可达 / 连接失败：提示无法连接 Commander，Token 尚未验证；
- HTTP 401：才判定 Token 无效或已变更；
- HTTP 403：提示服务器拒绝 Admin 权限验证；
- HTTP 5xx：提示 Commander 服务端错误。

同一错误分类也用于后台连接探测、状态轮询和 Admin 操作失败提示。网络故障不再被解释为凭证错误。


## v0.21.8：Tray Admin 验证去重与单实例保护

修复 Admin Step-up 在网络异常/后端切换场景下可能连续出现两个互相矛盾结果的问题：

- 每次 Admin Token 验证带独立 generation/request id；
- 只有最新一次验证的回调有资格更新 UI 或弹窗；
- 已消费的验证 generation 会立即失效，迟到/重复回调直接丢弃；
- 同一个 Commander 地址只允许一个 Tray 实例，避免测试/升级时旧 Tray 藏在后台同时发声；
- 只有服务器明确返回 HTTP 401 时才显示“Admin Token 无效或已变更”；
- 超时、断网、status=0、未知传输失败只会显示“Token 尚未验证”；
- 200 但角色是 Read 时明确提示“已认证但不是 Admin”。


## v0.21.9：Windows Named Mutex 命名热修

v0.21.8 的 Tray 单实例锁错误地使用了 `Local\\...` 作为 Windows Named Mutex 前缀。
PowerShell 中反斜杠不是字符串转义符，因此实际生成了双反斜杠名称，Windows 会以
“文件名、目录名或卷标语法不正确”拒绝创建 Mutex。

v0.21.9 改为：

- 正确使用单个 `Local\` 命名空间前缀；
- 对 `scheme + host + port` 使用 SHA-256，并取 32 位十六进制作为稳定实例键；
- 避免 IPv6、特殊字符、超长主机名影响 Named Mutex 名称；
- 使用显式 `New-Object -TypeName ... -ArgumentList` 构造 Mutex。

权限、Admin Step-up、异步网络与错误语义逻辑均未改变。



## v0.21.11 memory-pressure hardening

This build integrates the v0.21.10 datacenter hotfix (`--datacenter` -> `-d`) and hardens the Web/API path against memory exhaustion:

- JSON responses are streamed instead of building a full Unicode string and a second UTF-8 byte buffer;
- the 3-second Web UI refresh uses a lightweight `/api/state?light=1` view and keeps heavy catalog/pricing data client-side between full refreshes;
- stock-history cache hits no longer duplicate the entire parsed history list;
- `/api/health` and `/api/state` expose Python bitness and memory-pressure diagnostics;
- a `MemoryError` disarms global auto-order fail-closed and drops the heavyweight snapshot cache;
- `start-live.ps1` prefers a 64-bit Python 3 runtime when available and warns when only 32-bit Python is selected.

64-bit Python is strongly recommended on Windows. A 32-bit Python process has a much smaller address space and can fail even when the machine still has plenty of physical RAM.

## v0.21.10 storage-exhaustion recovery

- Disk-full/quota-full errors no longer kill the stock worker through a second logging failure.
- Storage faults fail closed: auto-order is disarmed in memory immediately.
- The worker remains alive, probes storage recovery, and resumes monitoring automatically after writes are durable again.
- Auto-order stays disarmed after recovery and must be explicitly re-armed by the operator.
- `/api/health` and `/api/state` expose worker/storage health.

## Third-party dependency

This project invokes `TheoBrigitte/kimsufi-notifier` as an external executable. It is not bundled here and is distributed by its upstream author under the MIT License. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

MIT. See [LICENSE](LICENSE).

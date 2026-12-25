# Joker 群管客户中心

从 `1.11.537` 起，Linux 网站在一个 MySQL 库 `joker_portal` 中分表保存数据。每个登录账号在 `portal_users` 中对应一个用户。用户可绑定多个群，`portal_group_access` 记录群归属。管理员在“用户管理”中可按账号、邮箱、用户 ID、群号和状态筛选，并查看用户的群配置、图片和反馈数量。

| 表 | 保存内容 |
| --- | --- |
| `portal_settings` | 站点设置和群默认值 |
| `portal_group_configs` | 群基础配置、开机状态和兼容字段 |
| `portal_feature_switches` | 各群的功能开关 |
| `portal_feature_settings` | 各群的功能参数 |
| `portal_group_sections` | 自动回复、定时任务、子管理员等分群规则 |
| `portal_group_config_snapshots` | 同步版本、授权状态和完整兼容快照 |

升级前备份现有数据库，确认 `web_client/.env` 中的 `JOKER_WEB_DATA_MODE=remote` 和 `JOKER_WEB_MYSQL_DATABASE=joker_portal`。如果设置了 `JOKER_WEB_DATABASE_URL`，连接以该地址为准。安装器自动建表并分批迁移旧快照。各业务表通过 `snapshot_id` 关联快照，再按 `group_id` 找到所属用户。配置和快照在同一个事务内保存。

从 `1.11.538` 起，只有安装和升级阶段会检查旧站的 `.astrbot-data`。自定义数据根目录可提前设置 `JOKER_WEB_LEGACY_DATA_DIR`。安装器会分别核对全局公开默认值和 `plugin_data/qqadmin/group_configs` 中各已绑定群的配置。已有数据库配置优先，仅有授权信息的群可以补录旧配置。网站常规启动、查看和保存群配置都使用 MySQL。升级后可在用户详情核对绑定群和配置数量。

群管、RCON 和娱乐共用功能开关表和参数表，分别按群和功能键查询。回复、定时任务、分群管理员、抽奖活动与奖项保存在 `portal_group_sections`。数据库查询失败时，群配置页返回 503 并提示重试。分表缺项时，网站可读取 MySQL 中同群的完整兼容快照，并在下次加锁保存时修复分表。

执行端按群上报的签到和 SteamID 绑定摘要保存在 `portal_group_client_sync.runtime_json`，群快照同时保存主执行端的摘要。漏报时保留上次记录并标记为待上报，收到明确的空列表才清空。完整签到历史、抽奖流水及本地缓存仍由 Windows 插件管理。

`1.11.478`：同步完成按在线电脑的真实确认判断，离线电脑的待同步版本单独保留。尚未确认最新版本的 Windows 仍不能覆盖 Linux；已经确认的 Windows 可以上传新修改，不受其他电脑离线影响。网页状态、用户群组和后台群组显示同一套结果。

`1.11.477`：分群“获取 Windows 配置”会即时通知已绑定电脑，支持超时重试；用户登录不再自动排队补传。Linux 保存的未应用配置仍优先，不会被一次补传覆盖。


首次部署可打开 ZIP 根目录的 `setup.html`，填写域名、已有 MySQL 数据库及账号密码、管理员账号与路径，下载安装配置并按页面命令运行；也支持 `bash install.sh` 交互填写。安装器验证连接并建表，升级保留现有数据库和密钥。服务器需具备可用 MySQL、Python、systemd 和反向代理环境。

后台更新同一时间只接受一个任务；重复上传会被拒绝，更新目录至少保留 768 MB 可用空间。root 更新服务使用较低 CPU/磁盘优先级和内存上限，单次任务最长 30 分钟。升级安装器后才会应用新的 systemd 资源设置。

双端同步最多并行处理四个数据库写事务；重叠分群仍串行。数据库繁忙时返回带 `Retry-After` 的状态，Windows 保留本地数据，延后重试并继续复用 HTTPS 连接；轻量心跳与配置写入独立。

分群“AI 回复”默认关闭。填写机器人电脑可访问的 Ollama 地址、已安装模型名并启用后，在群里使用 `AI 问题` 或 `/AI 问题`；可勾选艾特触发。`127.0.0.1` 指运行 Windows 插件的电脑，Ollama 在另一台服务器时应填写那台服务器的可访问地址。需要 Bearer 密钥时，在 Windows 运行环境设置 `OLLAMA_API_KEY`。上下文只保存在 Windows 内存，按机器人、群、成员隔离；不会上传聊天历史。

后台按日常管理、服务配置和维护组织导航，用户中心保留自己的群组及账号入口。手机端使用可关闭的抽屉导航。分群功能页切换保留当前页面草稿，离开页面前会提示未保存内容；草稿不写入浏览器存储，提交对应表单后才会保存和同步。

`static/workspace.css`、`static/workspace.js` 和本地 Lucide 图标由管理员与用户模板共用，发布时须与原有静态文件一起更新。静态缓存版本会随这些资源变化，不依赖外部 CDN。

独立的客户网页后台。Linux 服务器只保存网页账号和可编辑的群配置；电脑上的 AstrBot/Joker 主动拉取配置并执行群功能。客户使用邮箱验证码注册独立网页账号；群授权卡密只在登录后用于登记群聊。卡密续费或更换不会影响客户账号。

推荐使用“本地主控 + 远程网页”模式：Windows 本地 AstrBot 是唯一群功能执行端，主动连接服务器网页上传状态并拉取客户改动。服务器无需访问你的电脑，也不要求公网 IP、端口映射或内网穿透。电脑关闭时网页仍能保存配置，待 AstrBot 恢复运行后自动应用；电脑关闭期间机器人不会处理群消息。

管理员后台的“执行端”页面提供 Linux 迁移预留开关，以及受同步令牌保护的 `GET /api/runner/v1/capabilities` 接口。该开关目前只记录迁移计划，**不会**在 Linux 启动机器人，也不会停止 Windows；未来 Linux 运行器会通过此接口识别环境并完成独立的接管确认。

管理员后台的“更新”页面支持上传后续 Linux 网页部署 ZIP 包。网页不会直接执行或完整解压上传文件：它只限制请求大小、检查扩展名并以私有权限暂存，随后在页面响应发出后创建由 root systemd 任务处理的更新请求。root 安全接收器才是权威验证点，会在 root 专用目录中检查 ZIP 路径、符号链接、文件数量、解压大小和清单 SHA-256，再执行安装。提交时必须填写服务器 `/root/joker-web-update-key.txt` 中的独立授权码；该授权码不写入数据库或网页日志。更新仅替换 Linux 网页服务，Windows AstrBot/NapCat、群配置权威数据和本地缓存不会被上传或改写。

管理员“网页更新”页面会同时显示当前正在运行的版本、实际部署包文件名、安装完成时间、更新任务状态和已通过清单校验的目标版本。当前版本来自安装器在健康检查成功后写入的 `.joker-web-release.json`，不会根据上传文件名猜测；旧安装尚未写入该标记时显示“未记录”，升级一次完整部署包后即可补齐。

## 两种数据模式

- `remote`（推荐）：网页可单独部署到宝塔。MySQL 保存账号、分群配置投影、脱敏授权摘要、同步状态和操作日志。本地插件每隔一段时间主动同步。
- 同步范围按网页账号绑定群划分：Windows 首轮只协商范围，绑定群才持续上传配置、运行摘要和消息记录；未绑定群仅发送首次卡密登记所需的脱敏授权投影，不上传完整分群配置。
- `local`（兼容）：网页和 AstrBot 在同一台机器，直接读取 `plugin_data`。仅适合本机调试或同机部署。

远程模式不会上传完整签到历史、原始授权卡密、授权密钥、主人账号或 NapCat/QQ 登录资料。Windows 会按心跳上传受限的黑名单/统计只读摘要，供分群页面查看；这些运行数据独立存储，网页保存配置不会覆盖它们。自动回复、定时任务、分群管理员等客户可编辑配置会同步。

启用后台“群消息记录显示”后，Windows 会上传脱敏动作摘要（时间、群号、动作、用户号、消息类型、消息 ID 和简短状态）。管理员可再单独开启“同步已授权群的消息接收与机器人回复”：此时仅同步当前已授权分群的可读文字、@ 和 `[图片]` 等安全媒体标记，客户只能查看自己已绑定群的记录。图片 URL、Windows 路径、卡密和私聊内容不会上传；关闭该子开关后 Windows 不再保存或上传新的消息正文。

网页自动回复可添加文字、图片或两者。Linux 会校验并保存图片，分群配置只保留图片资源 ID 和哈希；Windows 机器人在下一次 HTTPS 同步时使用现有同步令牌主动下载、校验哈希并缓存到本地后发送。因此无需向 Windows 暴露公网端口，也不会把图片、令牌或固定域名写入规则。

Windows 插件定期通过 HTTPS 拉取分群配置。Linux 的 JOKER_WEB_SYNC_TOKEN 应与 Windows 的 web_sync.sync_token 一致。

## 已有功能

- 邮箱验证码注册、邮箱找回密码、账号密码登录、退出和修改密码
- 后台可配置任意标准 SMTP 邮箱（QQ、163、Gmail、Outlook 等），并发送测试邮件
- 客户可提交网页/同步/群管反馈；反馈先入库，后台可记录处理状态与意见，并异步邮件通知管理员
- 支持多个客户账号独立登录，登录会话和账号密码互相独立
- 一个账号可以登记多个已经在群聊完成授权的群
- 授权到期后仍可登录和查看，但配置只读；在群聊激活新卡密后自动恢复
- 网页开机/关机
- 入群审核、欢迎、黑名单、禁言、踢出、撤回、消息记录、签到统计、关键词过滤、文转图等功能配置
- Cron 定时播报、定时全体禁言/解禁
- 精确、模糊、正则自动回复
- 分群管理员和用户专属回复
- 网页数据库（MySQL/SQLite）配置快照与操作审计
- 分群娱乐支持自定义点歌候选等待选歌时间（10-3600 秒）
- 管理员后台统一配置音乐平台 Cookie、音乐名片签名网站和可选凭据；Cookie 与签名凭据加密保存并只随认证心跳传给 Windows，用户端只选择音乐平台和验证对应卡密
- CSRF 防护、签名会话、scrypt 密码哈希和登录频率限制
- 浏览器登录 Cookie 有效期可由 `JOKER_WEB_SESSION_MAX_AGE` 设置（300 秒至 30 天），也可在管理员后台“安全设置”中持久化调整；管理员和客户分别使用 `joker_admin_session`、`joker_user_session`，登录状态互不覆盖
- 独立管理员后台：用户、角色、账号状态、密码、分群、日志和全局配置管理

## 多用户与分群隔离

- MySQL 中每位客户对应一条独立用户记录，可以同时登录使用。
- 同一群配置更新按群行锁串行化；MySQL 连接池大小、临时连接数和等待时间可通过 `JOKER_WEB_DATABASE_POOL_*` 环境变量按服务器规格调整。
- 卡密激活记录决定账号可以登记的群，网页请求不能自行指定群号；账号身份由已验证邮箱决定。
- 每次查看和修改都会同时校验登录用户 ID 与群归属关系。
- 远程模式下网页先保存待同步版本，本地机器人拉取并合并到对应群配置；本地运行数据不会被网页覆盖。
- 同一账号可以管理多个自己的群；同一个群不能同时归属不同客户账号。
- 客户之间不能查看群列表、功能配置、定时任务、回复内容或操作日志。

## 1. 准备 MySQL

已有 MySQL 时，创建一个 UTF-8 数据库和专用账号即可：

```sql
CREATE DATABASE joker_portal CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'joker_web'@'127.0.0.1' IDENTIFIED BY '替换为强密码';
GRANT ALL PRIVILEGES ON joker_portal.* TO 'joker_web'@'127.0.0.1';
FLUSH PRIVILEGES;
```

也可以只用附带的 Compose 启动 MySQL。在执行前先设置两个密码环境变量：

```powershell
$env:JOKER_WEB_MYSQL_PASSWORD="替换为数据库用户强密码"
$env:JOKER_WEB_MYSQL_ROOT_PASSWORD="替换为数据库root强密码"
docker compose -f web_client/docker-compose.mysql.yml up -d
```

## 2. 安装和配置

远程模式的服务器网页可以使用独立 Python 虚拟环境；本地插件使用 AstrBot 当前 Python 环境。

```powershell
python -m pip install -r web_client/requirements.txt
Copy-Item web_client/.env.example web_client/.env
```

编辑 `web_client/.env`，至少修改：

- `JOKER_WEB_MYSQL_PASSWORD`
- `JOKER_WEB_SESSION_SECRET`
- `JOKER_WEB_CARD_PEPPER`
- `JOKER_WEB_DATA_MODE=remote`
- `JOKER_WEB_SYNC_TOKEN`
- `JOKER_WEB_ADMIN_PATH`（可选，默认 `/admin`；例如 `/control-panel`）
两个密钥应使用不同的随机值，可分别生成：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

共生成三个不同随机值：会话密钥、卡密 Pepper、同步令牌。服务器 `.env` 的 `JOKER_WEB_CARD_PEPPER` 和 `JOKER_WEB_SYNC_TOKEN` 还要分别填入本地 AstrBot 插件设置的“远程网页同步 -> 卡密指纹盐/同步令牌”。

本地插件设置：

```text
启用网页同步：是
网页地址：https://你的网页域名
同步令牌：与服务器 JOKER_WEB_SYNC_TOKEN 相同
卡密指纹盐：与服务器 JOKER_WEB_CARD_PEPPER 相同
同步间隔：30
```

保存后同步任务会自动启动或按新配置重建；若当前 AstrBot 版本没有触发配置热加载，再手动重载一次 Joker 插件。首次同步成功后，网页后台会出现群和脱敏授权状态。网页保存任何群配置后，电脑通常会在一个同步间隔内（默认 30 秒）自动拉取并应用。

## 3. 启动

首次使用先创建一个后台管理员：

```powershell
python -m web_client create-admin admin
```

命令会安全读取密码，不会把密码显示在终端或写入命令历史。已有同名账号会被提升为管理员并重置密码。

然后启动网页服务：

在 Joker 插件目录执行：

```powershell
python -m web_client
```

默认访问 `http://127.0.0.1:8765`。数据库表会在首次启动时自动创建。

管理员登录后可从左侧导航进入“管理后台”，可以：

- 查看、创建、启用或停用客户与管理员账号
- 提升/降低管理员角色，重置用户密码
- 远程模式仅查看本地同步的脱敏已使用卡密；生成和删除卡密在本地主人命令完成
- 在“邮箱设置”中配置 SMTP 服务器、端口、加密方式、授权码、发件人和反馈通知邮箱；SMTP 授权码会加密保存且不会显示
- 在“用户反馈”中查看客户意见、邮件投递结果、处理状态和处理意见
- 查看全部群归属、脱敏卡密、授权、开机和功能状态
- 进入任意有效授权群查看或修改分群配置
- 解除网页账号与群的绑定，同时保留机器人授权和分群数据
- 查看全站操作日志及登录来源 IP
- 本机直连模式可修改群管全局基础设置；远程模式必须在本地 AstrBot 插件设置中修改

后台不会显示或覆盖授权密钥、主人账号、数据库密码等敏感字段。不能停用或降级当前管理员自己，也不能移除最后一个有效管理员。

## 4. 客户注册流程

1. 管理员先在网页“邮箱设置”填写 SMTP 参数并发送测试邮件；QQ、163 等邮箱请使用 SMTP 授权码，不要使用网页登录密码。
2. 客户打开网页 `/register`，填写邮箱并获取验证码，设置网页账号和密码；登录页“忘记密码”可用同一邮箱验证码重置密码。
3. 机器人主人在 QQ 中生成卡密；客户在目标群发送 `/激活卡密 卡密内容`，由机器人完成群授权。
4. 客户登录网页，在“登记已授权群组”填写当前已激活卡密。网页自动识别群号，不允许客户手动指定或更换群号。
5. 授权续费更换卡密后，客户只需重新登记新卡密；邮箱、账号和已保存的分群配置不会改变。

网页不会激活、延长或减少授权，只读取群聊产生的授权记录。同一个群只能归属于一个网页客户账号。授权过期后，需要先回到群聊激活新卡密；已有网页账号不需要重新注册。若要给账号增加另一个群，也必须先在另一个群激活卡密，再到控制台登记该卡密。

当本地插件按过期清理策略同时删除某群授权记录和群配置时，下次同步会删除服务器上的配置投影与卡密指纹。网页账号、群归属关系和审计日志保留，但该群会显示无授权且不能编辑，直到本地重新授权并同步。

## 生产部署注意

- 在 Nginx、Caddy 等 HTTPS 反向代理之后运行，并将 `JOKER_WEB_SECURE_COOKIES=true`。
- 生产服务保持 `JOKER_WEB_HOST=127.0.0.1`；反向代理需保留 `Host`、`X-Forwarded-Host` 和 HTTPS 协议头，不能将网页直接公开在 `8765`。Linux 安装会自动写入 `JOKER_WEB_PUBLIC_ORIGIN=https://你的域名`。宝塔/EdgeOne 的完整 Nginx 与 525 排查步骤见 [`deploy/linux/README.md`](../deploy/linux/README.md)。
- 远程模式不上传 `plugin_data`，网页只通过带 Bearer 令牌的 HTTPS 同步 API 接收脱敏投影。
- 不要把 `web_client/.env` 提交到 Git 或发送给客户。
- 只向外开放 HTTPS 端口，不要把 MySQL 端口暴露到公网。
- 本地 `data/plugin_data/auth` 与 `data/plugin_data/qqadmin` 才是权威数据，必须定期备份；MySQL 也应备份账号和网页审计数据。
- 同步令牌和 Card Pepper 泄露后应同时在服务器和本地更换；两端值不一致会导致同步或群卡密登记失败。不要更换会话密钥；SMTP 授权码使用该密钥加密，若确实更换需要在后台重新填写 SMTP 授权码。

# Route namespaces

- Administrator sign-in: `JOKER_WEB_ADMIN_PATH/login`; administrator home and settings use
  `JOKER_WEB_ADMIN_PATH/...`（默认 `/admin`）。访问旧 `/admin` 会跳转到自定义路径。
- Customer sign-in: `/user/login`; registration and customer settings use `/user/...`.
- `/login`, `/register`, `/forgot-password`, `/dashboard`, and `/groups/...` remain compatibility routes. Successful sign-in always redirects by the account role.
- In remote mode, `User`, `LoginAttempt`, `AuditLog`, verification codes, and group access records are stored in the configured Linux MySQL database. Passwords are stored only as hashes and the session cookie contains only the user id.

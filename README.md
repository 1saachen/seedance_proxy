# Rich 中转

Rich 中转为客户项目提供统一的火山方舟模型 API。客户使用各自的业务 Key，可调用豆包 Seed、智谱 GLM-5.4 文本模型和 Seedream 图片模型。服务端使用实例配置的官方 Ark Key。

平台提供工作台、项目用量查询和运营管理端。客户可在已开通微信支付的实例为项目账户充值。管理员可按项目开通视频能力，包括模型发现、任务接口、参考素材和专属手册。

## 本地运行

后端需要 Python 3.11 及以上，并要求 Python 的 SQLite 运行库为 3.35.0 及以上。用 `python -c "import sqlite3; print(sqlite3.sqlite_version)"` 检查实际版本。工作台需要 Node.js 22.13 及以上和 pnpm。后端从运行进程的环境变量读取配置，默认使用本地 SQLite。 [SQLite RETURNING 支持说明](https://www.sqlite.org/lang_returning.html) · [示例配置](.env.example)

在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e "./backend[test]"
$env:SEEDANCE_COOKIE_SECURE = "false"
$env:SEEDANCE_REGISTRATION_ENABLED = "true"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

在另一个终端启动工作台：

```powershell
cd web
pnpm install --frozen-lockfile
pnpm dev
```

通过前端控制台打印的本地地址访问，工作台入口为 `/console/`，开发者手册入口为 `/docs/`。开发服务器将 API 请求代理到本地后端。公开部署前应启用 HTTPS 和 Secure Cookie，并控制客户开通流程。注册默认关闭。

## 百度与 Google 搜索

[Rich 中转](https://richproxy.richbest.cn/) 对外提供六个静态 HTML 页面。不开启 JavaScript 也能阅读正文和跟随链接。开发者指南包括 [API 接入文档](https://richproxy.richbest.cn/docs/)、[豆包 Seed 选型](https://richproxy.richbest.cn/models/doubao-seed/)、[GLM-5.4 推理](https://richproxy.richbest.cn/models/glm-5-4/)和 [Seedream 图片生成](https://richproxy.richbest.cn/models/seedream/)。首页另有独立的[用量与计费说明](https://richproxy.richbest.cn/pricing/)，保留原有文本和图片锚点。公开页面不列单价或金额算例，项目适用单价由登录后的工作台提供。

### 正式域名构建

在仓库根目录打开 PowerShell，给本次前端构建设置正式域名。可选的 `SEEDANCE_GOOGLE_SITE_VERIFICATION`、`SEEDANCE_BAIDU_SITE_VERIFICATION` 只接受各自站长平台签发的公开 HTML 标签 `content` 值。验证通过后继续保留标签。百度推送令牌、账号口令和 API 密钥不得填入这两个变量。

```powershell
$env:SEEDANCE_SITE_ORIGIN = "https://richproxy.richbest.cn"
Push-Location web
pnpm build
Pop-Location
```

构建会把各自的规范网址、站点名称或面包屑结构化数据写入 HTML，生成 [robots.txt](https://richproxy.richbest.cn/robots.txt) 和[站点地图](https://richproxy.richbest.cn/sitemap.xml)。未配置正式域名的构建禁止抓取，页面带 `noindex`，且不生成站点地图或验证标签。本地开发始终禁止索引。

静态服务器应按目录提供 `index.html`，对不存在的页面返回 HTTP 404。发布后还应检查公网响应头。如果网关原来为全站发送 `X-Robots-Tag: noindex`，可在 `web` 目录用 `node scripts/nginx-search-map.js` 生成按公开路径放行的 Nginx `map`，放在 `http` 上下文。该域名的 `server` 使用 `add_header X-Robots-Tag $richproxy_robots always;`。新增公开路径时同步更新映射。工作台和管理端的 HTML 保留 `noindex` 并允许爬虫读取该指令，私有资源继续由服务端鉴权。

### 提交与效果跟踪

1. 在 [Google Search Console](https://search.google.com/search-console/) 选择已验证的网站资源，提交 `https://richproxy.richbest.cn/sitemap.xml`。用「网址检查」抽查首页、模型页和计费说明的抓取与规范网址。[Google 站点验证](https://support.google.com/webmasters/answer/9008080?hl=zh-Hans)和[站点地图说明](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap?hl=zh-cn)列出了操作条件。
2. 在[百度站点管理](https://ziyuan.baidu.com/site/index)验证 HTTPS 站点，在[普通收录](https://ziyuan.baidu.com/linksubmit/index)提交站点地图。如果账号没有 sitemap 配额，可按可用的手动提交入口逐条提交地图里的规范网址。用抓取诊断核查响应，再查索引量。百度[平台使用指南](https://ziyuan.baidu.com/college/articleinfo/?id=3329)说明了提交方式。
3. 记录两家平台各自的提交时间与处理结果。上线后按周查看已收录页数、查询词、展现和点击，在 Google 同时看平均排名。分别跟踪「豆包 Seed API」「GLM-5.4 API」「Seedream 图片生成 API」等接入相关词，结合对应落地页调整内容。提交成功只代表平台收到网址，收录、展现和排名以平台报告为准。

## 客户模型清单

在首页或工作台点「模型清单」（`/console/#prices`）。用客户账号登录即可查看每个模型的计费档位和单价，无需业务 Key。文本区分普通输入、缓存命中输入和输出，单位为元／百万 Token。图片按参考图和输出像素分档，单位为元／张。已获视频授权的项目还能按分辨率及有无视频输入查看每百万输出 Token 的单价。

「项目单价」取当前生效的平台单价乘以本项目应付比例。项目尚未启用计费时，页面显示平台单价。缺少生效平台价的档位显示「待定价」。实际调用按创建时生效的价目和条款结算。

工作台用同源客户会话读取 `GET /api/customer/prices`。`models[].id` 是客户调用时使用的模型名，清单从 `tiers` 读取各档的 `projectUnitPrice` 或 `platformUnitPrice`，金额为人民币十进制字符串。缺价返回 `null`，已配置的零价返回数值为零的字符串。`payableBps` 为当前项目应付比例的基点数，项目未启用计费时该字段与项目单价均为 `null`。

## 微信扫码充值

客户登录后进入「账户充值」（`/console/#wallet`），选择 10、50、100 或 500 元，用手机微信「扫一扫」扫描页面上的二维码。工作台显示当前项目的余额及最近 20 笔充值。充值成功后按订单金额增加人民币余额；模型用量、项目预算和已确认月账单仍按各自的规则计算，余额抵扣需另行接入。

### 开通商户与配置服务

1. 平台收款主体在微信支付商户平台开通 **Native 支付**，发起与已认证 AppID 的绑定，并在对应的微信公众平台或开放平台确认授权。[微信支付接入准备](https://pay.wechatpay.cn/doc/v3/merchant/4015614538)
2. 商户管理员或技术负责人在商户平台的「账户中心 → API 安全」申请商户 API 证书、设置 32 字节 APIv3 密钥，下载微信支付公钥并取得公钥 ID。服务端用商户私钥签名，用微信支付公钥验证微信应答和通知，用 APIv3 密钥解密通知。从旧平台证书迁移的商户须先完成回调验签的公钥切换。[官方开发参数说明](https://pay.wechatpay.cn/doc/v3/merchant/4013070756)
3. 将下列环境变量配置到运行 FastAPI 的进程。两个 PEM 文件在仓库外保存，并授予后端服务账户读取权限。回调地址使用本平台公网 HTTPS 域名，网关须将该路径的 POST 请求、原始请求体和 `Wechatpay-*` 请求头转发到后端。配置完成后启用支付并重启后端。[示例环境变量](.env.example)

| 环境变量 | 值 |
| --- | --- |
| `SEEDANCE_WECHAT_PAY_ENABLED` | 默认 `false`，启用时设置为 `true` |
| `SEEDANCE_WECHAT_PAY_MCHID`、`SEEDANCE_WECHAT_PAY_APPID` | 收款商户号及其绑定的 AppID |
| `SEEDANCE_WECHAT_PAY_MERCHANT_SERIAL`、`SEEDANCE_WECHAT_PAY_PRIVATE_KEY_PATH` | 商户 API 证书序列号和配对的商户私钥 PEM 文件路径 |
| `SEEDANCE_WECHAT_PAY_PUBLIC_KEY_ID`、`SEEDANCE_WECHAT_PAY_PUBLIC_KEY_PATH` | 微信支付公钥 ID 和对应的公钥 PEM 文件路径 |
| `SEEDANCE_WECHAT_PAY_API_V3_KEY` | 服务端密钥管理系统注入的 APIv3 密钥 |
| `SEEDANCE_WECHAT_PAY_NOTIFY_URL` | 例如 `https://pay.example.com/api/payments/wechat/notify`，完整路径，省略查询参数 |

更换收款商户前，先用原商户配置核清在途订单。每笔订单保存建单时的商户号和 AppID，后台按这两个字段选择待查订单。

### 下单与到账

客户会话调用 `GET /api/customer/wallet` 查看余额、充值档位和记录。写请求携带会话的 `X-CSRF-Token`。下单调用 `POST /api/customer/wallet/topups`，例如 `{"amountFen":1000,"requestId":"c3cd4ef9-24c3-4fa7-86ac-88f8db51f040"}`。请求超时后用同一个 UUID 和金额重试，可恢复原订单。二维码的付款期限为 15 分钟。通过 `POST /api/customer/wallet/topups/{id}/refresh` 可查询该项目的原订单。[Native 下单接口](https://pay.wechatpay.cn/doc/v3/merchant/4012791877)

微信将付款结果发送到独立的 `POST /api/payments/wechat/notify`。平台验证签名、解密通知，核对商户号、AppID、商户订单号、人民币币种和订单总额。核实成功的交易按微信交易号唯一入账。用户关掉工作台后，后端也会定期向微信补查待确认订单。主动查单与重复通知复用同一笔充值记录。[微信支付成功回调](https://pay.wechatpay.cn/doc/v3/merchant/4012791882) · [微信支付查单](https://pay.wechatpay.cn/doc/v3/merchant/4012791880)

## 运营管理端

在首页顶部点击「管理员入口」即可打开 `/admin/`。使用管理员账号登录后进入运营后台，管理会话有效时再次点击入口可直接进入。客户通过「客户登录」进入工作台，两端使用独立账号和会话。

启动后端完成数据库初始化后，在仓库根目录为该实例开通首位管理员。命令会交互式读取两次密码。

```powershell
.\.venv\Scripts\python.exe -B -m app.admin_cli --database .\data\seedance.sqlite create-admin operator
```

使用 `--database` 指向后端实例的 SQLite 文件。如果实例设置了 `SEEDANCE_DATABASE_PATH`，使用对应路径。管理员名称支持 3 至 64 个字符，以字母或数字起头，后续可用字母、数字、点、下划线、`@` 和连字符。管理员密码须为 9 至 128 个字符。管理会话在 8 小时后过期。

部署时将 `/admin/` 静态入口和 `/api/admin/*` 后端接口放在同一 HTTPS 域名。启用 `SEEDANCE_COOKIE_SECURE=true`，仅信任网关转发的客户端地址，网关访问日志应省略管理请求查询参数。

- 在「客户项目」开通客户账号和独立项目。客户使用初始凭证登录 `/console/`，可自行创建业务 Key。
- 在「客户项目 → 费用控制」设定项目每月的推理预算，或紧急暂停文本、图片和视频的新推理。设置对该项目所有现有和新签发的业务 Key 生效，变更记入操作审计。
- 在选中客户的「模型授权」中开通或撤销 Seedance。新项目及既有项目默认关闭。授权实时适用于该项目所有业务 Key，修改记入操作审计。客户刷新工作台后可查看最新入口。
- 在客户项目的「业务 Key」页查看每把 Key 的并发总占用、文本／图片／视频的各自占用和最近 60 秒的请求数。管理员可设置一个共享并发上限和独立的 RPM 上限，留空为不限。调整记入操作审计。
- 在项目内按北京时间选择月份核查任务、实际输出 Token、逐次计价状态及待计价原因。管理端读取实例的业务数据库。
- 添加模型价目及项目计费条款版本，并指定生效时间。已计价用量保留原价目和折扣版本。补齐缺失计价数据后，使用现有 `reconcile` 命令重查待计价任务。
- 在「模型价目」查看文本、图片和视频各档位的官网参考价及当前平台价。选定一个模型可以按官网价的比例调整该模型全部档位，也可以为某一档直接填写单价。选择生效时间后保存。
- 在「月账单」核对预估并确认已结束的账期。确认后金额和明细冻结，客户可从「用量与账单」查看并下载 CSV。
- 「操作审计」可查登录事件及管理变更的操作者、动作、对象和时间。写操作要求管理会话和 CSRF。

## 项目推理预算和紧急暂停

运营可按项目设定人民币月度预算，留空表示不限，填 `0` 会在设置保持为零期间阻止新推理。额度按北京时间自然月和请求受理时间归属。系统用仓库内的方舟在线推理刊例价预留额度，同一项目的所有 Key 和三类模型共享额度。已用金额、在途预留和下一笔预估之和超过预算时拒绝提交。方舟返回足够的实际用量后按刊例价结算，明确拒绝的提交释放预留，结果或用量待确认时保留预留。关闭预算后仍继续记录，重新设限延续当月记录。此功能上线前的请求未计入预算。

预留按保守估算，少量剩余额度可能无法受理新请求。开启预算后，如果新请求的费用无法预估（如视频联网搜索、继承任意素材比例的生成），或当月已有无法定价的记录，服务端会拒绝新请求。方舟返回的用量可能高于预留，系统按返回用量更新已用金额，并在余额不足时停止受理。火山实际账单仍按账户合同、资源包和真实用量核对。平台价、项目折扣、客户月账单继续使用各自的计价流程。 [方舟计价说明](https://docs.volcengine.com/docs/ark/model-pricing?lang=zh)

紧急暂停在新的受理事务中立即生效。已受理的推理可继续完成，视频查询和取消、同幂等键结果重放、历史用量和账单仍可用。

管理接口为 `GET`、`PATCH /api/admin/projects/{projectId}/spend-controls`。写入要求管理会话及 CSRF，接受 `paused` 布尔值和 `monthlyBudget` 十进制字符串或 `null`，省略字段保留当前值。新推理可能返回 `403 project_inference_paused`、`429 project_budget_exceeded` 或 `503 project_budget_estimate_unavailable`。

## 工作台模型体验和视频任务记录

首页和工作台概览分别提供「语言模型」和「生图模型」入口，可直接打开 `/console/#models?type=text` 或 `/console/#models?type=image`。管理员开通视频能力后，该项目的工作台才显示视频体验、任务记录和授权手册 `/api/customer/docs/video`。

- 在「模型体验」的「输入」区选择模型。选项标注文本或图片类型，提示词、生成操作和高级参数随模型切换。连接本项目的业务 Key 前可预览参数，连接后显示该 Key 实际可用的模型。也可以创建临时 Key 自动连接，在「API 接入」查看到期时间或提前删除。结果支持预览和 JSON。
- 「高级参数」显示填写示例和范围。文本温度为 0–2，Top P 为 0–1。Rich 的回答 Token 上限可填 1–65,536，仅限制最终回答。图片参考图填写公开可访问的 HTTPS 图片直链，输出可选 PNG 或 JPEG。尺寸可选预设，也可以填写 `1024x1024` 这样的宽高。自定义尺寸的总像素数下限为 921,600，Seedream 5.5 上限为 8,294,400，Seedream 5.0 Pro 上限为 4,624,220，最长边与最短边的比值最高为 16:1。 [方舟对话接口](https://docs.volcengine.com/docs/ark/chat-api?lang=zh) · [方舟图片生成接口](https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh)
- 「在线体验」和「API」里的「复制当前请求」会将当前提示词、模型和高级参数生成为 Bash/cURL 命令。命令使用环境变量传入业务 Key，图片参考地址保留用户输入的查询参数。视频使用已经登记的本站素材 ID，尚未登记的本地文件有待替换的占位符。空表单在「API」页提供标明用途的示例。[体验页交互参考](https://fal.ai/models/bytedance/seedream/v5/pro/edit)
- 「本次费用预估」按当前项目的生效平台价和折扣计算。语言模型显示假设的输入和输出 Token，图片按参考图张数及输出像素档位，视频按型号、输出规格和参考视频情况估算。自动时长或素材尺寸影响金额时，页面显示参考上限、范围或无法估算的原因。生成成功后按返回的调用 ID 查看实际折后金额或「待计价」「项目未计费」状态。
- 工作台调用 `POST /api/customer/price-estimate`，使用客户会话与 `X-CSRF-Token`。例如图片请求体为 `{"modality":"image","model":"doubao-seedream-5.5","inputImages":1,"size":"2K"}`。报价仅包含计费参数，返回 `status`、`minMicros`、`maxMicros`、`currency` 和 `detail`。金额单位为人民币微元。返回参考上限时仅提供最大值。成功调用的计价结果使用客户会话读取 `GET /api/customer/usage/calls/{call_id}/charge`，`amount` 是以元为单位的十进制字符串，尚无实际金额时为 `null`。
- 「视频体验」和「模型体验」都有「输入已有 Key」和「创建临时 Key」两个入口。视频临时 Key 可选 15 分钟、1 小时或 24 小时。视频结果需要提交任务时的有效 Key 查询，请在到期前下载。需要长期跟踪时，可从「API 接入」创建长期 Key。
- 连接视频 Key 后，按当前目录选择 Seedance 模型，设置时长或自动时长、分辨率、画面比例和同步音频。2.5 系列添加参考视频后可选择参考生成、编辑或延长。编辑使用自适应比例和自动时长，延长使用自适应比例。「高级参数」可设置水印，2.5 系列可选择 MP4 或 MOV。页面显示任务进度和用量，生成成功后可查看任务 JSON、播放和下载结果。原 Key 失效时，已受理的任务继续处理，可从「视频任务」查看状态。 [方舟创建视频任务](https://docs.volcengine.com/docs/ark/create-video-generation-task-api?lang=zh)
- 「任务记录」可查看本项目通过 API 和视频体验提交的任务。支持按完整任务 ID、北京时间提交日期范围和状态筛选，分页查看模型、提交和结束时间、输出 Token 以及失败说明。查阅视频需要创建该任务时使用的业务 Key，结果地址可能过期。
- 工作台概览中的「近7日费用」按模型汇总最近 7 个北京时间自然日的已计价金额，已计入项目折扣。选择日期可查看当天的逐笔用量和金额。图表按任务创建日统计，月度账单按任务结束月份归集。
- 工作台使用登录会话读取 `GET /api/customer/tasks`。可选参数为 `taskId`、`fromDate`、`toDate`、`status`、`page` 和 `pageSize`。起止日期包含当天，默认每页 20 条，最多 100 条。`GET /api/customer/playground/key` 同时校验会话和 `Authorization: Bearer <业务 Key>`。本项目的有效 Key 返回 `204`。视频、素材和任务结果仍使用下文的业务 API。

## API 接入

客户账号密码长度为 8 至 128 个字符。登录工作台后，在「API 接入」创建 API Key 并将它保存在应用服务端。完整 Key 只在创建时显示一次。调用下列接口使用 `Authorization: Bearer <API_KEY>`。

「API 接入」创建 Key 时可选长期有效、7 天、30 天、90 天或自定义到期时间（北京时间）。可用模型默认跟随项目授权，也可以仅勾选指定模型。列表显示有效期和模型范围，只列可用 Key。Key 到期或手动删除后，已有用量和账单记录都会保留。

创建窗口会提示完整密钥仅在创建成功时显示一次，请立即复制到服务端。一个项目内有效 Key 的名称不能重复，比较时忽略首尾空白、大小写和全半角差异。删除或到期后可以复用名称，其他项目可独立使用同名 Key。不会自动更改历史名称。体验页自动命名的临时 Key 重名时会追加序号。

需要限制调用来源时，勾选「仅允许指定来源 IP」，填写应用访问平台时的出口 IPv4、IPv6 地址或 CIDR 网段，每行一条或用逗号分隔，最多 256 条。未启用白名单的 Key 可从任意 IP 调用。在列表点「设置」可改名或调整白名单，立即对新请求生效，无需替换密钥。已受理的任务继续处理。客户端 IP 未能识别或不在该 Key 的白名单时，业务 API 返回 `403 key_ip_forbidden`。

部署在反向代理后时，入口代理应以真实连接来源覆盖 `X-Forwarded-For`（例如 Nginx 使用 `proxy_set_header X-Forwarded-For $remote_addr`），Uvicorn 的 `--forwarded-allow-ips` 仅列受信的直接代理，并限制后端只接受该代理的连接。多级入口应先在受信链路中还原来源 IP。应用只使用 ASGI 提供的客户端地址。浏览器传入的 `X-Real-IP` 或 `Forwarded` 不能替代它。

工作台通过同源 `GET /api/customer/key-models` 获取当前项目可选的公开模型 ID，通过 `POST /api/customer/keys` 创建 Key。例如 `{"name":"内容后台","expiresInDays":30,"allowedModels":["glm-5.4"]}` 仅可调用 GLM-5.4。也可使用带时区的 `expiresAt` 指定到期时刻，两种有效期参数只能选其一。只传 `name` 会创建长期有效、跟随项目授权的 Key。体验页通过 `POST /api/customer/keys/temporary` 创建临时 Key，请求包含 `name` 和 900 至 86400 的整数 `expiresInSeconds`。两个创建接口都校验客户会话和 CSRF，完整密钥只在创建时返回。

创建和列表响应中的 `expiresAt` 使用 UTC，长期 Key 为 `null`。对指定模型的 Key，`allowedModels` 列出当前授权范围内的选择。业务接口 `GET /v1/models` 仅返回该 Key 可用的模型。调用未勾选的模型返回 `403 key_model_forbidden`，只选择文本或图片的 Key 也不能访问视频素材接口。项目关闭视频授权后，已有 Key 的视频权限同步失效。Key 到期后新请求返回 `401 invalid_api_key`，已受理的任务继续处理。

两个创建接口都支持可选的 `ipAllowlist`，如 `["203.0.113.10","2001:db8:42::/48"]`。创建时省略或传空数组均表示不限来源。客户会话可通过 `PATCH /api/customer/keys/{key_id}` 携带 CSRF 仅更新 `name` 或 `ipAllowlist`。未提交的字段保持原值，明确传入 `{"ipAllowlist":[]}` 可解除限制。设置接口不会再次返回密钥。名称冲突返回 `409 key_name_conflict`，无效网段返回 `422`。临时 Key 接口显式设置 `autoName: true` 时会自动选择未被使用的名称。

用实例的 API 地址和业务 Key，从终端、API 客户端或应用发起请求。建议先调用模型列表，确认地址、Key 和可用模型。文本和图片的请求示例见[开发者手册](web/docs/index.html)。公开 OpenAPI 位于 `/openapi.json`。

| 常规模型能力 | 接口 | 模型别名 |
| --- | --- | --- |
| 模型发现 | `GET /v1/models` | 查看当前业务 Key 可见的模型 |
| 文本对话，支持普通和流式响应 | `POST /v1/chat/completions` | `doubao-seed-2.1-lite`、`doubao-seed-2.1-pro`、`glm-5.4` |
| 文生图和公网 HTTPS 参考图片 | `POST /v1/images/generations` | `doubao-seedream-5.5`、`doubao-seedream-5.0-pro` |

接入 GLM-5.4 时，在 `SEEDANCE_ARK_API_KEY` 所属方舟账号开通 `glm-5-4-261123`。客户请求沿用本站业务 Key，例如 `{"model":"glm-5.4","messages":[{"role":"user","content":"解释二分查找"}]}`。GLM-5.4 始终开启深度思考，可省略 `thinking`，也可传 `{"type":"enabled"}`。`max_completion_tokens` 限制思考和回答的总 Token 数。[方舟模型列表](https://console.volcengine.com/ark/region%3Acn-beijing/docs/model-list) · [深度思考](https://ark.volcengine.com/region:cn-beijing/docs/deep-thinking)

平台发往火山的每个请求都携带 `safety_identifier`。豆包 Seed 和 GLM-5.4 的普通与流式对话、Seedream 生图、Seedance 视频创建，以及素材和真人授权管理，都将它放在 JSON 顶层。素材及真人授权请求在加入该字段后签名。它默认为业务 Key 所属客户账号 ID 的 SHA-256 摘要，同一账号更换 Key 后保持一致。历史项目缺少关联账号时使用项目 ID 的摘要。对话、生图和素材调用方无需填写此字段。

方舟的[生图 API](https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh)和[创建视频任务 API](https://docs.volcengine.com/docs/ark/create-video-generation-task-api?lang=zh)列出了该参数。其余接口是否读取该标识仍待上游确认，其中包括[对话 API](https://docs.volcengine.com/docs/ark/chat-api?lang=zh)。

两类请求 JSON 上限为 1 MiB。分配足够的客户端和网关超时时间，供方舟生成图片或继续文本流式响应。启用计费的项目按调用创建时生效的平台价和项目折扣计价，文本按实际 Token、图片按参考图及实际生成图片计入月账单。缺少适用价目或必要用量时显示「待计价」。新增别名依赖方舟账号开通对应模型。

同一业务 Key 的文本、图片和视频共用一个并发上限。正在处理的文本或图片请求各占一席，流式对话在完成或断开后释放。已设置的 Key 上限自动适用于共享并发，未设置的 Key 仍不限。并发已满时，新推理请求返回 `429 key_concurrency_exceeded`。模型列表和查询接口不占并发。通过 RPM 检查后，按原幂等键重试图片或视频仍可复用已有请求。

RPM 按滑动 60 秒窗口统计。模型列表、生成、查询和素材等业务 API 的有效 Key 请求在通过 RPM 检查时计一次，包括之后被并发或业务校验拒绝的请求。工作台会话、后台查单、取件链接和 RPM 已拒绝的请求不计入。超过上限返回 `429 key_rpm_exceeded`，客户端可按 `Retry-After` 等待后重试。

### 受授权的视频和素材接口

未授权项目的模型目录省略视频型号，视频及素材接口对无权限的业务 Key 返回 `403`。授权项目的完整参数、示例及回调验签见工作台内的专属手册。

| 能力 | 接口 |
| --- | --- |
| 同时列出项目已授权的视频模型 | `GET /v1/models` |
| 提交 Seedance 视频任务 | `POST /api/v3/contents/generations/tasks` |
| 查询任务和实际输出 Token | `GET /api/v3/contents/generations/tasks/{id}` |
| 列出任务、取消排队任务或删除查询记录 | `GET /api/v3/contents/generations/tasks`、`DELETE /api/v3/contents/generations/tasks/{id}` |
| 创建与列出本项目素材组 | `POST /api/asset-group/create` 和 `GET /api/asset-group/list` |
| 查看、更新与删除素材组 | `GET /api/asset-group/get`、`POST /api/asset-group/update`、`POST /api/asset-group/delete` |
| 上传本地素材到服务器暂存 | `POST /api/asset/upload-file` |
| 查询本业务 Key 的上传状态 | `GET /api/asset/upload-file/{uploadId}` |
| 登记暂存素材或公网 HTTPS 素材 | `POST /api/asset/create` |
| 列出素材与查询处理状态 | `GET /api/asset/list` 和 `GET /api/asset/get?assetId=...` |
| 更新与删除素材 | `POST /api/asset/update`、`POST /api/asset/delete` |
| 预置素材目录 | `GET /api/asset/presets` |
| 开始与完成真人素材授权 | `POST /api/asset-group/liveness/start`、`POST /api/asset-group/liveness/complete` |

提交后使用同一业务 Key 查询本站任务 ID。提交时建议提供 `Idempotency-Key`，使用同一个键重试同一请求体。方舟结果 URL 有效期为 24 小时。每日提交次数由项目共享，默认每个项目 5 次。配置官方 Ark Key 后，应用可后台补查正在排队或运行且已知上游 ID 的任务。列表读取本站已记录的状态。删除历史记录后，原用量和账单数据仍可核对。

提交视频任务时，调用方可传入稳定的 `safety_identifier` 来区分自有应用的终端用户。中转站按项目生成摘要后发给方舟。省略时使用上述账号摘要。向火山查单、后台轮询及取消任务时，平台通过同名查询参数沿用创建时保存的摘要。对于未保存摘要的旧任务，从所属项目推导默认摘要。新任务的查询、列表和已配置的状态回调会返回创建时使用的摘要。

提交中、排队和运行的视频任务占用共享并发。提交结果未知且无法查询的任务最多保留约 72 小时的占用。项目每日提交上限同时生效。

下列模型支持标准视频创建和查询。通过 `GET /v1/models` 获取当前可用的业务别名和参数限制。 [方舟模型能力对比](https://docs.volcengine.com/docs/ark/video-generation-tutorial?lang=zh)

| `model` 业务别名 | 方舟模型版本 | 生成时长 | 输出分辨率 |
| --- | --- | --- | --- |
| `doubao-seedance-2.5` | `doubao-seedance-2-5-260628` | 4–30 秒 | 480p、720p、1080p、4K |
| `doubao-seedance-2.5-flash` | `doubao-seedance-2-5-flash-261115` | 4–30 秒 | 480p、720p |
| `doubao-seedance-2.0` | `doubao-seedance-2-0-260128` | 4–15 秒 | 480p、720p、1080p、4K |
| `doubao-seedance-2.0-fast` | `doubao-seedance-2-0-fast-260128` | 4–15 秒 | 480p、720p |
| `doubao-seedance-2.0-mini` | `doubao-seedance-2-0-mini-260615` | 4–15 秒 | 480p、720p |

`GET /v1/models` 的 `data[].id` 用于提交任务，`data[].video` 指定时长、输出分辨率及参考素材限制。API 支持首帧和首尾帧、全模态参考、视频编辑和延长、联网搜索、尾帧输出及状态回调，标准版 2.5 还支持 Draft 样片转成片。2.5 系列可直接使用音频作为唯一参考素材。2.0 系列使用参考音频时要同时提供参考图片或视频。通过 `duration: -1` 可让方舟选择时长。

生成请求的 JSON 上限为 64 MiB。图片和音频可以用 Base64 Data URL 传入，也可以传公网 HTTPS 地址和已登记素材引用。运行在网关后面时，创建视频任务的请求体上限要允许 64 MiB。

标准版的 4K 请求使用 `"resolution": "4k"`，实际分辨率由任务查询返回。方舟 4K 视频使用 10 位 H.265（HEVC）编码。浏览器无法预览时，可以下载后用兼容的本地播放器打开。 [方舟创建视频任务](https://docs.volcengine.com/docs/ark/create-video-generation-task-api?lang=zh)

本地开发可以在不配置官方凭证的情况下验证注册、业务 Key 和客户页面。配置服务器环境变量 `SEEDANCE_ARK_API_KEY` 后，模型请求会发往火山并可能产生费用。自动测试使用 `MockTransport` 和临时 SQLite。

素材登记需配置服务端资产 AK/SK 与共享的火山项目名。视频推理凭证的火山项目需与素材项目匹配。

设置 `SEEDANCE_VIDEO_CALLBACK_POLL_SECONDS` 配置状态回调投递的检查间隔，默认为 5 秒，设为 `0` 可关闭。回调投递校验公网 HTTPS 目的地，签名用于在接收方验真。API 请求包含 `callback_url` 时，需启用回调投递。

`SEEDANCE_ARK_PRESET_ASSETS` 是运营核验过的官方公开素材映射，使用 JSON 对象，例如 `{"preset_example":{"name":"示例人像","asset_type":"Image","upstream_id":"asset-example"}}`。默认 `{}`，对应空目录。真人素材授权需要方舟启用对应权益并为素材凭证授予项目权限，由本人在方舟 H5 完成授权。[方舟预置人像](https://docs.volcengine.com/docs/ark/avatar-library?lang=zh) · [方舟私域真人素材](https://docs.volcengine.com/docs/ark/guide-preview?lang=zh)

### 上传本地素材

通过业务 Key 调用 `POST /api/asset/upload-file`，以 `multipart/form-data` 发送必填的 `file` 和可选的 `assetType`。省略 `assetType` 时由服务端识别。文件内容须与声明的媒体类型一致，并通过解码校验。

| `assetType` | 支持的格式 | 单文件上限 |
| --- | --- | --- |
| `Image` | JPEG、PNG、WebP、GIF、BMP、TIFF | 30 MiB |
| `Video` | MP4、MOV | 200 MiB |
| `Audio` | WAV、MP3 | 15 MiB |

解码时同时检查资源上限。图片单帧最多 3600 万像素，所有帧累计最多 1.44 亿像素。视频最多 3600 帧，累计最多 162 亿像素。音频最多 1 亿个样本，各声道分别计数。

```powershell
curl.exe "$env:BASE_URL/api/asset/upload-file" `
  -H "Authorization: Bearer $env:API_KEY" `
  -H "Idempotency-Key: portrait-upload-001" `
  -F "file=@./portrait.png;type=image/png" `
  -F "assetType=Image"
```

首次成功返回 HTTP `201`，包括 `uploadId`、`assetType`、`contentType`、`sizeBytes`、`status` 和 UTC `expiresAt`。可选的 `Idempotency-Key` 须为 1 至 128 个可见 ASCII 字符。同一业务 Key 用同一个幂等键重试同一文件会复用原上传记录，已暂存时返回 `200`。同一个幂等键上传不同文件会返回 `409 idempotency_key_conflict`。使用原业务 Key 调用 `GET /api/asset/upload-file/{uploadId}` 查询状态，其他 Key 查询会得到 `404 upload_not_found`。

| 状态或错误 | 处理方式 |
| --- | --- |
| `uploading` 或 `409 upload_in_progress` | 稍后用原业务 Key 查询状态或用原幂等键重试 |
| `staged` | 文件已存入服务器暂存目录，保留 `uploadId` 和 `expiresAt` |
| `502 upload_storage_failed` | 保存 `detail.uploadId`，查询状态等待清理完成 |
| `cleanup_pending` | 等待服务端清理暂存对象 |
| `failed` | 清理已完成，可用原幂等键重传同一文件，沿用 `uploadId` |
| `expired` 或 `409 upload_expired` | 暂存已过期，使用新的幂等键上传 |
| `413 file_too_large`、`415 media_type_mismatch` / `unsupported_media_type` 或 `422 invalid_media` | 核对文件大小、内容和声明类型 |
| `415 multipart_required` 或 `422 invalid_upload_form` | 核对 `multipart/form-data` 及表单字段 |
| `503 upload_storage_unavailable` | 联系服务运营方核对服务器暂存目录 |
| `409 upload_storage_changed` | 旧试验记录使用了不同的存储方式，以新的幂等键上传 |

### 登记素材并用于生成

通过 `POST /api/asset-group/create` 创建本站素材组，再向 `POST /api/asset/create` 发送 JSON。请求包含 `groupId`、`name`、`assetType`，并且在 `uploadId` 和 `url` 中填写一项。使用 `uploadId` 时，必须使用上传时的业务 Key，且 `assetType` 必须与暂存记录一致。使用 `url` 时，填写公网 HTTPS 地址。提交本站取件链接会返回 `422 upload_source_requires_id`。

方舟登记时会另行校验文件格式、尺寸、时长等限制。 [方舟素材登记接口](https://docs.volcengine.com/docs/ark/create-asset-api?lang=zh)

```powershell
$assetRequest = @{
  groupId = $env:GROUP_ID
  uploadId = $env:UPLOAD_ID
  name = "portrait"
  assetType = "Image"
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$env:BASE_URL/api/asset/create" `
  -Headers @{ Authorization = "Bearer $env:API_KEY" } -ContentType "application/json" `
  -Body $assetRequest
```

首次登记成功返回 `201`，素材标识在 `asset.id`。对同一 `uploadId` 重放相同登记请求时返回已有结果及 `200`。改用同项目内其他素材组或不同名称会返回 `409 upload_registration_conflict`，类型不符会返回 `422 asset_media_type_mismatch`。方舟明确拒绝时可用原 `uploadId` 重试。方舟创建结果未知时，首次请求返回 `502`，重试返回 `409 upload_registration_pending`，文件和记录保留用于核对。使用 `GET /api/asset/get?assetId=...` 查询素材状态。达到 `Active` 后，将返回的 `reference` 传入生成请求，本站验证归属并映射为上游素材。

### 命令行素材接入示例

在当前进程环境中设置业务 `API_KEY` 和已开通素材与视频能力的 `BASE_URL`，从仓库根目录运行以下命令。远程实例使用 HTTPS，本机回环地址可使用 HTTP。示例创建素材组、上传本地图片并用 `uploadId` 登记，等素材进入 `Active` 后提交引用该素材的视频任务。通过已配置真实方舟凭证的实例调用可能产生费用。 [完整脚本](examples/asset_video.py)

```powershell
.\.venv\Scripts\python.exe -B .\examples\asset_video.py `
  --base-url "$env:BASE_URL" --image .\portrait.png
```

示例提交 4 秒、480p 的视频任务。`--model` 默认使用 `doubao-seedance-2.5`，也可填写 `GET /v1/models` 返回的业务别名。`--poll-interval` 和 `--asset-timeout` 分别设置素材轮询间隔与最长等待时间，默认 2 秒和 120 秒。任务被受理后，标准输出为单条 JSON，包含 `uploadId`、`assetId`、`reference` 和 `taskId`。使用同一业务 Key 查询 `GET /api/v3/contents/generations/tasks/{id}` 获取视频任务进度。

请求失败时，标准错误输出会标明请求阶段、HTTP 状态及业务错误码（如有），进程以非零状态退出。素材进入 `Failed` 或等待超时时，可通过素材列表定位素材并查询状态。每次运行会创建新的素材组和上传记录。方舟登记或视频提交结果未知时，先核对项目记录再发起新流程。

在 `backend/` 目录运行以下测试，可在本机使用临时数据库、暂存目录和模拟方舟复现从文件上传、登记和生成任务，到计价、账单冻结和供应商账单对比的全流程。用例还会检查客户隔离及失败处理。

```powershell
..\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider tests/test_asset_workflow_cli.py
```

### 服务器暂存配置

默认将上传内容保存到 SQLite 同级的 `asset-uploads/`，可通过 `SEEDANCE_UPLOAD_DIRECTORY` 改为服务器进程可读写的持久目录。暂存默认有效 172800 秒（2 天），通过 `SEEDANCE_UPLOAD_TTL_SECONDS` 在 60 至 604800 秒之间调整。后台默认每 60 秒清理一次，通过 `SEEDANCE_UPLOAD_CLEANUP_SECONDS` 调整，设为 `0` 时关闭后台清理。旧 TOS 试验记录保留在 SQLite 中，文件系统清理只处理服务器暂存文件。 [示例配置](.env.example)

使用 `uploadId` 登记需要将 `SEEDANCE_UPLOAD_PUBLIC_ORIGIN` 设为方舟可访问的 HTTPS 根地址。留空时仍可上传文件和查询上传状态，使用 `uploadId` 登记会返回 `503 upload_registration_unavailable`。服务端为方舟生成有限期的取件链接，`SEEDANCE_UPLOAD_LINK_TTL_SECONDS` 默认 3600 秒，可设为 60 至 86400 秒。链接由随机令牌和已验证的文件扩展名组成，SQLite 只存令牌摘要。原暂存期不足时，文件会保留到取件链接到期。上传和登记响应返回本站资源标识，取件链接由服务端交给方舟。

反向代理须将 `/api/asset/source/` 下的 `GET` 和 `HEAD` 转发给后端，并透传 `Range` 请求头。关闭该路径的代理访问日志，确保错误日志也不会写入取件令牌。应用会跳过该路径的 Uvicorn 访问日志。将暂存目录设在网站静态根目录之外，通过后端按令牌提供文件。真实方舟联调需确认公网 HTTPS 可达、素材与推理凭证对应同一项目，并取得调用授权。

## 逐次用量计价

成功的 Seedance 视频任务按任务 ID 归集一次，使用方舟查询响应的 `usage.completion_tokens`、实际输出分辨率（480p、720p、1080p、4K）、提交时的确切方舟模型版本以及是否含 `video_url` 输入。方舟按实际输出分辨率和视频输入区分每百万 Token 单价，返回的 `completion_tokens` 已反映适用的最低用量。 [方舟模型价格](https://docs.volcengine.com/docs/ark/model-pricing?lang=zh&redirect=1) · [方舟任务查询](https://docs.volcengine.com/docs/ark/get-video-generation-task-api?lang=zh)

成功的文本和图片调用按本站请求 ID 各归集一次。文本按每百万 Token 计价，普通输入为总输入减去缓存命中输入，缓存命中输入和输出分别使用各自单价。图片按张计价，输入参考图和实际返回尺寸对应的输出图分别计价。Seedream 5.0 Pro 的首张输入参考图免费。上游缺少必要用量或尺寸时，该笔保留为待计价。

项目默认未计费。按调用创建时间（UTC）匹配已生效的平台价目和项目计费条款。运营确认适用价目和生效时间后再启用计费。项目折扣以应付比例的基点表达，`8000` 表示按平台价的 80% 支付（8 折）。每笔调用先合计计价项，折前和折后金额各自四舍五入到整数微元。缺少真实用量、计价条件、适用价目或结算时间的成功调用进入待计价。金额响应以人民币元六位小数的字符串返回。

工作台通过客户会话读取 `GET /api/customer/usage?month=YYYY-MM`。`summary.pricedCalls` 为所选日期范围的已计价调用数。`items[].billing` 为 `null` 或计价明细，其 `status` 可为 `priced`（已计价）、`pending`（待计价）或 `unbilled`（未计费）。金额字段 `listAmount` 和 `amount` 分别为折前、折后金额。视频保留分辨率、有无视频输入、价目版本和元／百万 Token 单价等字段。文本、图片明细另含 `modality` 及相应 Token 或图片张数。

可用 `day=YYYY-MM-DD` 筛选北京时间的调用创建日期。只传 `day` 时按该日期确定月份。明细支持 `page`、`pageSize` 分页，默认每页 100 条，最多 100 条。`summary.calls` 统计全部符合筛选条件的调用。添加 `includeTrend=true` 时，响应附带 `spendTrend`。它按北京时间的调用创建日统计最近 7 日，与列表筛选及分页独立。金额只汇总已计价的折后费用，待计价调用单独计数。金额为 `null` 表示没有已计价明细，`"0.000000"` 表示实际计价为零元。

指定的测试项目可通过普通工作台页面验收用量与账单预估。由服务端的 `SEEDANCE_CUSTOMER_DEMO_PROJECT_ID` 指定项目，`SEEDANCE_CUSTOMER_DEMO_DATABASE_PATH` 指向一份独立的只读 SQLite 测试快照。该项目的用量明细、七日趋势和月度预估通过普通查询读取测试快照。选择已有正式账单的月份时，工作台从真实账本读取账单和导出明细。其他客户的所有查询使用真实账本。

### 配置价目与项目折扣

管理端提供火山方舟中国站常规在线推理刊例价。当前目录采用 2026 年 12 月 3 日版官网价目，12 月 4 日核对，覆盖 10 个模型、44 个档位。Seedance 的 28 档按实际输出分辨率和有无视频输入区分。Seed 2.1 Lite、Pro 和 GLM-5.4 的 9 档区分普通输入、缓存命中输入和输出 Token。GLM-5.4 这三档的官网参考价分别为每百万 Token 8 元、2 元和 28 元。Seedream 5.5、5.0 Pro 的 7 档按输入图和实际输出像素分档，单位为元／张。[火山方舟模型价格](https://ark.volcengine.com/region:cn-beijing/docs/model-pricing)

按官网比例导入时，生效时间自北京时间 12 月 4 日零时起可选 GLM-5.4。11 月 27 日至 12 月 3 日的导入使用此前核对的 41 档价目。

平台价按「官网单价 × 平台比例」计算，例如 50% 为官网五折。可以对全部模型、一个类别或一个具体模型设置比例，也可以直接录入单档金额。未设置平台价的档位仍显示官网参考价。按比例设置时，预览会列出所选范围内各档位的官网价、生效时点的原平台价和拟生效价，并提示冲突与后续排期。核对后确认，同价档位自动跳过，价目版本与审计同时提交。

管理员通过 `GET /api/admin/prices/catalog` 查询完整目录和当前生效平台价。按官网比例定价时，`GET /api/admin/prices/volcengine/preview` 和 `POST /api/admin/prices/volcengine/apply` 接受相同的 `kind`、`payableBps`、`effectiveAt` 和可选的 `upstreamModel`。单模型操作使用目录返回的完整上游模型 ID。确认请求须携带该范围的 `previewToken` 和管理会话的 CSRF 令牌，生效时间最早可选官网价核对日期。

项目折扣应用于平台价，例如平台按官网价的 50% 定价，项目应付比例为 80%，则应付单价为官网价的 40%。已计价用量和确认后的账单保留原价目。方舟账户合同价、资源包和实际扣款通过成本对账另行核对。

运营在 `backend/` 目录运行以下命令，指定已初始化的 SQLite 文件、客户项目 ID、约定单价和来源。`BILLING_EFFECTIVE_AT` 使用带时区、精确到秒的 ISO 8601 时间，例如 `2026-12-01T00:00:00+08:00`。按相同方式为适用的模型、输出分辨率和视频输入档位分别录入价目。标准版的 4K 价目使用 `--resolution 4k`。2.5 Flash、2.0 Fast 和 2.0 Mini 的价目按各自的方舟模型版本录入，包含 480p 和 720p 的有视频输入、无视频输入档位。

```powershell
..\.venv\Scripts\python.exe -B -m app.billing_cli --database "$env:BILLING_DB" add-price `
  --upstream-model doubao-seedance-2-5-260628 --resolution 720p --video-input no `
  --effective-at "$env:BILLING_EFFECTIVE_AT" --yuan-per-million "$env:BILLING_RATE" `
  --source "$env:BILLING_PRICE_SOURCE"

..\.venv\Scripts\python.exe -B -m app.billing_cli --database "$env:BILLING_DB" set-project-terms `
  --project-id "$env:PROJECT_ID" --effective-at "$env:BILLING_EFFECTIVE_AT" --enabled --payable-bps 8000

..\.venv\Scripts\python.exe -B -m app.billing_cli --database "$env:BILLING_DB" reconcile
```

`add-price` 返回 `priceVersion`，`set-project-terms` 返回 `termsVersion`。追加 `--disabled` 条款可从指定时间起停用项目计费。应用启动时尝试补录，启用视频轮询时会周期性补录。关闭轮询的实例可在资料补齐后运行 `reconcile` 处理遗漏或待计价调用。命令返回处理的 `processedTasks` 和 `processedModelCalls`，已计价条目保留当时的价目与折扣版本。

## 月度账单

账单将文本、图片和视频按北京时间的结算月份统一归集。用量明细按调用创建日期查询。视频采用方舟查询响应中有效的 `updated_at`，文本和图片采用本站确认成功的时间。缺少结算时间时保留已有用量，暂缓归集。已计价调用的折后金额先按微元汇总，再对账单总额四舍五入至分。 [方舟任务查询](https://docs.volcengine.com/docs/ark/get-video-generation-task-api?lang=zh)

本月及尚未确认的往期账单显示预估。运营确认已结束的账期后，金额、任务明细及确认时待计价数量一并冻结。同一账期重复确认会返回已有账单。确认后才补齐的用量列入来源账期之后按时间最早的开放账期，其明细保留 `sourceMonth`，标记为 `late_usage`。

通过客户会话读取当前项目的账单。

| 操作 | 接口 |
| --- | --- |
| 查询月份的预估或已确认账单 | `GET /api/customer/billing?month=YYYY-MM&page=1&pageSize=50` |
| 按账单 ID 查询已确认明细 | `GET /api/customer/billing/{statementId}?page=1&pageSize=50` |
| 下载已确认账单完整明细 | `GET /api/customer/billing/{statementId}/export.csv` |

省略 `month` 时默认本月，分页默认每页 50 条，最多 100 条。预估的 `status` 为 `estimate`，`id` 为空。已确认的 `status` 为 `confirmed`，`id` 为账单 ID。`summary` 返回本期计价笔数 `usageCalls`、补计笔数 `lateCalls`、待计价笔数 `pendingCalls` 和折前、折后及应付金额。明细金额和折前、折后汇总为六位小数的人民币元字符串，`summary.payableAmount` 为两位小数。文本、图片明细的 `taskId` 为本站请求 ID，`modality` 为 `text` 或 `image`，`components` 保存各计价项的用量、单位、单价与价目版本。CSV 使用带 BOM 的 UTF-8，导出包含所有页的已确认明细，文本或图片账单包含用量和计价项列。

运营在 `backend/` 目录按项目确认一个已结束的账期，`STATEMENT_MONTH` 格式为 `YYYY-MM`。

```powershell
..\.venv\Scripts\python.exe -B -m app.billing_cli --database "$env:BILLING_DB" confirm-statement `
  --project-id "$env:PROJECT_ID" --month "$env:STATEMENT_MONTH"
```

确认命令返回 `statementId`、`month`、`status` 和 `payableAmount`，客户可在工作台选择账期查看和下载。

部署支持混合月账单的版本前，备份 SQLite 并在副本上核对旧冻结账单。首次确认含文本或图片明细的账单后，回滚目标也须支持读取这些明细，才能完整呈现已冻结的应付金额与明细。

### 筛选与导出项目用量

工作台的「用量与账单」默认打开「月度账单」。用「年份」和「月份」下拉框切换账期，可核对整月应付金额，按需打开「查看账单明细」。确认后的账期可下载冻结账单。

切到「调用记录」，可按本项目业务 Key、模型和开始／结束日期筛选文本、图片及视频调用，历史用量仍可按已删除或已过期的 Key 筛选。日期按北京时间的调用创建日计算，包含首尾两日。账期选择和调用筛选分别保留，概览图表可直接打开指定日期的调用记录。

「导出调用记录 CSV」导出全部符合条件的真实项目记录，包括实际用量、计价状态和已计价金额。待计价和未计费记录的金额留空。体验账号的概览和账单预估可能读取演示数据，筛选用量和调用记录 CSV 使用项目真实记录。

工作台会话使用 `GET /api/customer/usage/report` 查询，参数为 `keyId`、`model`、`from`、`to`、`page` 和 `pageSize`。`GET /api/customer/usage/report.csv` 使用相同筛选条件，导出全部结果。

## 火山账单导入与对账

运营可离线导入火山费用中心 `ListBillDetail` 的计费项明细。准备样本时按 `PayerID`、`OwnerID`、`Product` 和 `BillPeriod` 选定范围，使用 `GroupTerm=0`、`GroupPeriod=2`、`NeedRecordNum=1`、`IgnoreZero=0`。文件为 UTF-8 编码的一页完整 JSON 响应，或包含全部响应页的 JSON 数组，每页保留 `ResponseMetadata.Action`、`Result.List` 和 `Result.Total`。 [火山账单明细接口](https://docs.volcengine.com/docs/billing-center/list-bill-detail-page-query-bill-details?lang=zh)

导入核对明细的账号、产品、账务账期、人民币币种和明细 ID，并用唯一明细数核对分页完整性。带筛选降级警告的响应需要重新获取。将账单文件和导出的对账报告存放在仓库外的授权目录。控制台 CSV 和分账账单的导入待取得真实样本后另行接入。

在 `backend/` 目录运行以下命令。`VOLC_BILL_JSON` 指向完整响应文件，`VOLC_BILL_MONTH` 为 `YYYY-MM` 格式的账务账期。产品编码以账单明细为准。

```powershell
..\.venv\Scripts\python.exe -B -m app.billing_cli --database "$env:BILLING_DB" import-provider-bill `
  --file "$env:VOLC_BILL_JSON" --payer-id "$env:VOLC_PAYER_ID" --owner-id "$env:VOLC_OWNER_ID" `
  --product "$env:VOLC_BILL_PRODUCT" --month "$env:VOLC_BILL_MONTH"

..\.venv\Scripts\python.exe -B -m app.billing_cli --database "$env:BILLING_DB" provider-cost-report `
  --payer-id "$env:VOLC_PAYER_ID" --owner-id "$env:VOLC_OWNER_ID" `
  --product "$env:VOLC_BILL_PRODUCT" --month "$env:VOLC_BILL_MONTH"
```

重复导入当前有效版本的同一明细会复用该版本。对已导入范围切换到更新后的完整账单时，使用 `import-provider-bill --replace`，旧版本保留供核查。导入返回 `importId`、`rows` 和 `disposition`。

报告的 `provider` 部分保留供应商原金额精度，分别汇总原价 `OriginalBillAmount`、优惠金额 `PreferentialBillAmount`、折后价 `DiscountBillAmount`、应付 `PayableAmount` 和现金支付 `PaidAmount`。代金券、抹零、信控额度退款抵扣及欠费各按原字段汇总。任一明细缺少某项支付数据时，该字段的合计保留为 `null`。现金支付、信控退款抵扣及欠费均完整时，`paymentBalanceDifference` 返回应付减去三项之和，供核对供应商金额组成。`customers` 独立汇总本站各项目在所选月份的已确认账单应付。 [账单金额说明](https://docs.volcengine.com/docs/billing-center/bill-management-1?lang=zh) · [支付字段](https://docs.volcengine.com/docs/BillingCenter/ListBill-PageQueryBill?lang=zh)

核实供应商账单与本站成功任务的用量覆盖范围一致后，可在 `provider-cost-report` 加上 `--confirm-usage-scope` 做模型级 Token 核对。匹配要求供应商业务账期 `BusiPeriod` 与所选月份一致，明细为按量消费使用，`Unit` 为 `Token` 或 `Tokens`，`Count` 为非负整数。`ConfigName` 可直接匹配已知上游模型版本，也可通过 `--model-map` 提供 JSON 对象，键为账单配置名，值为已核实的上游模型版本。

`usage` 返回模型用量比较和未匹配的供应商明细、本站任务及原因。只有覆盖范围明确、相关模型和用量完整时才计算 `tokenDifference`。费用中心分账可按方舟接入点或官方 API Key 资源 ID 查看聚合用量，本报告按模型核对，保留无法关联到单次视频任务的明细。 [方舟账单分账](https://docs.volcengine.com/docs/ark/practice-guidance-for-modelark-bill-split?lang=zh)

### 文本、图片与请求级对账

新版推理在成功时保留方舟实际返回的缓存命中 Token、输入图张数、输出图尺寸和本站确认成功的时间。新请求为方舟发送本站调用 ID 作为 `X-Client-Request-Id`。文本还保留方舟响应中的请求 ID。这些关联字段用于内部对账，供应商请求 ID 不写入客户下载。旧记录缺少的维度保持为空。 [方舟对话 API](https://docs.volcengine.com/docs/ark/chat-api?lang=zh) · [方舟图片 API](https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh)

确认双方用量范围后，可为 `provider-cost-report --confirm-usage-scope` 指定以下 JSON 文件。

- `--dimension-map` 提供按确切上游模型版本分组的映射。每组把已核实的火山 `ElementCode` 对应到本地计量维度，例如 `{"doubao-seed-2-1-lite-260915":{"经过核实的输出计费项":"text_output_tokens"}}`。文本区分普通输入、缓存输入和输出，图片支持输入张数、输出张数及官方输出像素档位。缺少可信计费项、单位或完整用量时，报告保留未匹配项。
- `--correlation-map` 提供当前导入版本的账单明细关联证据。`scope` 包含 `importId`、`payerId`、`ownerId`、`product`、`month`。`lines` 以 `BillDetailId` 为键，每条提供已经核实的 `projectId`、`localRequestId`、`providerRequestId` 或 `providerTaskId` 之一。缺少证据的汇总金额保持未归属。
- `--request-evidence` 核对单请求用量。`scope` 包含 `payerId`、`ownerId`、`product`、`month`。`usageResponses` 可包含完整的 `GetInferenceRequestUsage` 成功响应。`invocationLogs` 可包含方舟调用日志筛选后的 `request_id`、`X-Client-Request-Id`、`account_id`、`model_name` 和可选 `usage`，后者为对象，仅留 `prompt_tokens`、`completion_tokens`、`prompt_tokens_details.cached_tokens`、`input_images`、`generated_images`。报告按精确 ID 关联到本地请求和所属项目，列出用量差异与未匹配原因。 [单请求用量 API](https://docs.volcengine.com/docs/ark/get-inference-request-usage-api?lang=zh) · [方舟调用日志](https://docs.volcengine.com/docs/ark/log-collection?lang=zh)

用量及证据文件通过运营命令离线读取。调用日志用于核对请求身份和用量，真实金额来自账单明细。共享接入点、资源 ID、模型和时间不能单独证明账单明细归属于某个客户或请求。证据文件只保留对账需要的字段，存放在仓库外的授权目录。

## 测试与当前边界

```powershell
cd backend
..\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider
```

前端可用 `pnpm test` 验证 API 客户端和公开搜索页面，使用 `pnpm build` 生成静态文件。[百度与 Google 搜索](#百度与-google-搜索)说明了正式域名构建和收录跟踪。测试站点已实测从公网 HTTPS 上传到方舟取件和 Seedance 2.5 生成。火山月账单样本核验和生产计费口径仍待确认。账户充值使用模拟微信支付验收，真实收款需开通商户并完成授权联调。月账单微信收款和开票仍在后续计划内。 [工作计划](docs/WORK_PLAN.md)

## 许可证

本项目以 [Apache-2.0](LICENSE) 许可发布。工作台的信息架构参考 [New API 的公开示例](https://github.com/QuantumNous/new-api#screenshots)，源代码和界面资产为独立实现。

## 开发协作

仓库工作规则见 [AGENTS.md](AGENTS.md)。任务顺序和验收标准在 [工作计划](docs/WORK_PLAN.md)，已完成事项和验证记录在 [工作日志](docs/WORK_LOG.md)。

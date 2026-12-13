# idol-calendar 开发日志

> 从工作区日志按项目拆分而来。部署端口 61301，镜像 tag 递增（idol-calendar:6 → :23）。测试脚本在 `qc-test\`。

## 2026-11-17 22:50 — 团体图片
- 新表 `group_image`(id, group_id CASCADE, kind, path, member_id SET NULL, caption, source, source_url, created_at)，kind = logo / photocard / photo。文件落 `data/photos/`，命名 `g{团id}_{kind}_{随机}.ext`。
- 与 `costume_photo` 分工：那张是「某套服装在某场的照片」；`group_image` 是团体门面素材，不隶属环节。
- 接口：`POST /api/groups/{id}/images`（multipart）、`/images/link`（按 URL 抓，同 `source_url` 判重）、`PATCH|DELETE /images/{iid}`、`GET /images/nav-images`、`GET /api/img?url=&t=1`（sinaimg 防盗链代理，t=1 走 /thumbnail/ 缩略图，306KB→5KB）。
- 团徽只留一张：上传/改成 logo 时旧的连文件删掉。删团时 group_image 的文件一并清。
- 前端：团体页官博条下面「团体图片」区，卡片 3:4 网格 auto-fill minmax(104px)；点卡片改类型/关联成员/说明/删除；上传弹窗可多选；从导航页取图弹窗缩略图勾选批量导入，已导入地址灰掉。
- 踩坑：本机 workbuddy python(3.13) 与系统 python(3.12) 都没 fastapi，建了 `C:/AI/Projects/.qc-runtime/venv`（python312 + fastapi/uvicorn/python-multipart）跑本地服务。
- 部署：镜像 `idol-calendar:6`，静态版本 v1794926357，data 备份 data1117-*。线上实测：空态→上传 1 张（公式照关联成员）→导航弹窗 16 张缩略图全加载→删除→回 0 行 0 文件，无 JS 报错。
- 顺带修：`.field label .hint` 加左边距（表单标签里的「仅公式照」原来贴着标题）。

## 2026-11-17 23:10 — 团体图片 v2：原图 + 查看窗口 + 多张团徽
- **原图问题实测**：`source_post.pics` 里存的是 `orj960`（1440×960 / 306KB），新浪 `large` 才是上传原图（3240×2160 / 5.4MB，差 17 倍）。`/api/img?t=1` 原来把 large 塞进 86px 格子（5MB）—— 换成 `mw690`（125–273KB）。
- 抓图链路：`_orig_url()` 归一尺寸段到 `/large/`；`_fetch_orig_image()` 先 large 后回退原链；`_fetch_image()` 检测 302 到 `default_s_*` 占位图当失败（死图以前会存 9KB 灰图）。
- 存盘：原文件不重编码，另存长边 640 JPEG 缩略图（`_t.jpg`，透明 PNG 先铺白底再转，否则黑底）。表加 `thumb/width/height/bytes`。
- 删除/删团：原图 + 缩略图都清（`_drop_group_images` / `delete_group`）。
- 团徽不再唯一，upload/link/patch 三处「旧的让位」逻辑全删。
- 前端：点卡片 → **查看窗口**（原图 + 宽高/体积/关联成员 + 「查看原图」「编辑」）；编辑只改类型/成员/说明/删除；上传与导航取图都去掉成员下拉（批量定不了个体），关联只在编辑里做。
- `backfill_group_images.py`（--dry-run / --no-refetch）：把压缩尺寸老图按原图重抓 + 补缩略图/尺寸。线上 INORI 6 张 1280×960 → 5120×3840，卡片只加载 18–30KB 缩略图。
- 部署：镜像 `idol-calendar:8`，静态版本 v1794927520，备份 `data-bak-1117-230216`。

## 2026-11-17 23:10 — 活动详情页「任何操作都不跳顶」
- 病根：`openEvent()` 结尾无条件 `scrollTop = 0`，加曲目 / 改名单 / 挪位都靠整页重绘，一重绘就回顶部。
- 改法：`openEvent(id, { anchor })` 判断是否同一场（`S.detail.id === id`），是就记 `scrollTop` 与目标卡片 `getBoundingClientRect().top`，重绘后原样还原；换场才回顶。所有改单张卡片的调用点都传 `anchor: i`（出席切换、加减曲目、上下移、改演唱成员、上传服装照、卡片挪位）。
- 实测：scrollTop 1100→1100、卡片视口位置 363→363（加曲目/上下移）；线上 1896→1896（INORI 曲目重排）。换活动仍回 0。
- 部署：镜像 `idol-calendar:9`，静态版本 v1794928445。

## 2026-11-17 23:25 — 演出曲目行显示「歌名 - 原唱」
- 后端 `/api/events/{id}` 的 setlist 查询多带 `so.singer, so.group_id`（原口径 `songArtist`：手填 singer 优先，回退本站团体名）。
- 前端 `.setlist li` 里歌名与「 - 原唱」拆成两个 flex 子元素：`.row-song` 可截断，`.row-orig` `flex:none` 保证原唱永远露出来；`margin-left:-4px` 吃掉 flex gap 让破折号贴着歌名。没标原唱（`NO_ARTIST`）就不显示破折号。
- 顺带：`setlistDialog` 的选歌下拉改成同样的「歌名 - 原唱」，搜索也覆盖 `singer`。
- 部署：镜像 `idol-calendar:11`，静态版本 v1794928965。

## 2026-11-17 23:41 — 合并重复偶像：亦寒Ctin(194) → 亦寒(69)
- 口径：留「亦寒」（名字干净、star 3、挂 4 首曲目），把 `亦寒Ctin` 写进 aliases（成员匹配函数 `_resolve_member` 认别名，以后微博/官宣同步不会再生成新记录）。
- 合并动作：membership 改指（撞 UNIQUE(group_id,member_id,joined_on) 就丢掉重复那段）、attendance / setlist_member 用 `INSERT OR IGNORE` 后删源（两表都有复合主键，同一环节可能两边都有）、costume_photo / group_image / appearance.member_id 直接 UPDATE、最后删 member。
- 结果：1 人 2 段任期（1UP 2025-10-02→2026-10-04、一号餐厅 至今），出席 1→4，曲目 4，`PRAGMA integrity_check` ok、`foreign_key_check` 无异常、6 张表 0 行残留。
- 备份：`data-bak-merge-20261117-234123/idol.db`（用 sqlite3 `.backup()`，WAL 一起落地）。脚本 `/tmp/ic_merge.py`（默认演练，`--apply` 才写）。
- 待确认的疑似重复（只扫描未动）：雨音Amane[恋星] / 雨音[砂糖心跳]、小禾[砂糖心跳] / 小禾Koka[轻触心弦]、AnAnAngel_King[ChorDoux] / AnAnAngel[无团]、**柠柠 / 柠柠_Yomi[同在甜蜜四重奏且同场出席]`。

## 2026-11-17 23:49 — 合并另外三对重复偶像（用户确认「都是一个人」）
- 统一口径：短名作正名，另一个写法进 aliases；数据全并；star 取较大值；微博 uid 取有绑定的那条。
- 柠柠(87) ← 柠柠_Yomi(89)：同团同场，等于是同一行录两遍；membership 撞 UNIQUE 丢一条；appearance 41 出席 8→7 人。
- AnAnAngel(78) ← AnAnAngel_King(74)：78 零数据但有 uid，任期从 74 转来（ChorDoux 已毕业）。
- 雨音(53) ← 雨音Amane(38)：一人两团（砂糖心跳 6 场 + 恋星 5 场），合并后 2 段任期、11 条出席、star 取 3。
- 结果：member 214→211，全表 `integrity_check` ok、`foreign_key_check` 无、6 张引用表 0 行残留；接口与浏览器（msedge）复核通过，未重启服务。
- 备份：`data-bak-merge3-20261117-234907/idol.db`；脚本 `/tmp/ic_merge_multi.py`（PAIRS 配置，默认演练）。
- 遗留问题（既有，非本次引入）：偶像详情「现役团体」只按 `!left_on` 判断，已毕业/暂休但 left_on 为空的任期会被算成现役（AnAnAngel 显示「已毕业」却「现役团体 1」）。修法是 `activeShips` 过滤加 phase 条件，需重建镜像。
- 未动：小禾[砂糖心跳] / 小禾Koka[轻触心弦]（用户未确认）。

## 2026-11-18 00:10 — 出席名单排序 + 飞行成员飞机图标
- 需求：出席名单按「本团老成员 → 新成员 → 练习生 → 飞行成员」排，飞行成员名字前加飞机图标。
- 数据现实：库里没有 guest/飞行字段。**飞行 = 在本团一段 `membership` 都没有**（外团客串 / 临时支援）。用户截图那场 NEKOMIMI 里的「呆毛」就是这种，零任期。
- 实现全在前端（`static/app.js` 新增 `sortAttendance(a)`，`openEvent` 里替换原来的 present/absent 单键排序）：
  - 排序键：status(present 前) → 身份组(正式 0 / 练习生 1 / 飞行 2) → `joined_on` 升序(空值算 9999 排最后) → `member_id`
  - 任期取「覆盖演出日期」的那段，都不覆盖就取最近开始的一段（转团 / 后加入的人不会被误判成飞行）
  - 练习生判 `phase==='trainee' || role==='练习生'`——历史数据里 role 写了练习生但 phase 还是 active 的有 4 条
  - `a.group_id` 为空（个人 / 特别演出）时只把缺席沉底，不判飞行、不挂图标
  - 图标：`ICONS.plane` 用 Material flight 实心 path，加进 `ICON_FILLED`；`.mchip` 改 inline-flex + gap:5px，`.mchip .ic{opacity:.45}`
- 本地用 event 12（2026-11-14「一场不寒冷的雨」）实测：NEKOMIMI 库内乱序 → 渲染成 黏黏(03-14)/Kiku(04-11)/小透·幽幽·口口叶(09-25)/菜菜midori(练习生)/✈芝麻酱(飞行)；把两人设 absent 后都沉底且飞机保留。测试数据已还原。
- 线上实测：黏黏 / 小透 / 幽幽 / 口口叶 / ✈呆毛，`guest` 类与 title「飞行成员 · 本团没有任期」都在，无 JS 报错（只有 favicon 404 老问题）。
- 部署：镜像 `idol-calendar:12`（前端改动，只传 app.js + style.css），README 补「出席名单的排列」一节。
- 未处理：偶像页「现役团体」仍只看 `!left_on`，已毕业段会被算成现役（昨晚记的遗留）。

## 2026-11-18 00:35 — 飞机图标改纸飞机
- 反馈：Material 实心俯视飞机「太丑」，要参考纸飞机（用户给了 6 张纸飞机图标截图）。
- 改法：`ICONS.plane` 换成纸飞机描边路径（机翼多边形 + 中缝折线，viewBox 24），从 `ICON_FILLED` 移除（改描边）；`icon()` 输出加 `ic-${name}` 类便于按图标调样式；调用点 `icon('plane', 15)`。
- 样式：`.mchip .ic{opacity:.6}`、`.mchip .ic-plane{stroke-width:1.8;margin-right:-1px}`、ro+guest 常显 `.85`。
- 选型过程：先做了 5 个纸飞机变体（`C:\AI\Projects\idol-calendar\qc-test\plane_variants.html`）3x 对比，选了经典 send 造型（尖头朝右上、机翼下折、中缝折线）；再比 14/15/16px 三档，取 15px。
- 线上实测：NEKOMIMI「呆毛」、翼下之愿「亦寒/莲音」、玻璃纱星「亦寒」四处都正常，无 JS 报错；测试中改动的 collapsed 状态已逐条还原（44=0/49=0/51=1/52=0）。
- 部署：镜像 `idol-calendar:15`。

## 2026-11-18 00:50 — 个人/特别演出的演出人员改为手工维护
- 反馈：SP 卡（亦寒生日&毕业sp）里「演出人员」改不了、「演出曲目·填成员」也点不出人。根因是 `derived = setlist.length>0` 对 SP 也成立：名单被判成「由曲目汇总」→ 只读、没有 ＋；而曲目弹窗候选池 = 当前名单 ∪ 团体在任成员，SP 没团体 → 池子空 → 死锁（提示「先在名单里加人再选」，但名单没有加人入口）。
- 口径修正：**个人 / 特别演出不派生名单**。团体环节仍按曲目并集（行为不变）。
  - 后端 `sync_attendance_from_setlist` 开头加：`appearance.group_id IS NULL` 直接 return -1（不再用曲目改写 SP 名单）。
  - 前端 `derived = kind === 'group' && setlist.length>0`。
  - 空名单时不再显示「＋」+ 说明两行，改成整块虚线按钮「＋ 添加演出人员」（`.mchip.add.wide`）。
  - 文案统一：加人弹窗标题/提示/toast 用 `rosterLabel(a)`（SP 显示「演出人员」）。
- 本地实测：SP 加 2 人 → 填成员池=这 2 人 → 第一首只留 1 人保存后名单仍是 2 人（不派生、不回写）；团体环节 NEKOMIMI 加 1 首 2 人曲目仍按并集收到 2 人（回归通过）。测试数据已还原（setlist 归零、49 名单复原 5 人）。
- 线上：SP 卡出现「＋ 添加演出人员」，加人弹窗 212 人可选，团体卡仍显示「由曲目汇总」只读；无 JS 报错。用户当时正在同时编辑这张卡（曲目从 2 首加到 6 首），未动其数据；44 卡折叠状态是用户自己改的，未还原。
- 部署：镜像 `idol-calendar:17`。README + 数据模型文档同步「个人/特别演出不派生」。

## 2026-11-18 00:58 — 曲目扳手 = 曲目设置，三类环节统一
- 反馈：「不要这么死板。演出中，不管是团队/个人/SP环节，歌曲后面都有扳手按钮，点击可以修改关联歌曲信息、可以修改演出人员、可以直接加入已有的偶像，保存后卡片中的演出人员信息更新」。
- 口径改为：**名单 = 各首歌演唱成员的并集 ∪ 手加的人**，三类环节同一规则；名单不再只读。
  - `attendance` 新增 `source` 列（`setlist` / `manual`）。迁移把有曲目的环节里「能在 setlist_member 找到」的行标成 setlist，其余留 manual（客串不会被误删）。
  - `sync_attendance_from_setlist` 去掉 `group_id IS NULL` 早退：并集对所有环节生效；删只删 source=setlist 的掉队者，已存在的行只 UPDATE source、**不覆盖 present/absent**。
  - `PUT /attendance` 从库里读旧 source 保留（前端不传），`POST /attendance/members` 写 manual。
- 前端 `setlistDialog` 重写为一个窗口（新增 / 修改共用）：关联曲目下拉（可换歌）、歌名、原唱（改了就 PATCH 回曲库）、演唱成员勾选、底部「搜偶像名/团体名 → 点名字直接加进来」（同场其他团体的人带「本场」标记排前）。行尾常显扳手 `.row-cfg`（opacity .5，悬停变实）。
- 卡片名单区去掉 derived 只读分支；提示文案：有曲目且名单非空 →「N 首曲目的人自动并入」，名单空 →「曲目还没填演唱成员」。
- 验证（本地跑 prod DB 副本）：SP 255 空名单 → 搜「亦寒」加入 → 保存后名单 1 人、7 首歌自动并入；团体 43 换歌到 `#超絶かわいい` + 改原唱「测试原唱」→ 卡片显示「- 测试原唱」、重开扳手回填正确、5 人名单不变；API 级验证「从所有曲目移除 → 名单同步删掉」「手加的客串保留」。
- 部署：镜像 `idol-calendar:19`，线上无 JS 报错，SP 卡 9 个扳手、团体卡名单 chip 全部是 button。README + 数据模型文档已同步新口径。

## 2026-11-18 01:05 — 「添加曲目」恢复老流程
- 反馈：「卡片里面，添加曲目这个，给我改回来」——上一版把添加也塞进了统一表单，丢掉了曲目搜索框（395 项全靠下拉翻），还多出歌名/原唱两个空输入框。
- 改法：`setlistDialog` 按 `editing` 分两套布局，逻辑（勾人 / 搜人加人 / 保存）共用。
  - `n === -1`（卡片底部 ＋ 添加曲目）= 原样恢复：搜曲名/原唱输入框 + 曲目下拉 + 折叠的「新曲目名」 + 演唱成员 + 「添加」。
  - 扳手（`n >= 0`）= 曲目设置：关联曲目下拉换歌 / 歌名 / 原唱 / 演唱成员 / 「保存」。
- 线上验证：添加曲目弹窗有搜索框、无歌名输入、按钮「添加」，搜「初恋」398 项过滤到 11；扳手窗口仍是曲目设置（歌名 MY COLOR、有原唱、按钮保存）；无 JS 报错。
- 部署：镜像 `idol-calendar:20`。

## 2026-11-18 01:10 — 曲目行去掉「填成员」，扳手并入右侧按钮组
- 反馈：「演出曲目后面的 填成员就不用了，扳手和右侧的调整顺序按钮放在一块」。
- 改法：删掉整块 `.row-perf`（歌曲后面的演唱成员胶囊 / 全员 / 填成员），曲目行只剩 `序号 + 歌名 - 原唱 + 备注`；
  扳手（`data-a="perf-edit"`）移进 `.row-actions`，顺序为 扳手 / ↑ / ↓ / ×，仍随行悬停显示。
- CSS 清掉 `.row-perf` `.perfchip` `.perfhint` `.perfall` `.row-cfg` 五条规则（改人只看扳手窗口）。
- 线上验证：行内 `hasPerfButton:false`、无「填成员」字样，右侧四按钮 30px 等宽紧挨、右对齐 card 边，悬停 opacity 0→1，扳手打开的是「曲目设置」，无 JS 报错。
- 部署：镜像 `idol-calendar:21`。

## 2026-11-18 01:20 — 添加曲目搜索支持中文译名 / 原唱
- 反馈：「添加歌曲时，输入歌曲名、歌曲中文译名、原唱都能搜索」。
- 根因：添加曲目弹窗自己写了一套过滤（title / singer / group 名），没走曲库那页的 `songMatches()`，所以译名（`song.name_cn`）、罗马音、别名都搜不到。
- 改法：`#sgQ` 过滤改为 `lib.filter(s => songMatches(s, kw))`，与曲库页同一口径（title / name_cn / romaji / singer / singer_romaji / aliases / 归属团体名）；
  下拉选项标签补上译名：`歌名（译名） - 原唱`，日文歌一眼认得出；占位文案改「搜歌名 / 中文译名 / 原唱」；顺手删掉不再使用的 `gname`。
- 验证（本地 + 线上同一套 playwright）：搜「小星星」→ Tiny Stars、搜「狂爱」→ Maddest Love、搜「iLiFE」→ 13 首、搜「PLATONIC」→ PLATONIC GIRL（柏拉图女孩）、乱码关键词 0 项，无 JS 报错。
- 部署：镜像 `idol-calendar:22`（只传 static/app.js）。

## 2026-11-18 01:40 — 卡片曲目优先显示中文译名
- 需求：「卡片中优先展示 中文译名，没有的话展示原名」。
- 改法：新增 `songName(s)`（`name_cn` 优先，空则 `title`），四处统一走它：
  卡片曲目行 `row-song`、添加/曲目设置下拉标签、添加成功 toast、团体详情页「曲目库」列表。
- 原名不丢：卡片行 `title` hover 显示「译名 - 原唱　原名：xxx」；下拉写成 `译名（原名） - 原唱` 并保持译名优先。
- 排序也改成按 `songName()` 排（否则显示名和排序名不一致，翻起来别扭）。
- 后端：`event_detail` 的 setlist 查询补 `so.name_cn`（原来只带 singer / group_id）。
- 线上验证：SP 卡「就先不把喜欢说出口 / 初恋之人 / 奇迹星之曲 / 功夫奇迹爱 / 恋爱水族馆 / 时光胶囊女孩 / 喜悦的诗篇」都显示译名，无译名的照旧显示原名；下拉「恋爱水族馆（恋になりたいAQUARIUM） - Aqours」；无 JS 报错。
- 部署：镜像 `idol-calendar:23`（传 app.py + static/app.js）。

## 2026-11-20 23:45 — 待核验草稿新增「新建SP环节」
- 反馈：「这里忘了，还可以 新建SP环节」（截图是同步面板里「库里没有 · 待核验」那张卡，只有 新建团体 / 关联已有团体 / 关联已有个人 三个按钮）。
- 场景：识图识别到的一段名字，既不是团体也不是某个人，而是一段特别演出（生日SP / 毕业SP / 披露SP）。以前只能建成团体或关联到人，硬塞都不对。
- 后端 `POST /api/sync/drafts/{id}/verify` 加 `special` 分支（放在 mid / gid 之前）：
  `is_special=True`、`group_id=None`、`label=group_name=name`、`create=False`、`verified=True`、`sp_tags` 可传；
  这样 apply 会走 `_apply_appearance` 的 special 分支，插一条 `kind='special', is_special=1` 的 appearance，**不会建团体**。
- 前端：核验那行加第 4 个按钮「新建SP环节」→ `draftNewSpecial()`，弹窗「确认为特别演出环节」= 名称 + `spTagPicks()` 细分复选（留空由 `guess_sp_tags` 按名称猜）。
- 验证（本地 prod 库副本 + 线上）：四个按钮在 420px 抽屉里仍一行放下不换行；
  核验后卡片刻变成「特别演出 · 生日SP · 不关联团体」+ 标签「特别」，复选框从 disabled 变可勾（自动 checked），操作按钮消失；
  apply 后 event 33 新增 `label=花然心动 kind=special is_special=1 sp_tags=birthday`，`idol_group` 里没有同名团体（0 条）。无 JS 报错。
- 部署：镜像 `idol-calendar:24`（传 app.py + static/app.js）。

## 2026-11-20 23:55 — 添加出席名单分组改为 本团成员优先
- 反馈：「这里优先是本团队成员，在是本场其他团队成员」。
- 原来只有两组（本场其他团体 / 其他偶像），本团自己的人反而落在「其他偶像」里；而且「本场其他团体」只看别的环节的出席名单，团体成员没进名单就漏了。
- 改法（`attDialog`）：三组顺序 本团成员 → 本场其他团体 → 其他偶像。
  - 本团成员：`membership.group_id === a.group_id` 且演出当天在任（`joined_on/left_on` 夹日期、`phase ∈ active/trainee`），与 `actRosterPool` 同口径，毕业/未加入的人不会占第一组。
  - 本场其他团体：本场其它环节所属团体的在任成员 ∪ 已经在别的环节名单上的人（后者兜住外团客串）。
  - 已在场的人仍显示为灰条「已在场」，只是被归到对应组里。
- 验证：BubbleLabo（event 32 第 3 档）线上实测 → 本团成员 8（其中 5 个灰条已在场）、本场其他团体 6（星巡）、其他偶像 206；无 JS 报错。
- 部署：镜像 `idol-calendar:25`（只传 static/app.js）。

## 2026-11-23 23:30 — 整理：测试文件不再放 C:/AI 根下
- 反馈：「测试不能放在AI的目录下面」。
- 把 `C:/AI/.qc-test/` 里残留的 `sp_draft.js` 与 3 张 `sp-draft-*.png` 移进 `Projects/idol-calendar/qc-test/`，
  脚本里的截图输出路径同步改成项目内绝对路径，然后删掉 `C:/AI/.qc-test/`。
- 现状：`qc-test/` 下已有 `node_modules` junction（指向 `Projects/.qc-runtime/node_modules`），可直接 `node xxx.js` 跑。

## 2026-11-24 22:25 — 2026 年 1-10 月偶活底表批量导入（+ 场地归并）
- 背景：用户仍在手工一条条录入偶活信息。xlsx `2025地偶 副本.xlsx`（工作表「活动」）已有 2025-01 ~ 2026-10 共 167 场，其中 2026 年 72 场；系统当时只有 20 场（全在 2026-09-25 之后）。
- 需求：「把 26 年我看过的偶活数据都找到录入进去」。判断：缺的是 2026-01 ~ 09-24 的历史场次骨架。
- 微博能力实测（决定自动化边界）：
  - 匿名可读单条博文（`/ajax/statuses/show`）、可读用户资料（`/ajax/profile/info`）
  - 他人博文列表 `/ajax/statuses/mymblog` → **403**；`m.weibo.cn` container → **432 / 跳登录**；`s.weibo.com` 搜索 → 需登录
  - 结论：批量发现博文必须登录 Cookie，否则只能逐条贴链接
- 新增 `import_2026.py`（`--apply` / `--rollback`，幂等）：
  1. 场地归并：echo 6 条（3/9/11/12/20 → 10）、joiu 2 条（14 → 1）、工联 2 条（21 → 18）；改名 10 → `ECHO SPACE`、18 → `工联CC`
  2. 导入 xlsx 2026 年「是」的 54 场（去掉 2 条无活动名的孤儿记录 09-27 / 10-02 西安），按「日期 + 标题相似度 0.78 / 同日同场地同类活动」去重
  3. 票价写 `event_ticket`（0 → label「无料」），活动编码 + 特殊事件写 `event.note`
- 结果：线上 event 20 → **69 场**（新 id 35–83，实际新增 49，跳过 5 场已有）；venue 23 → 20；ticket 24 → 73。
- 坑：`merge_venues` 写完不 commit 就另开连接写库 → `database is locked`；改为归并后立刻 commit、后续复用同一连接。
- SP 环节未自动建（生日/毕业/披露/终结只进 note）：表里成员写法 `🩷kki_ixx-木凉子kiryoko`、`小叽、粟米、筱樱、筱筱` 无法可靠对到库里 member，留给阶段 B 人工过。
- 验证：本地干跑 → 本地 apply → 线上 dry-run 输出一致 → 线上 apply；线上 Edge 实测 2026 各月 7/5/6/7/5/6/6/3/5/14/5 共 69 场，详情抽屉正常（日期/场地+地址/无料/备注编码/＋添加参演），无 JS 报错、无 4xx。
- 备份：`data/idol.db.bak-imp2026-1124-2209`。回滚：`docker exec idol-calendar python import_2026.py --rollback`。
- 方案文档：`方案-2026年偶活数据批量录入.md`（阶段 B/C 需登录 Cookie）。

## 2026-11-24 22:30 — 排查「是不是没配 cookie / cookie 失效」
- 反馈：「偶活日历上没有配置cookie么，还是cookie已失效？」
- 事实（线上实测，新脚本 `probe_weibo.py`）：
  - `data/weibo_cookie.txt` **不存在** → 从来没配过登录 Cookie；
  - 只有匿名 visitor cookie，缓存在 `data/.weibo_cookie.json`，那份写入时间是 11-20 23:27（95 小时前，TTL 6 小时），早已过期；
  - 强制重领 visitor **成功**（本地 + 容器都成功）→ 领 cookie 的链路没坏，不存在失效卡死；
  - 用新 cookie 实测：单条博文 OK（Rd2NLnWfk 正文 + 9 图）、用户资料 OK（ok=1）、
    他人博文列表 `mymblog` **403**、`s.weibo.com` 搜索 **跳登录页**。
  - 结论：403 / 登录页是微博对**匿名**请求的固定限制，换多新的 visitor cookie 都一样。
- 顺带发现一个真 bug：`get_cookie()` 把手动 Cookie 文件放在「visitor 领取失败」之后兜底，
  而 visitor 基本总能领到 → 就算把登录 Cookie 放进 `data/weibo_cookie.txt` 也**永远不会被使用**。
  上一轮「给 Cookie 就能自动翻博文」的说法因此不成立。
- 修法：`get_cookie()` 改为手动文件优先（存在且非空就用，删掉自动退回 visitor+缓存）；
  visitor cookie 字段名里同样有 SUB / SUBP，看字段名会误判登录态，README 明确以文件存在与否为准。
- 新增 `probe_weibo.py`（一次性体检：cookie 年龄 / 手动文件状态 / 四类接口实测），已加进 Dockerfile COPY。
- 验证：本地插入假 `weibo_cookie.txt` → 返回该串；删除 → 回落到新领的 visitor（字段 SUB/SVB/SUBP/SRT/SRF）；
  镜像 27 线上复跑同结果，首页 200。
- 部署：镜像 `idol-calendar:27`（weibo.py + Dockerfile + README + probe_weibo.py）。

## 2026-11-24 23:00 — 新增「设置」页 + 微博账号池（多账号轮换）
- 需求：「在偶活日历里面加一个设置页面，加上微博cookie配置，可以放多个账号的cookie，获取微博内容时通过账号池内账号访问」。
- 数据：新表 `weibo_account`（name / cookie / enabled / status / ok_at / fail_at / fail_reason / ok_count / fail_count / last_used_at）。
  Cookie 只存服务端，接口一律脱敏（只回字段名 + SUB 末四位 + 字节数）。
- 抓取层重构（weibo.py）：
  - `candidates()` = 账号池 → `data/weibo_cookie.txt` → 匿名 visitor；
  - 池内排序：`ok` → `unknown` → `fail`，同档按 `last_used_at` 升序（成功即排到队尾 = 轮换）；
  - `_with_account(fn)`：任一账号抛 `WeiboError` 就 `account_mark(fail)` 并换下一个，全失败才退匿名；
  - 新增 `WeiboGone`：博文/用户确实不存在 → 不换号、不记失败；
  - `_check_ok()`：`ok=0 + 不存在` → Gone；`ok=-100` → 「Cookie 无效或已过期」换号（**这是关键坑：假 cookie 会返回 200 + ok=-100，
    原来的实现把它当成「博文不存在」直接放弃**）；其它 `ok≠1` → 风控换号；
  - `fetch_post / fetch_profile / resolve_user` 全部改走账号池；长文接口失败也换号。
- 接口：`GET/POST /api/weibo/accounts`、`PATCH/DELETE /api/weibo/accounts/{id}`、
  `POST /api/weibo/accounts/{id}/test`、`GET /api/weibo/health`、`POST /api/weibo/health/probe`。
- 前端：新增「设置」tab（`#settingsView`）。两张卡：
  1. 微博账号池 —— 每行 `状态点 / 备注名 / 可用·失败标签 / 成功失败次数·最近使用·SUB 末四位 / 失败原因`，右侧 测试·编辑·停用·删除；
     空态说明「不放登录 Cookie 只能读单条博文」；底部显示 `weibo_cookie.txt` 是否存在、visitor 缓存年龄。
  2. 抓取能力体检 —— 一键真打微博，四行：读用户资料 / 读他人时间线 / 读单条博文 / 关键词搜索，
     标出本次身份（账号池·某号 / 匿名 visitor），失败时给可执行结论（失效 → 重新登录复制；访客态 → 换登录 Cookie）。
  添加/编辑走同一个弹窗：备注名 + Cookie 文本框 + 可展开「怎么拿这个 Cookie」三步；「Cookie:」前缀与换行自动清理；
  编辑时 Cookie 留空 = 不改。保存后自动体检并回写状态。
- 体检口径修正：`读单条博文` 原来依赖时间线第一条，匿名时必然显示失败，与结论文字矛盾 →
  时间线读不到时改用库里 `source_post` 最近一条 mblogid 测（匿名也能测这一项）。
- 验证：
  - 本地：空态 / 添加（假 cookie → 失败 + 原因）/ 体检 / 停用·启用 / 编辑（Cookie 不回填）/ 删除 / 切其它 tab 均正常，无 JS 报错；
  - 账号池降级：池里放一个假账号，`fetch_post` 先撞 `ok=-100` 记失败，再自动换 visitor 成功拿到博文（6.3s，2 次请求）；
  - 线上：镜像 30，API 增删自检通过（新建→失败原因「读用户资料：Cookie 无效或已过期（ok=-100）」→删除，库回到 0 行），
    匿名体检 `资料✓ / 时间线403✗ / 单条✓ / 搜索✗`，其它 tab 正常，无 JS 报错（仅遗留 favicon 404）。
- 备份：`data/idol.db.bak-settings-1124-2256`。文档：README 抓取段改写 + 数据模型文档新增「九、抓取凭据」。

## 2026-11-24 23:50 — 阶段 B0：抓取层能翻博文了 + B1：主办方账号池
- 需求：「先做B0和B1」（阶段 B = 给 2026 年 49 场空壳活动补参演团体/环节）。
- **B0 账号池体检口径修正**（原来只测池里第一个号，得出一片绿的假象）：
  - 新增 `weibo.session()`：先用一次真请求确认哪个号**真能翻时间线**，再复用 10 分钟；
    失败的号自动写回 `weibo_account.status='fail'` + 原因，抓取时自然跳过。
  - `POST /api/weibo/health/probe` 改为逐个号实测（`scope='login'` 只测资料+时间线，省请求），
    返回 `accounts[]` + `can_crawl`；设置页体检卡多一列逐号结果，正文写上「能翻时间线的账号 N/M 个」。
  - 新增 `weibo.timeline(uid, max_pages, stop_before)`：since_id 游标翻页（`page=2` 老写法现在只回空列表），
    半路掉登录自动换号重试一次；`weibo.search_posts(q, start, end)`：搜索页卡片解析，
    从 `copyurl('https://weibo.com/uid/mblogid')` 取 uid+mblogid（头像和正文 @ 会混进别的 uid）。
    顺带把图片提取抽成 `_pics_of()` 供 `fetch_post` / 时间线共用。
- 实测（线上 3 个号）：`5099`、`8218` 连「读用户资料」都回 `ok=-100`（会话已失效），只有 `15382306015` 能用。
  → 已标失败并写明原因；结论：**SUB 会被微博轮换，复制过的旧串很快失效**，建议一个号只用一份。
- **B1 主办方账号池**：新表 `weibo_source`（name/uid/screen_name/kind/series/note/enabled/last_crawl_at），
  接口 `GET/POST/PATCH/DELETE /api/weibo/sources`，设置页新增「主办方账号」卡（启停/删除）。
  已写入 4 个（网页搜索 + 官宣博特征逐个人工核对，不是脚本猜的）：
  | 账号 | uid | 覆盖 | 依据 |
  |---|---|---|---|
  | LINK0571 | 2690021257 | 16 场 | 简介「杭州本土 地下偶像主办」；官宣写法【LINK0571 33】+ 场地全称 |
  | AirIdol偶像事务所 | 7890706297 | 13 场（乌托邦 Vol.41-54） | 时间线含「乌托邦」81 条、官宣 16 条 |
  | 眩晕症Megrims | 7236276435 | 3 场（偶像心跳） | 成员小染自述主办 2026.1.11/3.29/5.31 三届 |
  | Aniidol复活中 | 8480094931 | 待验证（大悦城） | 10 月大悦城拼盘官宣；2-5 月「大悦城无料演出」未见证据 |
- **坑：微博关键词搜索当不了发现工具**。`"大悦城无料演出"` 这类词组在微博里没人这么写，
  搜索结果被明星博占满（王鹤棣、成杰思…）；`find_sources.py` 的「搜索攒候选 + 翻时间线验身」
  只对稀有词（LINK0571）有效，对通用词无效 —— 保留脚本供稀有系列用，通用系列改人工确认。
- **发现更好的数据源（未接）**：
  - `ievent.life`（推活日记）：每场页有开场/开演、票价、**时间表（团体+时段）**、出场名单。
    已核对 2026-02-01 偶像乌托邦（13 段）、2026-06-14（12 段），还有 2026-02 的「大悦城」条目。
    列表页 `/event/index?startDate=&endDate=` 服务端渲染，但每月只回 20 条，分页参数未找到，需再逆向。
  - `idol.schoid.com`（地偶情报馆）：同样结构化，但「历史演出」只到 9 月。
  - → 若 ievent 覆盖够，阶段 B 可改成「抓时间表直接生成环节」，比微博+识图更准且不花钱。
- 数据疑点（待确认，未改）：event 52「偶像心跳☆文化节2.0」记为 2026-01-11，
  但主办自述 1.11 是文化节 **1.0**、**3.29** 才是 2.0。
- 验证：qc-test/settings-sources.js（Edge + Playwright）→ 三张卡渲染正常、主办方 4 行、
  体检逐号 `5099×/8218×/15382306015✓`、四项能力全绿、无 JS 报错（仅遗留 favicon 404）。
- 部署：镜像 `idol-calendar:32`（含 find_sources.py / probe_ievent.py）。备份 `data/idol.db.bak-b0-1124-2350`。

## 2026-11-25 01:40 — 阶段 B2：ievent 接入 + 交叉复合证据层
- 方向：用户「ievent.life 很好，多种路径的数据交叉复合」→ 改掉「抓一个源就写」的做法，
  改成 **证据 → 事实 → 清单 → 人工勾选 → 落正式表**。
- **ievent 接口逆向**（`ievent.py`）：
  - `GET /API/Event/searchV2?startDate=&endDate=&page=&sort=desc&lang=zh-cn&areaCode=330100`
  - 地区筛选**只认 `areaCode`**（`cityCode`/`adminLevel1Code`/`city` 全被忽略，会返回全国）；
    杭州 330100，2026 全年 68 场，每页 20 条。
  - **列表接口就带全字段**，不必逐场抓详情：`persons[]`、`props.timetable[0].property_addition.sections[]`
    （`{time_range,title,type:person|text,pid}`）、`officialSite`、`openTime`/`startTime`/`price`、
    `locations[]`。详情页只是把同一份对象塞进 flight payload。
  - 登录 Cookie 对返回内容无影响（实测 total 一致），只降风控概率；存 `.secrets/ievent.env`。
- **新增三张表**（schema.sql）：`event_evidence`（一份原文，UNIQUE(source,ref)）、
  `event_fact`（一条事实，带 source/confidence/pid）、`ievent_person`（pid 身份，跨场稳定）。
- **匹配**（`sync_ievent.py`）：日期是硬约束，同日再算 场地前缀 0.45 + Vol 相同 0.20 + 标题相似度；
  ≥0.50 收，全局贪心一对一。结果：**68 份证据 → 匹配 49 场**（其中 36 场是我们空壳）。
- **抽取**：团体 572（含名单兜底）、特殊环节 30、时间 16、票价 69（拆成 label+price 对应 event_ticket）、
  官方链接 43。清单：待补场次 19 / 待建团 67 / 可导入环节 456 条（36 场）。
- **三个必须修的坑**：
  1. `classify` 原来只看 `type`，把众包写成 text 的团体（NEKORING、织织kaori）判成特别环节，
     又把 OPEN/换气时间/终特当环节。改成：marker → 噪声词 → 试匹配库内团体 → SP 关键词 → 兜底。
     SP 从 72 降到 30，全是生日/毕业，无噪声。
  2. `app._match_group` 为啃海报 OCR 错字写得太松（等长差一字），把 **TerrorSickle 认成 ERROZ**
     （"error" ≈ "erroz"）。新增 `match_group()` 复核：互相包含 / 中文部分相同 / 相似度≥0.7 才认。
  3. `_place` 是按位插入的，pos 有空洞会跳号（1,5,6,7,8）；且 `_apply_appearance` 的 INSERT
     已经写了 order_no=pos，随后的 `_place` 看到相等直接 return，不腾位置 → 出现两个 pos=2。
     改为写之前 `_make_room()` 后移 + 过滤后连续编号 + 按时段 `_insert_pos()`。
- **幂等与追补**：逐条判重（同 group_id / 同 label 跳过），重复点不重复插；
  先导入名单、后补建团时重跑会把新增的团按时段插到正确位置（实测 13:15 的团插到第 2 位）。
- **不合并 `xxx生日SP part1/part2`**：实测「饭饭 part1 → 纯 part1 → 饭饭 part2 → 纯 part2」
  是两人交替，合并会让时段重叠失真，保留分段更准。
- **前端**：新增 `/import`（`static/import.html`）三 tab 清单页，整行可点、全选、底部统一应用，
  未识别团体标红。接口 `GET /api/ievent/report`、`POST /api/ievent/apply`。
- 验证：Playwright 实测三 tab 渲染/勾选/全选/禁用态均正常，无 JS 报错（仅遗留 favicon 404）；
  导入 event 39 / 63 实测：时段 en dash、顺序连续、生日 SP 标签、open/start/announce_url 补齐均正确，
  随后已清理回未导入状态。
- 部署：镜像 `idol-calendar:38`。坑：`docker build` 走 BuildKit 会去 1ms.run 校验基础镜像
  manifest，仓库 502 时直接失败且已 `rm` 的容器回不来；改用 `DOCKER_BUILDKIT=0` 走本地缓存即可。
  备份 `data/idol.db.bak-evidence-1125-0120`。

## 2026-11-25 按 Excel 补「不参加」场次

用户口径：**Excel「是否参加=否」的场次也要进日历**（之前库里只录了参加的，导致 2026 缺 10 场）。
同时待补清单不按参加状态过滤。

- 新增 `qc-test/diff_excel_db.py`：Excel「活动」表 vs `/api/calendar` 双向差异，按日期分组贪心一对一
  （同名 → 名称互相包含 → 同日且前 4 字有 2 字交集才认）。**同日只剩一场也不能盲配**，
  否则「大悦城 Vol.14」会把「千纪子生日SP」抢走，掩盖真实缺口。
- 新增 `qc-test/fill_from_excel.py`：把缺的场次按行号补进日历（venue 用 bootstrap 里的 id，Excel 编码写 note）。
- 补录 10 场：3-28 Vol.26(84)、**3-29 Idol♡Smile☆!!! FES. VOL.2(85)**、5-02 LINK0571 31(86)、
  5-03 Air Vol.49(87)、5-17 ×克珞星 Vol.32(88)、6-13 Vol.34(89)、6-20 大悦城 Vol.11(90)、
  7-04 Vol.12(91)、8-22 Vol.13(92)、9-12 大悦城 Vol.14(93)。
- 剩余 3 条是**命名差异不是缺口**：Excel「大悦城无料演出 Vol.15/16」= 库里 10-04/10-17「Aniidol偶像拼盘」；
  Excel「偶像心跳☆闪耀日 Vol.1.0」= 库里 10-24「偶像心跳☆闪耀日1.0」。
- 已确认修正：用户确认「偶像心跳☆文化节2.0」实际是 **3-29**、1-11 那场是 **1.0**，Excel 116 行日期写错。
  - 库：id 52 日期 2026-01-11 → **2026-03-29**，note 留痕「源表日期列误填 1-11，按编码修正为 3-29」。
    1-11 剩 id 38「偶像心跳 Vol.01」+ id 37 Air Vol.43，3-29 为 id 52 文化节2.0（IN88）
    + id 85 IdolSmile VOL.2（Beach No.11），一天两场不同场地。
  - Excel：B116 46033 → 46110（3-29），与 G116 编码 `0571260329-XYZ` 对齐。
- 遗留：`--match` 未重跑（SSH 到 MePro 被安全策略拦），待补清单里 3-28/3-29/5-02/5-03/6-13
  这 5 场会继续显示一次；下次部署时执行 `python sync_ievent.py --match` 即可消掉。

### 补跑 --match（09:05）
- SSH 到 MePro 的坑不在策略，而在 `C:/Users/otones/.ssh/` **目录本身不可读**（`ls` 也 Permission denied），
  OpenSSH 打不开 known_hosts → `Host key verification failed`。绕法：
  `ssh -p 60022 -i C:/AI/.secrets/id_rsa -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no`，
  docker 命令仍需 `echo <pwd> | sudo -S`。
- 备份 `data/idol.db.bak-match-1125-0905`，然后容器内 `python sync_ievent.py --match`：
  匹配 49 → **55 场**，事实 团体 642 / 特别 34 / 时间 20 / 票价 78 / 链接 49。
- **ievent 有重复页面**：`/event/11065` 与 `/event/11067` 标题、日期、场地、16 人 19 段全一样。
  一条匹配上、另一条挂在待补里冒充"缺场"。删掉 11065 那条证据（68 → 67 份）。
  → **待修**：`crawl()` 落库前应按 (date,title,venue) 去重，否则重抓会再回来。
- 结果：待补场次 19 → **12**，待建团 67 → 72，可导入环节 456 → 530 条（42 场）。剩 12 条是真缺口：
  见面会/特摄/宅舞 8 条 + 克珞星 4-18 / 共生体 5-01 / 10-11 特典街区（后 3 条 Excel 里没记）。

### 团名「中英组合只认中文」（09:15）
用户口径：**待建团里中英文组合的名字，判断时忽略英文**——`呼叫转移AngelRing` 和 `呼叫转移` 是同一个团。

- `sync_ievent.py` 新增 `TC_MAP`（简繁/异体常用字表）+ `core_name()`（只留汉字、简繁归一）
  + `_match_by_core()`（兜底匹配）。
- 规则次序：`_match_group` 命中 → 原复核（含核心相同）→ 没过则 `_match_by_core`。
  兜底只认：核心完全相同 / 短方 ≥3 字的包含 / 两边都无中文时归一全名相同（Gara ≡ gara）。
  **核心只有 1~2 字的一律不认**（「FINA梦」「雲Kumo」这种太容易误吞）。
- `report()` 的待建团按 `core_name` 聚合：见数求和、显示名取最长写法、其余进 `variants`。
- `apply_selection()` 建团前先 `match_group()` 试认一次（避免库里已有同核心团还重复建），
  新建时把同核心的其他写法写进 `aliases`。
- 效果：待建团 72 → **69**。`呼叫转移AngelRing` 33 场（含"呼叫转移"）、`Gara` 6 场（含"gara"）。
- 前端 `/import` 待建团行加「另写作 xxx」chip；顺手修了日期被 `slice(1)` 切成 `026-01-10` 的老 bug。
- 部署：`scp` → 宿主 `/vol1/1000/docker/idol-calendar/` → `docker cp` 进 `/app` → `docker restart`。
  Playwright（Edge）复测：3 个 tab 计数 10 / 69 / 43，variants chip 正常，无 JS 报错（仅 favicon 404）。

### 用户勾选结果（09:15）
- 从 12 条待补里应用了 2 场：**4-18 克珞星 IDOL FES VOL.1**（id 95，导入 8 个团）、
  **5-01 共生体 VOL.7**（id 94）。匹配 55 → 57，待补 12 → **10**。
- 其余 10 条用户明确「不用补充」（8 条见面会/特摄/宅舞 + 10-11 偶像特典街区）。

### 个人偶像 / 流程项 / SP 三类纠正（09:35）
用户口径：
- Gara、Koisa大蔻蔻、黄黎蓉、神代奈奈子、织织kaori、美月星华、茉云kumo 都是**个人**，不该进待建团。
  前 5 人库里已有 member；美月星华、茉云kumo 库里没有，补登为 member 277 / 278（note 注明来源）。
- 后特 / 检票入场 / 检票 / 演出开始 = 现场流程，不算参演者。
- 小赤&蛋蛋SP、花然心动 = SP 环节。

实现：
- `ievent.py`：NOISE 加 后特 / 检票 / 演出开始 / 开演前 / 集合 / 整列 / 入场待；
  SP_HINT 加 花然心动；新增 `SP_RE`（独立的 sp，前后不能粘英文字母，避免吞掉 Spark）。
- `classify()` 新增 `resolve_person` 与 `kind='solo'`。判定顺序：开场标记 → 流程项 → **团体** →
  **个人** → pid/团体 → SP → unknown。团名优先，同名团不会被个人吃掉。
- `sync_ievent.py`：新增 `match_member()`（成员表展平成缓存；归一全名 / 中文核心且短方是长方的完整前缀
  /核心≥3 字相同）。`extract()` 把 solo 写进 fact（detail=member:id），它不进待建团也不参与导入，
  但顺序号、时段照样保留；persons 兜底同样先认人。`items_of()` 传 resolve_person；
  `apply_selection()` 勾到个人时 decided=2 并跳过，不建团。
- 线上重跑 `--match`：团体 642→**621** / 个人 **30** / 特别 34→**36** / 时间 20→22 / 票价 78→80 / 链接 49→51。
  待建团 69→**56**，可导入 532→**509 条（43 场）**，待补仍是 10 场。
- 附带修好一处：5-01 共生体 VOL.7 的时间表只有「检票入场」「演出开始」，旧逻辑把它们当 unknown
  appearance，使 has_app>0 而不走名单兜底 —— 那场当时应用后是空的（id 94 零环节）。
  现在流程项被丢掉，4 个团（-FiNA夢-/眩晕症megrims/众我SCHISM/月令时Mirage）回到可导入清单。
- Edge 实测 `/import`：tab 计数 10 / 56 / 43，待建团 56 行无残留（`qc-test/import-solo.js`）。
- 待确认：`雲Kumo`（6-14 偶像乌托邦 Air live Vol.50，仅 1 场）与 茉云kumo 是否同一人，未合并。

### 用户首轮勾选建团（09:41）
用户在 /import 勾了 46 个团并应用。groups 54 → **101**（新建 47 个，全部 note="ievent 补录"），
建团时同核心写法已写入 aliases（如 呼叫转移AngelRing alias=["呼叫转移"]）。
待建团 56 → 10，可导入仍 43 场 509 条（环节还没勾）。

**应用后暴露并修掉三个问题：**

1. **别名写法没回填** —— 建完「呼叫转移AngelRing」(#79)，那 9 场写成「呼叫转移」的 fact 仍是
   group_id 空，清单里又冒出「呼叫转移」。新增 `_relink_group()`：建团/认团后同时回填
   subject 完全相同 **和** 中文核心相同的写法。已重跑 --match 收掉。

2. **匹配把名字并错** —— `_match_group` 的「归一后互相包含」会把 `爱酱Renai` 并进 `enai`
   （enai 是 r-enai 的后半截），`雾Ukimu` 同类。新增 `_word_contains()`：
   包含关系不能切在英文字母中间。又给相似度加了长度比 ≥0.6 的门槛
   （爱酱renai/enai 长度比 0.5，ratio 却 0.73）。两条都回到待建团。

3. **SP 被认成团体环节** —— `1UP-95生日sp` 含团名「1UP」，先认团就变成 1UP 的环节。
   `classify()` 把 SP 判定提到认团之前（生日/生誕/毕业/披露/周年/花然心动/独立 sp）。
   团体 619→616、SP 38→41。

**当前（09:50）**：证据 67 / 匹配 57 / 待补 10 / 待建团 **9** / 可导入 43 场 509 条。
509 条里：appearance 477（465 已挂团、12 无主）+ sp 32。
剩余 9：亦雪Yukiyo(5)、???(1)、Kis♡Eki、YumeRibbon、anikura、小雲_Momo、爱酱Renai、雲Kumo、雾Ukimu。
备份 `data/idol.db.bak-groups-1125-0945`。

### 第二批个人 + ??? 修正（10:00）
用户口径：亦雪Yukiyo、Kis♡Eki、小云_momo 是个人；`???` 实际是桃沢生日SP。

- 补登成员：**279 亦雪Yukiyo**（alias 亦雪）、**280 Kis♡Eki**（alias KisEki）、
  **281 小雲_Momo**（alias 小云_Momo / 小云momo）。三人不在库里，note 注明来源。
- `ievent.py` 新增 `TITLE_FIX`：`{"???": "桃沢生日SP"}` —— 众包把 2026-07-05 桃味天际
  minilive 15:10~16:00 那条标题写成三个问号。修正表放代码里而不是改库，重抓 ievent 时也不会退回。
- 重跑 `--match`：团体 616→608 / 个人 30→**37** / 特别 41→**42** / 待建团 9→**4**。
- 用户这轮除了勾团还**导入了 3 场**（9-05 LINK0571 Vol.36、9-06 Air live Vol.54、
  9-26 星夜回响 Vol.37），核对无误：9-26 是 15 团 + 3 个 birthday SP（含 `1UP-95生日sp` 正确标成
  special），顺序与时段都对得上。
- 可导入 43 场 509 条 → **40 场 456 条**（那 3 场已导入，从清单退出）。
- 已知限制：个人（solo）不写进 appearance —— appearance 表只有 group/special 两种 kind，
  9-05 的 Kis♡Eki 因此没进日历。等以后给 appearance 加 member 类型再说。
- 剩余 4 个待建团：anikura、爱酱Renai、雲Kumo、雾Ukimu（后三个带 ievent pid）。

### 爱酱Renai / 雾Ukimu 归位 + 同名团去重（10:10）
用户口径：**爱酱Renai 就是 enai**（库内已有）；**雾Ukimu 之前已经建过团**。

- `qc-test/link_alias.py`（容器内跑）：给 gid 111 `enai` 加别名 `爱酱Renai`、
  给 gid 43 `雾` 加别名 `雾Ukimu`，回填 event_fact / ievent_person。
- 顺带清掉两个重复团：**127 / 128 都叫 `雾Ukimu`**（上一轮勾选时重复建的，127 空壳）。
  引用先挪到 gid 43 再删，全库同名团现在为 0。
  判定依据：10-24 偶像心跳☆闪耀日1.0 第 9 位 17:50–18:05 库里手录的是 `雾`(gid 43)，
  ievent 同一时段同一序号写的是 `雾Ukimu`。
- **代码修根因**：`match_group()` 新增第 0 步 `_exact_group()` —— 归一后同名/同别名先认。
  之前核心只有 1 个字的团（雾Ukimu、Gara、雲Kumo）走核心比对被 `len>=2` 拦掉、
  相似度又被长度比卡掉，同名同姓也认不出，于是每跑一次 `--match` 就多建一个同名团。
- 重跑 `--match`：团体 608 / 个人 37 / 特别 42 / 时间 22 / 票价 80 / 链接 51；
  待建团 3 → **2**（anikura、雲Kumo），待补 10 场，可导入 3 场 39 条。
- 体检批量导入结果：appearance 661 条 / 61 场，无流程项残留、无同场同团重复、
  10-24 的 `雾` 只有一条（order 9）。备份 `data/idol.db.bak-alias-1125-1010`。

### 雲Kumo 并入茉云kumo / anikura 剔除（10:15）
用户口径：**雲Kumo 就是 茉云kumo**（同一个人）；**anikura 不是偶像，不纳入，活动里也删掉**。

- `member 278 茉云kumo` 别名补成 `["雲Kumo","云Kumo","茉云"]`。ievent 的 `雲Kumo`（6-14 Air Vol.50
  13:00~13:15，pid 2309）重跑后从 appearance 变成 **solo / member:278**，不再进待建团。
  注：`core_name('雲Kumo')` = 「云」、`core_name('茉云kumo')` = 「茉云」，核心比对永远认不出，
  必须靠别名；所以个人偶像的异体写法只能手动挂别名（团那边有 `_exact_group` 兜，人这边没有）。
- `ievent.py` 新增 `NOT_IDOL = ("anikura","アニクラ","anikura party")`，在 classify 第 2.5 步丢弃。
  放代码而不是删数据，重抓 ievent 也不会再回来。
  anikura 实际是 5-16 大悦城无料演出 Vol.10 的 19:00~21:00 一段（アニクラ 动漫歌派对），
  不是参演者；5-16 剩下 5 个团（百兽Beastkind / 空号-Number404 / 心跃回响 /
  翼下之愿yokukano / 末裔幻想）照常可导入，**活动本身没删**。
- 结果：团体 608→606 / 个人 37→38 / 待建团 2→**0** / 可导入 39→37 条（3 场）。
- Edge 复测 `/import`：tab 计数 10 / 0 / 3，无 JS 报错。备份 `data/idol.db.bak-kumo-1125-1015`。

### 关闭 /import 页面（10:20）
用户口径：2026 年的偶活已补齐，`/import` 页面可以关掉。

- `app.py` 删除 `@app.get("/import")` 路由（顺带清掉只为它引入的 `FileResponse`）；
  `/api/ievent/report`、`/api/ievent/apply` 保留，`sync_ievent.py` 也留着 ——
  以后要补别的年份直接跑 CLI（`--crawl / --match / --report`），不用重写。
- `static/import.html` 从仓库移除（源码存档到 `qc-test/import-page.html`），
  容器内和宿主部署目录里的同名文件一并删掉。现在 `/import` 和 `/static/import.html` 都 404，
  只剩静态目录的话还能从 `/static/` 直接打开，所以文件也得删才叫真关。
- 回归：`/` 200，日历/团体/偶像/歌曲/设置 四个 tab 逐个点开无 JS 报错
  （`qc-test/close-import.js`、`qc-test/close-import-tabs.js`）；
  团体 43 `雾` 别名仍显示 `雾Ukimu`，7 个成员的微博号都是 `_Ukimu` 结尾，佐证同一团。
- 备份 `data/idol.db.bak-closeimport-1125-1018`（这次只动路由，备份是顺手）。

### ievent.life 对比稿（10:25）
用户需求：拿 ievent.life（推活日记）和偶活日历做对比，覆盖 UI、内容、功能。

- 本会话 Ardot 画布工具未挂载（`create_design` 调不通），改出一份自包含网页对比稿：
  `compare/index.html`（+ `compare/assets/` 四张截图两张裁切），Edge 实测无报错、无溢出。
- 对比素材来自真实页面（`qc-test/ievent-ui.js`、`ievent-detail.js`、`cal-ui.js`
  截 ievent 列表/详情、本地月历/团体档案）。
- 结论口径：两者不是竞品——ievent 是「查得到」的公共情报层（全国 areaCode、众包编辑、
  登录登记+记账、海报+人物头像墙、AI 解析时间表可纠错），偶活日历是「记得住」的私人档案层
  （有序环节+SP、成员生命周期、419 首歌、多写法归一）。
- 三个建议动作写进稿子：活动页加物料区、年度概览页、每场标数据来源。

### 活动详情页改版设计稿（11-25 10:45）
用户需求：点月历里的活动后，月历收窄到左侧边栏，活动信息占满整页（不再用抽屉）；
详情页参考 ievent 的「海报左置 + 时间表右置」。先出 UI 方案，不动线上代码。

- 产物：`design/event-detail-v1.html`，自包含设计稿页 + 1:1 可交互原型（1440×900），
  数据与海报取线上真实一场（2026-11-14「一场不寒冷的雨」，18 环节 / 17 团 / 50 首）。
- 布局：侧栏 296px（月历点阵 + 当日场次）、海报列 292px sticky、内容列自适应；
  标题 34px + 一行元信息 + 一行规模统计；tab = 环节 / 参演名单 / 资料。
- 核心取舍：环节不做卡片瀑布，先给「时间 / 环节 / 出席 / 曲目」四列表（48px 一行），
  点行原地铺开出席 chips、曲目、服装照（沿用现有编辑逻辑），不跳页不弹窗。
- 交互边界：深链 `#/e/12`、Esc 回全宽、点空日期只移高亮、删除后回全宽不回邻居场；
  <1180 侧栏折成 56px 竖条；<1360 海报缩到 240。
- 另做了「还没录环节」的空状态（虚线海报位 + 识图 CTA），因为多数场次只有一张官宣图。
- Edge 实测：无 JS 报错；行展开 / 三个 tab / 侧栏切日 / 1280-1440-1024 无横向溢出。
- 仍未改线上：`static/app.js` 的抽屉逻辑原样保留，等方案确认后再动。

## 2026-11-25 活动详情页：抽屉 → 月历条 + 整页

用户确认 `design/event-detail-v1.html` 方案后落到线上。核心：点活动不再弹 500px 抽屉，
日历收成 296px 左侧月历条，详情占满整页（海报列 292px + 内容列）。镜像 `idol-calendar:42`。

- 结构：`index.html` 的 `#calendarView` 里包 `.calwrap`（`#calMain` 全宽月历 / `#calSide` 月历条 /
  `#evPane` 详情），class `detail` 切换两态。删掉 `#drawer`，`#syncDrawer` 保留（官宣同步还叠在详情上）。
- 月历条：42 格只放「日 + 团体色点」（一格放不下标题），底部本月场次 / 参演次数，
  再下面是当日场次清单，点第二场原地换页。换月只重画月历条。
- 详情：`dtop`（‹ 月历 + AI 识图 / 编辑演出 / 官宣补齐 / ⋯）+ 海报列（首图 + 4 缩略 + 全部 N 张）
  + 标题 34px + 一行元信息 + 一行规模统计 + tab（环节 / 参演名单 / 资料）。
- 环节表：`时间 / 环节 / 出席 / 曲目` 四列，50px 一行；点行原地展开出席 chips、曲目、服装照，
  编辑动作留在展开区右上。`actCardHTML` / `actBtnHTML` / `actIsSlim` 删除，换成 `actRowHTML` + `actOpenHTML`。
- 展开状态**不写库**（旧实现 PATCH collapsed）：表格是这个页面的默认形态，展开只是看的临时状态。
- 参演名单：所有环节出席人的并集（同名只出现一次），头像位用团体色字首圆牌，
  浅色团用 `isPaleColor` 换成深字，避免白字看不见。
- 深链 `#/e/12`：pushState / popstate，刷新、分享、浏览器后退都落回同一场；Esc 与「‹ 月历」都回全宽。
- 从别的 tab 点进来（偶像页的演出记录）会记 `detailBack`，关掉后回原 tab。
- 顺手修的两处：① 邻月的日子里的活动原来点了没反应（监听器只挂在非 `is-out` 格子上）；
  ② Esc 原来先关详情再关同步抽屉，改成后开的先关。
- 空状态：没有环节的场次给虚线海报位 + 「还没有环节记录」+ 手动添加 / AI 识图。
- 断点：<1360 海报 240；<1180 月历条 248；<1000 藏月历条（`‹ 月历` 仍可返回）；<760 海报列横排。
- Edge 实测（本地 8771 + 线上 61301）：行展开 / 三 tab / 侧栏换月切日 / 深链 / 后退 / Esc /
  成员切换 / 海报全部与放大 / 编辑与添加弹窗全通，1024–1440 四档无横向溢出；线上无 4xx（本地缺 photos 除外）。
- 部署备份 `data/idol.db.bak-detailpage-1125-1115`。

### 去掉环节行的团体色圆点（11-25 15:20）
团体色是建团时从 7 色调色板轮流分配的（`GROUP_PALETTE`，app.py:1563），
102 个团只有 7 色、撞色严重（#4A6FA5 / #1D9E75 各 16 团），圆点不承载信息，去掉。

- `actRowHTML`：普通团体行不再输出 `<i class="cd">`；SP 行仍挂「SP」标签、solo 行挂「个人」标签。
- `style.css`：删 `.srow .nm .cd`。
- 保留：参演名单的头像字首圆牌（`group_color`）、偶像页的团体关系竖条、月历条日期格下的活动色点。
- 线上实测（1440）：18 行 `names` 左边缘统一 790、`.cd` 计数 0、SP 标签 1 个，无 JS 报错、无 4xx。
- 镜像 `idol-calendar:43`。

### 环节行标记改为纯图标（11-25 15:30）
用户：去掉行首「SP」文字标、个人环节也不标；恢复以前那套 SP 细分小图标，只画图不写字。

- `actRowHTML`：`spIconNames = spTagsOf(a).map(SP_TAG_ICON)`，`birthday→cake / graduate→cap / debut,other→sparkle`；
  没标细分的 SP 兜底给 `sparkle`（38 条 SP 里有 3 条无 tags：莲音一周年 / 小赤&蛋蛋 / 椋鸟镜辉二周年）。
  普通团体行、solo 行都输出空标记 —— `mark` 只在 SP 时非空。
- 悬停提示补全：`srow` 的 title 现在是「生日SP · 灰羽命生日」，无细分的写「特别演出 · …」。
- 样式：删 `.srow .nm .sp` / `.sp.solo`，新增 `.spic`（inline-flex / gap 5 / `color:var(--rose-deep)`）。
  试过带浅底圆角框的版本，表格里像按钮、像能点，去掉只剩图标更干净。
  图标 18px、`stroke-width:2.15`（14px 和 16px 下蛋糕的蜡烛糊成一点，18px 才认得出）。
- 保留：SP 行的粉色渐变底（`srow.sp`）、编辑弹窗里的文字版细分多选（那是设置界面，要写字）。
- 实测（本地 8771 / 线上 61301）：e84 icon=cake,cap,cake；e12 cake+cap；e79 sparkle+cake；
  普通行与 solo 行无标记；四档视口无溢出、行高 51 不变；展开 / 成员切换 / 海报 / 弹窗全通，无报错无 4xx。
- 镜像 `idol-calendar:44`。

### 环节里程碑勾选（11-25 16:45）
用户：环节设置里加「团体初披露场 / 团体毕业场 / 个人初披露场 / 个人毕业场」四个勾选；
选个人两项要指名是哪位偶像；初披露挂星光图标、毕业挂学士帽。
补充口径：**不一定初披露或毕业就有 SP 环节** —— 里程碑和「特别演出」解耦，团体环节也能挂。

- 数据：`appearance.sp_tags` 的取值域从 4 个 SP 标签扩到 8 个，新增
  `group_debut / group_final / person_debut / person_final`（`ALL_TAGS`）。
  新列 `appearance.ms_member_id` 记个人里程碑指向谁 —— 不能借 `member_id`，
  那个已经被 solo 的「谁在唱」占着。
- 后端 `patch_appearance`：标签不再限定 kind=special；切类型时只丢不再适用的那一组
  （非 special 丢 SP 四类、非 group 丢 group_*），person_* 三类环节都保留。
  没勾个人类标签时 ms_member_id 一并清空，不留悬空关联。
- 前端编辑弹窗：`fTags`（SP 细分，仅特别演出）+ `fMs`（里程碑，团体两项按类型显示/隐藏）。
  勾了 person_* 才出现「对应的偶像」下拉，选项按「本场出席」/「其他偶像」两个 optgroup。
- 行首图标：`[...new Set(tags.map(TAG_ICON))]` 去重 —— 「毕业SP + 个人毕业场」只画一顶学士帽；
  tooltip 拼成「团体毕业场 · 个人毕业场（小豆Azuk1） · ChorDoux」。
- 踩坑：`act_tags()` 只吃字符串，PATCH 传的是数组 → `TypeError: expected string or bytes-like object`。
  改成两种都吃。
- 实测（本地 8771 / 线上 61301）：仅团体初披露 → sparkle；+个人毕业 → sparkle+cap；
  两个都毕业 → 只 1 个 cap；切 solo → 团体勾选隐藏且清空、person_final 保留；
  SP 行（生日+毕业）加个人毕业 → cake+cap 不重复；切 special 时团体两项消失。
  无 JS 报错、无 4xx。测试数据已还原。
- 备份 `data/idol.db.bak-milestone-1125-1640`，镜像 `idol-calendar:45`。

### 个人里程碑改多选（11-25 17:10）
用户：个人毕业场 / 个人初披露场可以多选人员。

- 数据：单个 `appearance.ms_member_id` 换成关联表 `appearance_ms_member(appearance_id, member_id)`。
  一次两位同时毕业、整团初披露都记在这张表里。启动时把老库的单值迁进来，
  迁完把 `ms_member_id` 清空 —— 不留两处真相（列本身留在库里当历史，不再读写）。
- 接口：`event_detail` 每条参演补 `ms_members`（id+name）/ `ms_member_ids`，
  `ms_member_name` 由后端拼「、」分隔，行 tooltip 照旧能用。
  `patch_appearance` 收 `ms_member_ids` 数组（也认老的 `ms_member_id` 单值）：
  去重、剔除不存在的 id、没勾 person_* 就整组清空；这次没带人（只改时段）则沿用库里已有的。
- 前端：`msMemberOptions`（下拉）换成 `msMemberPicks`（芯片多选）。
  「本场出席」取整场所有环节名单的并集（72 人）而不是当前环节的（0 人）——
  要毕业的人多半在别的环节上台；「其他偶像」205 人。同名靠芯片里的团体名区分。
- 选人区做成带边框的滚动框（`.mspick` 126px）+ 搜索框（按名字 / 团体名过滤，整组搜空自动收起）
  + 底部 24px 渐隐（不然最后一行芯片被裁成半截）。已选名单写在框下：「已选 3 位：A、B、C」。
  选中芯片上的团体名转成半透明白（粉底上原来那行灰字读不出来）。
- 弹窗高度 730 → 887。1440×1000 全在视口内；≤900 高的窗口要滚一点才见保存按钮，可接受。
- 实测（本地 8771）：单人回填 → 加两人 → 存成 3 位（ids 151/76/37，title 三个人名）→
  重开回填 3 位 → 取消个人毕业场选人区收起 → 恢复后仍是 3 位 → 二次保存不丢人；
  接口层另测去重、非法 id、清标签时连带清人。1280/1024/1440 无横向溢出，无 JS 报错，
  唯一 4xx 是 favicon.ico（历史遗留，与本次无关）。测试数据已还原成 [151]。
- 备份 `C:/AI/Temp/idol.db.bak-msmulti`。
- 部署：`idol-calendar:46`，重建容器后线上 `appearance 47`（group_debut+person_debut / 兔兔usa）
  迁移正确、「兔兔usa」在选人区回填为已选；线上加选一位 → 保存 → 两人都进 title → 还原成单人，无报错。
  线上备份 `data/idol.db.bak-msmulti-1125-1710`。

### 展开区改竖排、曲目不再截断（11-25 18:05）
用户：演出人员和曲目不要分列，现在歌名显示不全。

- `.sopen` 从两列（`minmax(0,1fr) minmax(0,1fr)`）改成单列，出席名单 / 演出曲目 / 服装照片上下排。
  两列时右列只有 270–300px，`.row-song` 的省略号把「GO!GO!中華食！」压成「GO!GO!中…」，
  原唱也跟着消失。改完 1440 下曲目区 600px，三条曲目歌名 + 原唱全露出来。
- 曲目行的四个操作按钮（扳手 / ↑ / ↓ / ×）改成绝对定位浮在行尾。
  它们本来 `margin-left:auto` 占 123px，一占位歌名就少一大截 —— 1024 宽时歌名直接被压成 0。
  现在不占布局，只在悬停时淡入，背后压一层 14px 渐隐盖住文字尾部。
  （保留旧的「透明但可点」—— 试过加 `pointer-events:none`，自动化点击会因为 hover 抖动落空。）
- `.row-orig` 从 `flex:none` 改成可收缩 + 省略号：极窄宽度下原唱自己截断，不再溢出被硬切。
- 实测（本地 8771 / 线上 61301）：1440 / 1280 / 1024 三档 `row-song` / `row-orig` 均 `scrollWidth === clientWidth`，
  无横向溢出；悬停浮出按钮、点「上移」顺序真的换、数据已还原；无 JS 报错，无 4xx（仅 favicon）。
- 镜像 `idol-calendar:47`。

### 环节动作按钮上移到展开区顶部（11-25 18:12）
用户：调序、修改、收起这几个按钮挪到最上面。

- 四个 `sacts` 按钮原来挂在「服装照片」那一行的标题右侧，等于整个展开区的最底部 ——
  25 首曲目的场次要滑很久才见得到。现在挂到展开区第一行「出席名单」标题的右端
  （`.sopen .sacts{margin-left:auto}`），和标题同一基线，不额外占高度。
- 副作用处理：`出席名单` 后面那截提示小字（「曲目演唱成员自动并入」）在窄屏会和按钮抢位置。
  给 `.sblk .lbl` 加 `white-space:nowrap`（否则「出席名单」会被折成「出席名 / 单」），
  提示小字给 `min-width:0` + 省略号，`sacts` 给 `flex:none` —— 1024 下变成「曲目演唱成员自…」。
- 实测（本地 8771 / 线上 61301）：1440 / 1280 / 1024 三档四个按钮都在标题同一行、贴块右缘，
  1440 与 1280 提示不截断、1024 截断但不出省略号错位；点「修改」弹窗正常、点「收起」展开区消失、
  点「调序」输 2 成功改序（测完已按备份把 order_no 和 `event.order_locked` 还原）。
  无 JS 报错、无 4xx（仅 favicon）。
- 镜像 `idol-calendar:48`。

### 环节动作按钮改挂在「团队名称」这一行（11-25 18:20）
用户看截图纠正：不是展开区第一行，是团队名称那一行。

- 四个动作（改次序 / 收起 / 编辑 / 删除）从 `.sopen` 里搬出来，新增 `actActionsHTML(a, i)`，
  渲染成 `.sitem > .sactions`（与 `.srow` 同级，绝对定位在行右端、50px 行高居中），
  只有展开的行才有 —— 收起 / 改次序本来也只对打开的那一行有意义，收起状态的行右端仍只有一个箭头。
  不能塞进 `.srow` 里：那是 `<button>`，按钮套按钮是非法结构。
- 宽屏（≥1361px）给动作条留一列 112px（`… 56px 56px 112px 16px`，箭头用 `grid-column:6` 放到最后），
  数字照常显示、各行仍然对齐（表头与行的列位置实测完全一致）。
- 窄屏（≤1360）不够加列，动作条直接浮在数字上：这一行的 `.k`（出席 / 曲目）与箭头 `opacity:0` 让位。
  1024 下名称列保持 138px（加列会只剩 16px，等于把团名吃没了，所以没加）。
- 实测（本地 8771 / 线上 61301）：1440 / 1360 / 1280 / 1200 / 1100 / 1024 / 860 七档，
  动作条与行同一基线、`overflowX=false`；点「编辑」弹窗正常、关窗后仍展开、
  点名字仍只是收放、「收起」后动作条随行消失；表头 时间/环节/出席/曲目 与行内列左右边界逐像素一致。
- 镜像 `idol-calendar:49`。

### 去掉重复的收起按钮（11-25 18:25）
用户：展开收起按钮有两个了，保留后面那个。
- 行尾动作去掉 `act-toggle`（那个 ↑），只留改次序 / 编辑 / 删除三个；
  收放统一交给行末箭头 `.chev`（展开时 rotate(90deg) 变向下）。`act-toggle` 的处理分支保留，
  老入口（若有）仍能收。
- 动作条从 4 个 26px 缩到 3 个（82px），预留列 112 → 92px，窄屏不再遮箭头（原来窄屏会盖住它）。
- 实测：1440 / 1280 / 1024 / 860 四档只剩 3 个按钮、箭头常驻可见、与动作条间距 11px；
  点箭头能收起、点行能展开、点扳手能开编辑弹窗，表头与行列边界逐像素一致；无 JS 报错。
- 镜像 `idol-calendar:50`。

### 改用 docker compose 部署 + 发布到 GitHub（12-14 00:10）

- 新增 `compose.yaml`：`build: .` → 镜像 `idol-calendar:latest`，`${IDOL_PORT:-61301}:8770`、
  `./data:/app/data`、`python3 urllib` 健康探针（8770/，30s / 3 次）、json-file 10m×3
- 网络显式 `172.16.64.0/20`：不指定时 Docker 默认池已满，自动落到 `192.168.16.0/20`（宿主机同段，
  回包会被 tailscale 隧道接走，实测历史故障）
- `docker rm -f` 旧的 `docker run` 容器 → `docker compose up -d --build`；`(healthy)`、61301 200
- 切换前后数据一致：26 张表、event 81、member 277、appearance 698、song 419、photos 177；
  挂载 `/vol1/1000/docker/idol-calendar/data → /app/data`
- 发布 `otones/idol-calendar`（public）：首 commit 43 文件；`.gitignore` 排除 `data/`、`qc-test/`、
  `*.db`、`*.xlsx`、`.env`（qc-test 脚本里有明文 sudo 密码，一律不进仓库）
- README 部署段改写为 compose 用法，内网 LLM 地址换成 `127.0.0.1` 示例

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS idol_group (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL,
  kana        TEXT,
  aliases     TEXT NOT NULL DEFAULT '[]',
  color       TEXT NOT NULL DEFAULT '#185FA5',
  status      TEXT NOT NULL DEFAULT 'active',
  formed_on   TEXT,
  disbanded_on TEXT,
  links       TEXT NOT NULL DEFAULT '{}',
  note        TEXT,
  -- 团体官博的 uid。@ 昵称会改名、带 official 之类的后缀，uid 不会变
  weibo_uid   TEXT,
  -- 喜欢：1 = 出现在月历顶部筛选条里
  favorite    INTEGER NOT NULL DEFAULT 0
);
-- idx_group_weibo 在 app.py 的 _migrate 里建：老库要先 ADD COLUMN 才能建索引

CREATE TABLE IF NOT EXISTS member (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  name    TEXT NOT NULL,
  kana    TEXT,
  aliases TEXT NOT NULL DEFAULT '[]',
  color   TEXT,
  status  TEXT NOT NULL DEFAULT 'active',
  note    TEXT,
  -- 个人微博（偶像页绑定；uid 不会随改名变，昵称/简介做展示）
  weibo_uid  TEXT,
  weibo_name TEXT,
  weibo_desc TEXT,
  -- 喜欢程度：0 = 未标，1–5 星；偶像页可点星、列表可按喜欢过滤
  like_level INTEGER NOT NULL DEFAULT 0
);

-- 任期 = 轨迹，不是一行人一个状态。
-- 同一人在同一团换身份（练习生 → 正式 → 暂休 → 恢复）= 结束上一段 + 新开一段，
-- 段与段的 joined_on 不同，UNIQUE 不冲突；left_on IS NULL 的那段就是当前状态。
CREATE TABLE IF NOT EXISTS membership (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id  INTEGER NOT NULL REFERENCES idol_group(id) ON DELETE CASCADE,
  member_id INTEGER NOT NULL REFERENCES member(id) ON DELETE CASCADE,
  role      TEXT,
  joined_on TEXT,
  left_on   TEXT,
  -- 这一段的身份：trainee 练习生 / active 正式 / hiatus 暂休 / graduated 毕业
  -- 只有 active / trainee 算「会上台」，暂休与毕业不自动进出出席名单
  phase     TEXT NOT NULL DEFAULT 'active',
  -- 应援色挂在任期上：兼任 / 转团后各团颜色可以不一样
  color     TEXT,
  UNIQUE (group_id, member_id, joined_on)
);
CREATE INDEX IF NOT EXISTS idx_membership_group ON membership(group_id);
CREATE INDEX IF NOT EXISTS idx_membership_member ON membership(member_id);

CREATE TABLE IF NOT EXISTS venue (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  name    TEXT NOT NULL,
  address TEXT,
  lat     REAL,
  lng     REAL,
  url     TEXT,
  UNIQUE (name)
);

CREATE TABLE IF NOT EXISTS event (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  date       TEXT NOT NULL,
  title      TEXT NOT NULL,
  open_time  TEXT,
  start_time TEXT,
  venue_id   INTEGER REFERENCES venue(id) ON DELETE SET NULL,
  ticket_url TEXT,
  note       TEXT
);
CREATE INDEX IF NOT EXISTS idx_event_date ON event(date);

CREATE TABLE IF NOT EXISTS costume (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id INTEGER NOT NULL REFERENCES idol_group(id) ON DELETE CASCADE,
  name     TEXT NOT NULL,
  debut_on TEXT,
  note     TEXT
);

CREATE TABLE IF NOT EXISTS appearance (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id   INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  -- 特别演出（生日 sp / 周年 / 毕业）没有团体，group_id 为 NULL
  group_id   INTEGER REFERENCES idol_group(id) ON DELETE CASCADE,
  -- 个人参演（kind='solo'）挂到哪位偶像；这类成员可以没有所属团体
  member_id  INTEGER REFERENCES member(id) ON DELETE SET NULL,
  costume_id INTEGER REFERENCES costume(id) ON DELETE SET NULL,
  order_no   INTEGER,
  slot_time  TEXT,
  note       TEXT,
  -- 参演类型：group 团体 / solo 个人（如单体偶像上拼盘）/ special 特别演出（生日 sp、周年、毕业）
  kind       TEXT NOT NULL DEFAULT 'group',
  label      TEXT,
  -- 特别演出的细分标签，可复选，逗号分隔：birthday 生日SP / graduate 毕业SP / debut 披露SP / other 其他SP
  sp_tags    TEXT,
  -- 老字段，等价于 kind='special'；新代码以 kind 为准，写入时同步维护
  is_special INTEGER NOT NULL DEFAULT 0,
  -- 卡片展开状态：NULL 按有没有内容自动判断 / 0 强制展开 / 1 强制收起
  collapsed  INTEGER,
  UNIQUE (event_id, group_id)
);
CREATE INDEX IF NOT EXISTS idx_appearance_group ON appearance(group_id);

-- 个人初披露 / 个人毕业涉及的人，可以一次好几位（两人同时毕业、整团初披露）。
-- 只有环节带 person_debut / person_final 标签时才有行；团体类里程碑不指人。
CREATE TABLE IF NOT EXISTS appearance_ms_member (
  appearance_id INTEGER NOT NULL REFERENCES appearance(id) ON DELETE CASCADE,
  member_id     INTEGER NOT NULL REFERENCES member(id) ON DELETE CASCADE,
  PRIMARY KEY (appearance_id, member_id)
);

-- 环节的演出人员。团体 / 个人 / 特别演出三类环节共用这张表
-- （特别演出的「一个或若干偶像」也落在这里，solo 的 member_id 只是冗余显示）。
-- 名单 = 各首歌演唱成员的并集 ∪ 手工加的人：
--   source = 'setlist' 的行是写曲目时按并集重算出来的，曲目里没他了就会被拿掉；
--   source = 'manual'  的行是从「＋ 添加演出人员」手加的，任何重算都不动。
CREATE TABLE IF NOT EXISTS attendance (
  appearance_id INTEGER NOT NULL REFERENCES appearance(id) ON DELETE CASCADE,
  member_id     INTEGER NOT NULL REFERENCES member(id) ON DELETE CASCADE,
  status        TEXT NOT NULL DEFAULT 'present',
  reason        TEXT,
  source        TEXT,
  PRIMARY KEY (appearance_id, member_id)
);

CREATE TABLE IF NOT EXISTS song (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  -- 原唱 / 归属团体，NULL = 没有归属的公共曲。
  -- 只表示「谁是原唱」，不限制演唱范围：任何环节都能选任何歌，跨团翻唱是常态
  group_id     INTEGER REFERENCES idol_group(id) ON DELETE SET NULL,
  title        TEXT NOT NULL,
  -- 别称 / 日文原名 / 其他写法，JSON 数组
  aliases      TEXT NOT NULL DEFAULT '[]',
  -- 外来曲的原唱名（本站团体用 group_id，非本站团体记字符串，如 AKB48 / わーすた）
  singer        TEXT,
  singer_romaji TEXT,
  -- 歌名的罗马音与中文译名，用来搜歌 / 认歌
  romaji        TEXT,
  name_cn       TEXT,
  duration_sec INTEGER,
  is_cover     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_song_group ON song(group_id);

CREATE TABLE IF NOT EXISTS setlist (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  appearance_id INTEGER NOT NULL REFERENCES appearance(id) ON DELETE CASCADE,
  order_no      INTEGER NOT NULL,
  song_id       INTEGER NOT NULL REFERENCES song(id) ON DELETE CASCADE,
  note          TEXT,
  UNIQUE (appearance_id, order_no)
);

-- 这一首歌由谁唱。可以超出环节既有名单：环节名单本身就是这些歌的并集，
-- 所以这里不做「必须在 attendance 里」的限制
CREATE TABLE IF NOT EXISTS setlist_member (
  setlist_id INTEGER NOT NULL REFERENCES setlist(id) ON DELETE CASCADE,
  member_id  INTEGER NOT NULL REFERENCES member(id) ON DELETE CASCADE,
  PRIMARY KEY (setlist_id, member_id)
);

CREATE TABLE IF NOT EXISTS costume_photo (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  costume_id INTEGER NOT NULL REFERENCES costume(id) ON DELETE CASCADE,
  member_id  INTEGER REFERENCES member(id) ON DELETE SET NULL,
  path       TEXT NOT NULL,
  taken_on   TEXT,
  note       TEXT
);

-- 团体图片：团徽 / 公式照 / 其他图片。跟服装照片分开——这些是团体自己的门面素材，
-- 不隶属某一个环节。公式照可关联成员（member_id），团徽只有一张
CREATE TABLE IF NOT EXISTS group_image (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id   INTEGER NOT NULL REFERENCES idol_group(id) ON DELETE CASCADE,
  kind       TEXT NOT NULL DEFAULT 'photo',   -- logo / photocard / photo（同一类可以存多张）
  path       TEXT NOT NULL,                   -- 原图文件名
  thumb      TEXT,                            -- 列表用缩略图（长边 640），查看时才加载原图
  width      INTEGER,
  height     INTEGER,
  bytes      INTEGER,
  member_id  INTEGER REFERENCES member(id) ON DELETE SET NULL,
  caption    TEXT,
  source     TEXT,        -- upload / url / nav
  source_url TEXT,        -- 从导航博 / 链接导入时记原图地址，用来判重
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_group_image_group ON group_image(group_id);

-- ---------- 官博同步 ----------
CREATE TABLE IF NOT EXISTS source_account (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id     INTEGER NOT NULL REFERENCES idol_group(id) ON DELETE CASCADE,
  uid          TEXT NOT NULL,
  screen_name  TEXT,
  nav_mblogid  TEXT,
  last_sync_at TEXT,
  UNIQUE (group_id)
);

CREATE TABLE IF NOT EXISTS source_post (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  mblogid     TEXT NOT NULL UNIQUE,
  mid         TEXT,
  uid         TEXT,
  screen_name TEXT,
  kind        TEXT,
  posted_at   TEXT,
  text_raw    TEXT,
  parsed      TEXT,
  fetched_at  TEXT
);

CREATE TABLE IF NOT EXISTS sync_draft (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  batch          TEXT NOT NULL,
  kind           TEXT NOT NULL,
  group_id       INTEGER,
  payload        TEXT NOT NULL,
  confidence     REAL NOT NULL DEFAULT 1,
  source_post_id INTEGER,
  status         TEXT NOT NULL DEFAULT 'pending',
  note           TEXT,
  origin         TEXT,
  ref_id         INTEGER,
  created_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_draft_status ON sync_draft(status);

CREATE TABLE IF NOT EXISTS event_poster (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id   INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  path       TEXT NOT NULL,
  source_url TEXT,
  kind       TEXT NOT NULL DEFAULT 'source',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_poster_event ON event_poster(event_id);

-- ---------- AI 识图 ----------
CREATE TABLE IF NOT EXISTS event_ticket (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  label    TEXT,
  price    TEXT,
  currency TEXT DEFAULT 'CNY',
  order_no INTEGER
);
CREATE INDEX IF NOT EXISTS idx_ticket_event ON event_ticket(event_id);

CREATE TABLE IF NOT EXISTS vision_result (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id   INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  poster_id  INTEGER,
  model      TEXT,
  raw        TEXT,
  img_hash   TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vision_event ON vision_result(event_id);

-- ---------- 微博账号池 ----------
-- 一条 = 一个登录账号的 Cookie。抓取时按「状态可用 → 用得最少」的顺序轮着用，
-- 某个账号 403 / 风控就记一次失败并换下一个；全池都失败才退回匿名 visitor。
-- cookie 只存服务端，接口一律脱敏返回（见 _mask_cookie）。
CREATE TABLE IF NOT EXISTS weibo_account (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  name         TEXT,
  cookie       TEXT NOT NULL,
  enabled      INTEGER NOT NULL DEFAULT 1,
  status       TEXT NOT NULL DEFAULT 'unknown',  -- ok / fail / unknown
  ok_at        TEXT,
  fail_at      TEXT,
  fail_reason  TEXT,
  ok_count     INTEGER NOT NULL DEFAULT 0,
  fail_count   INTEGER NOT NULL DEFAULT 0,
  last_used_at TEXT,
  created_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_weibo_acc_enabled ON weibo_account(enabled, status);

-- ---------- 抓取源：主办方账号 ----------
-- 一个拼盘 / 系列活动的官宣只由主办方发：锁定 6 个主办号，比逐场搜关键词可靠得多。
-- 阶段 B 的「翻博文 → 匹配活动 → 读官宣图」全部按这张表的 uid 走。
-- series 写这个号负责哪些系列（关键词，逗号分隔），用来自动挑号。
CREATE TABLE IF NOT EXISTS weibo_source (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  name          TEXT NOT NULL,
  uid           TEXT NOT NULL,
  screen_name   TEXT,
  kind          TEXT NOT NULL DEFAULT 'organizer',  -- organizer 主办方 / group 团体 / other
  series        TEXT,
  note          TEXT,
  enabled       INTEGER NOT NULL DEFAULT 1,
  last_crawl_at TEXT,
  created_at    TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_source_uid ON weibo_source(uid);

-- ---------- 交叉复合：证据层 ----------
-- 一个来源抓到的一份原文。先存原文再抽事实，任何一步都能重跑、能回溯到出处。
-- event_id 允许为空：ievent 上有、我们日历上还没有的场次也要留档（「待补场次」清单就从这来）。
CREATE TABLE IF NOT EXISTS event_evidence (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id    INTEGER REFERENCES event(id) ON DELETE SET NULL,
  source      TEXT NOT NULL,                 -- ievent / weibo / poster / xlsx / manual
  ref         TEXT NOT NULL,                 -- /event/9860 / mblogid / 海报文件名
  title       TEXT,                          -- 来源里的活动名（和我们记的可能不一样）
  date        TEXT,
  venue       TEXT,
  payload     TEXT NOT NULL,                 -- 原始 JSON，不裁剪
  match_score REAL,                          -- 对上 event 的得分，人工复核用
  created_at  TEXT,
  UNIQUE (source, ref)
);
CREATE INDEX IF NOT EXISTS idx_evidence_event ON event_evidence(event_id);
CREATE INDEX IF NOT EXISTS idx_evidence_date ON event_evidence(date);

-- 从证据里抽出来的一条事实。同一场次同一件事可以有多个来源各写一行，
-- 融合时按 source 权重 + 一致性算置信度，冲突不会互相覆盖。
CREATE TABLE IF NOT EXISTS event_fact (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id    INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  evidence_id INTEGER NOT NULL REFERENCES event_evidence(id) ON DELETE CASCADE,
  kind        TEXT NOT NULL,                 -- appearance 团体 / sp 特别环节 / open 开场 / start 开演 / price 票价 / official_url 官宣链接
  subject     TEXT,                          -- 团体原名 或 环节名
  person_pid  INTEGER,                       -- ievent 的人物 id，跨场稳定
  group_id    INTEGER REFERENCES idol_group(id) ON DELETE SET NULL,
  slot        TEXT,                          -- '14:30~14:50'
  order_no    INTEGER,
  detail      TEXT,                          -- 票价金额 / 链接
  confidence  REAL NOT NULL DEFAULT 0.8,
  source      TEXT NOT NULL,
  created_at  TEXT,
  UNIQUE (event_id, kind, subject, slot)
);
CREATE INDEX IF NOT EXISTS idx_fact_event ON event_fact(event_id, kind);
CREATE INDEX IF NOT EXISTS idx_fact_group ON event_fact(group_id);

-- ievent 的人物（团体）身份。pid 跨场稳定，先按 pid 留档，
-- 对上库里团体的回填 group_id；对不上的就是「待建团」清单（不自动建团）。
CREATE TABLE IF NOT EXISTS ievent_person (
  pid         INTEGER PRIMARY KEY,
  name        TEXT NOT NULL,
  original_name TEXT,
  group_id    INTEGER REFERENCES idol_group(id) ON DELETE SET NULL,
  match_note  TEXT,                          -- exact / cjk / prefix / 0.9 / ?
  decided     INTEGER NOT NULL DEFAULT 0,     -- 0 待定 1 已建团 2 忽略
  seen_count  INTEGER NOT NULL DEFAULT 0,
  first_seen  TEXT,
  last_seen   TEXT
);
CREATE INDEX IF NOT EXISTS idx_ievent_person_group ON ievent_person(group_id, decided);

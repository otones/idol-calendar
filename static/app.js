const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
const MONTH_EN = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];
const mmdd = (iso) => `${iso.slice(5, 7)}.${iso.slice(8, 10)}`;
// 参演类型：group 团体 / solo 个人 / special 特别演出（生日 sp 之类）
const actKind = (a) => a?.kind || (a?.is_special ? 'special' : a?.group_id ? 'group' : 'solo');
const KIND_NAME = { group: '团体', solo: '个人', special: '特别演出' };
// 环节的人员区标题：团体叫出席名单，个人 / 特别演出叫演出人员（它们没有「在团」这层含义）
const rosterLabel = (a) => (actKind(a) === 'group' ? '出席名单' : '演出人员');
// 一首歌的演唱成员：空 = 没单独填，按环节全员算（历史上空着没填的歌不会被并集重算踢掉人）
const songMids = (s, a) => ((s.members || []).length
  ? s.members.map(m => m.member_id)
  : (a.attendance || []).map(m => m.member_id));
// 状态码 → 中文（库里存英文码，界面一律显示中文）
const GROUP_STATUS = { active: '现役', hiatus: '活动休止', disbanded: '已解散' };
const MEMBER_STATUS = { active: '现役', graduated: '已毕业', hiatus: '活动休止', trainee: '研修生' };
const gstat = (s) => GROUP_STATUS[s] || s || '';
const mstat = (s) => MEMBER_STATUS[s] || s || '';
// 特别演出细分标签，可复选；other = 明确归不进上面几类
const SP_TAGS = ['birthday', 'graduate', 'debut', 'other'];
// 里程碑：这个环节卡在团体 / 个人的哪一步。不限类型 —— 团体首演、解散前最后一场
// 都挂在普通团体环节上，个人初披露也常常只是拼盘里的一段，并不另开 SP。
const GROUP_MS = ['group_debut', 'group_final'];
const PERSON_MS = ['person_debut', 'person_final'];
const SP_TAG_NAME = {
  birthday: '生日SP', graduate: '毕业SP', debut: '披露SP', other: '其他SP',
  group_debut: '团体初披露场', group_final: '团体毕业场',
  person_debut: '个人初披露场', person_final: '个人毕业场',
};
// 卡片上只画图标，中文名进 title：一场两三个标签时能省下大半行宽
const SP_TAG_ICON = {
  birthday: 'cake', graduate: 'cap', debut: 'sparkle', other: 'sparkle',
  group_debut: 'sparkle', group_final: 'cap', person_debut: 'sparkle', person_final: 'cap',
};
const spTagsOf = (a) => (a?.sp_tags || []).filter(t => SP_TAG_NAME[t]);
// 复选胶囊：勾中「其他SP」时把具体类目自动取消，反之亦然（两者互斥，避免自相矛盾）
const spTagPicks = (sel = []) => `<div class="pick tags" id="spTags">${SP_TAGS.map(t =>
  `<label><input type="checkbox" value="${t}" ${sel.includes(t) ? 'checked' : ''}>${SP_TAG_NAME[t]}</label>`).join('')}</div>`;
// 里程碑复选：团体类只在团体环节出现（data-grp=g），个人类任何环节都能勾（data-grp=p）
const msTagPicks = (sel = []) => `<div class="pick tags" id="msTags">${[...GROUP_MS, ...PERSON_MS].map(t =>
  `<label data-grp="${t.startsWith('group_') ? 'g' : 'p'}"><input type="checkbox" value="${t}" ${sel.includes(t) ? 'checked' : ''}>${SP_TAG_NAME[t]}</label>`).join('')}</div>`;
function bindSpTagPicks(box) {
  if (!box) return;
  box.addEventListener('change', e => {
    const el = e.target;
    if (!el.checked) return;
    // 勾「其他SP」清掉具体类目，勾具体类目清掉「其他SP」；具体类目之间可以叠加
    $$('input', box).forEach(x => {
      if (x !== el && (el.value === 'other' || x.value === 'other')) x.checked = false;
    });
  });
}
const pickedSpTags = (box) => (box ? $$('input:checked', box).map(x => x.value) : []);

const S = {
  month: new Date(),
  data: { groups: [], members: [], memberships: [], venues: [], songs: [], costumes: [] },
  ahead: [],
  filter: null,
  view: 'calendar',
  detail: null,
  gid: null,
  gfav: true,       // 团体列表默认只看喜欢
  iid: null,
  ifav: true,       // 偶像列表默认只看喜欢的
  sq: '',           // 歌曲库搜索词
  sartist: null,    // 歌曲库按原唱筛选
  // —— 演出详情（整页版）——
  detailMode: false,  // 现在是不是「月历条 + 详情整页」
  detailBack: null,   // 从哪个 tab 点进来的，关掉详情后回去
  open: new Set(),    // 展开着的环节序号
  tab: 'prog',        // 详情里的 tab：prog 环节 / who 名单 / info 资料
  pAll: false,        // 海报是否展开成全部
  pickedDate: null,   // 月历条上选中的那天
  miniEvents: [],     // 月历条那一屏的场次
  miniStart: null,    // 月历条 42 格的第一天
};

async function api(path, opt = {}) {
  const init = { method: opt.method || 'GET', headers: {} };
  if (opt.body instanceof FormData) init.body = opt.body;
  else if (opt.body) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opt.body); }
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = res.status;
    try { msg = (await res.json()).detail || msg; } catch { }
    toast('操作失败：' + msg);
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(msg, ms = 2200) {
  const el = $('#toast');
  el.textContent = msg; el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.hidden = true, ms);
}

function hideToast() {
  clearTimeout(toastTimer);
  $('#toast').hidden = true;
}

async function refresh() {
  S.data = await api('/api/bootstrap');
  const from = new Date();
  const to = new Date(from); to.setDate(to.getDate() + 120);
  S.ahead = await api(`/api/calendar?start=${ymd(from)}&end=${ymd(to)}`);
  renderFilter();
  if (S.view === 'calendar') renderCalendar();
  else if (S.view === 'idols') renderIdols();
  else if (S.view === 'songs') renderSongs();
  else if (S.view === 'settings') renderSettings();
  else renderGroups();
}

/* ---------------- 顶栏 ---------------- */

function renderFilter() {
  const bar = $('#filterBar');
  // 只展示喜欢过的团体；一个都没有就整条隐藏，别占版面
  const favs = S.data.groups.filter(g => g.favorite);
  if (!favs.length) { bar.innerHTML = ''; bar.hidden = true; S.filter = null; return; }
  bar.hidden = false;
  if (S.filter && !favs.some(g => g.id === S.filter)) S.filter = null;
  bar.innerHTML = `<button class="fchip ${S.filter ? '' : 'on'}" data-g="0">全部</button>` +
    favs.map(g =>
    `<button class="fchip ${S.filter === g.id ? 'on' : ''}" data-g="${g.id}" style="--c:${g.color}">
       <span class="dot" style="background:${g.color}"></span>${esc(g.name)}</button>`).join('');
}

$('#filterBar').addEventListener('click', e => {
  const b = e.target.closest('[data-g]');
  if (!b) return;
  const v = Number(b.dataset.g) || null;
  S.filter = S.filter === v ? null : v;
  renderFilter(); renderCalendar();
});

function switchView(view) {
  // 从详情页切到别的 tab：详情跟着关掉，别留一份看不见的 #/e/12 在地址栏
  if (view !== 'calendar' && S.detailMode) { S.detailBack = null; closeEvent({ silent: true }); }
  S.view = view;
  $$('.tab').forEach(x => x.classList.toggle('active', x.dataset.view === view));
  $('#calendarView').hidden = view !== 'calendar';
  $('#groupsView').hidden = view !== 'groups';
  $('#idolsView').hidden = view !== 'idols';
  $('#songsView').hidden = view !== 'songs';
  $('#settingsView').hidden = view !== 'settings';
  $('#newGroupBtn').hidden = view !== 'groups';
  $('#newIdolBtn').hidden = view !== 'idols';
  $('#newEventBtn').hidden = view === 'settings';
  if (view === 'calendar') { renderFilter(); renderCalendar(); }
  else if (view === 'groups') renderGroups();
  else if (view === 'songs') renderSongs();
  else if (view === 'settings') renderSettings();
  else renderIdols();
}

$$('.tab').forEach(t => t.addEventListener('click', () => {
  // 已经在详情页时再点「日历」＝退回整宽月历，跟浏览器后退一个意思
  if (t.dataset.view === 'calendar' && S.detailMode) return closeEvent();
  switchView(t.dataset.view);
}));

$('#prevMonth').onclick = () => { S.month.setMonth(S.month.getMonth() - 1); renderCalendar(); };
$('#nextMonth').onclick = () => { S.month.setMonth(S.month.getMonth() + 1); renderCalendar(); };
$('#todayBtn').onclick = () => { S.month = new Date(); renderCalendar(); };

/* ---------------- 下一场 ---------------- */

function renderNextCard() {
  const box = $('#nextCard');
  const today = ymd(new Date());
  const ev = S.ahead.find(e => e.date >= today);
  if (!ev) { box.hidden = true; return; }
  box.hidden = false;
  const dt = new Date(ev.date + 'T00:00:00');
  const days = Math.round((dt - new Date(today + 'T00:00:00')) / 86400000);
  const when = days === 0 ? '今天' : days === 1 ? '明天' : days === 2 ? '后天' : `${days} 天后`;
  const time = ev.start_time || ev.open_time || '';
  box.innerHTML = `
    <div class="nc-txt">
      <span class="nc-k">下一场 · ${when}${time ? ' ' + esc(time) : ''}</span>
      <b class="nc-t">${esc(ev.title)}</b>
      <span class="nc-v">${esc(ev.venue || '会场待定')}</span>
    </div>
    <div class="nc-date"><b>${String(dt.getDate()).padStart(2, '0')}</b><i>${MONTH_EN[dt.getMonth()]}</i></div>`;
  box.onclick = () => openEvent(ev.id);
}

/* ---------------- 日历 ---------------- */

async function renderCalendar() {
  const y = S.month.getFullYear(), m = S.month.getMonth();
  $('#monthYear').textContent = y;
  $('#monthLabel').textContent = m + 1;
  const first = new Date(y, m, 1);
  const start = new Date(first);
  start.setDate(1 - ((first.getDay() + 6) % 7));
  const end = new Date(start); end.setDate(start.getDate() + 41);
  const q = new URLSearchParams({ start: ymd(start), end: ymd(end) });
  if (S.filter) q.set('group_id', S.filter);
  const events = await api('/api/calendar?' + q);

  const shows = events.length;
  const acts = events.reduce((n, e) => n + e.groups.length, 0);
  const teams = new Set(events.flatMap(e => e.groups.map(g => g.id))).size;
  $('#monthSub').textContent = shows
    ? `${shows} 场演出 · ${acts} 次参演 · ${teams} 个团体`
    : '本月暂无演出安排';

  const byDate = {};
  events.forEach(e => (byDate[e.date] ||= []).push(e));
  const today = ymd(new Date());
  const grid = $('#calGrid');
  grid.innerHTML = '';
  for (let i = 0; i < 42; i++) {
    const d = new Date(start); d.setDate(start.getDate() + i);
    const key = ymd(d);
    const out = d.getMonth() !== m;
    const isToday = key === today;
    const list = byDate[key] || [];
    const cell = document.createElement('div');
    cell.className = 'day' + (out ? ' is-out' : '') + (isToday ? ' is-today' : '');
    cell.innerHTML = `<div class="dayhead"><span class="daynum">${d.getDate()}</span>${
      isToday ? '<span class="todaypill">今天</span>' : ''}</div>
      <div class="day-events">${list.slice(0, 3).map(e => {
        const bars = e.groups.length
          ? e.groups.slice(0, 4).map(g => `<i style="background:${g.color}"></i>`).join('')
          : '<i style="background:#D8C6CE"></i>';
        const t = e.open_time || e.start_time || '';
        return `<button class="ev" data-ev="${e.id}" style="--c:${e.groups[0]?.color || '#C9B9C1'}">
          <span class="ev-bar">${bars}</span>
          <span class="ev-body">
            ${t ? `<span class="ev-time">${esc(t)}</span>` : ''}
            <span class="ev-title">${esc(e.title)}</span>
          </span>
        </button>`;
      }).join('')}
      ${list.length > 3 ? `<span class="more">还有 ${list.length - 3} 场</span>` : ''}</div>`;
    // 邻月的格子也照常能点：点开那场活动，月历条会自动翻到它所在的月份
    cell.addEventListener('click', ev => {
      const b = ev.target.closest('[data-ev]');
      if (b) openEvent(Number(b.dataset.ev));
    });
    grid.appendChild(cell);
  }
  renderNextCard();
}

/* ---------------- 演出详情 ---------------- */

/* 出席名单的排列口径：本团老成员 → 新成员 → 练习生 → 飞行成员，缺席一律沉底。
   老 / 新按加入日期推：日期早的在前，没填日期的排在已知日期之后。
   飞行 = 在本团一段任期都没有（外团客串、临时支援），名字前面挂飞机图标。 */
function sortAttendance(a) {
  if (!a.attendance || !a.attendance.length) return;
  if (!a.group_id) {
    // 个人 / 特别演出没有「在团」这层，只把缺席沉底
    a.attendance.sort((x, y) => (x.status === y.status ? 0 : x.status === 'present' ? -1 : 1));
    return;
  }
  const date = (S.detail && S.detail.date) || '';
  const byMember = new Map();
  (S.data.memberships || []).forEach(x => {
    if (x.group_id !== a.group_id) return;
    if (!byMember.has(x.member_id)) byMember.set(x.member_id, []);
    byMember.get(x.member_id).push(x);
  });
  const rank = new Map();
  a.attendance.forEach(m => {
    const ships = byMember.get(m.member_id) || [];
    if (!ships.length) return rank.set(m.member_id, { g: 2, d: '', guest: true });
    // 覆盖演出日期的任期优先；都不覆盖就取最近开始的一段
    const hit = ships.find(x => (!x.left_on || x.left_on >= date) && (!x.joined_on || x.joined_on <= date))
      || ships.slice().sort((p, q) => String(q.joined_on || '').localeCompare(String(p.joined_on || '')))[0];
    rank.set(m.member_id, {
      // phase 和 role 都认：早期数据里 role 写了练习生但 phase 还是 active
      g: (hit.phase === 'trainee' || hit.role === '练习生') ? 1 : 0,
      d: hit.joined_on || '9999-99-99',
      guest: false,
    });
  });
  a.attendance.sort((x, y) => {
    if (x.status !== y.status) return x.status === 'present' ? -1 : 1;
    const kx = rank.get(x.member_id), ky = rank.get(y.member_id);
    if (kx.g !== ky.g) return kx.g - ky.g;
    if (kx.d !== ky.d) return kx.d < ky.d ? -1 : 1;
    return x.member_id - y.member_id;
  });
  a.attendance.forEach(m => { m.guest = !!rank.get(m.member_id).guest; });
}

/* ---------------- 月历条（详情左侧） ---------------- */

/* 拉月历条那一屏（6 周 42 格）的场次。换月只重画月历条，详情不动。 */
async function loadMini() {
  const y = S.month.getFullYear(), m = S.month.getMonth();
  const first = new Date(y, m, 1);
  const start = new Date(first);
  start.setDate(1 - ((first.getDay() + 6) % 7));
  const end = new Date(start); end.setDate(start.getDate() + 41);
  const q = new URLSearchParams({ start: ymd(start), end: ymd(end) });
  if (S.filter) q.set('group_id', S.filter);
  S.miniStart = start;
  S.miniEvents = await api('/api/calendar?' + q);
  renderMini();
}

/* 一格放不下标题，就只放团体色点：有几天有活动一眼看得出来 */
function renderMini() {
  if (!S.detailMode) return;
  const y = S.month.getFullYear(), m = S.month.getMonth();
  const start = S.miniStart || new Date(y, m, 1);
  $('#miniYear').textContent = y;
  $('#miniMonth').textContent = m + 1;
  const byDate = {};
  (S.miniEvents || []).forEach(e => (byDate[e.date] ||= []).push(e));
  const today = ymd(new Date());
  let html = '';
  for (let i = 0; i < 42; i++) {
    const d = new Date(start); d.setDate(start.getDate() + i);
    const key = ymd(d);
    const dots = (byDate[key] || []).slice(0, 3)
      .map(e => `<i style="background:${e.groups?.[0]?.color || '#C9B9C1'}"></i>`).join('');
    html += `<button class="mcell${d.getMonth() !== m ? ' out' : ''}${key === today ? ' today' : ''}${key === S.pickedDate ? ' on' : ''}"
      data-d="${key}" title="${esc((byDate[key] || []).map(e => e.title).join(' / '))}">
      <span class="d">${d.getDate()}</span><span class="mdots">${dots}</span></button>`;
  }
  $('#miniGrid').innerHTML = html;
  $$('#miniGrid .mcell').forEach(b => b.onclick = () => {
    S.pickedDate = b.dataset.d;
    $$('#miniGrid .mcell').forEach(x => x.classList.toggle('on', x === b));
    renderMiniDay();
  });
  const inMonth = (S.miniEvents || []).filter(e => new Date(e.date + 'T00:00:00').getMonth() === m);
  const acts = inMonth.reduce((n, e) => n + (e.groups?.length || 0), 0);
  $('#miniFoot').innerHTML = `<span>本月 <b>${inMonth.length}</b> 场 · <b>${acts}</b> 次参演</span>`;
  renderMiniDay();
}

function renderMiniDay() {
  const box = $('#miniDay');
  if (!S.pickedDate) { box.innerHTML = ''; return; }
  const dt = new Date(S.pickedDate + 'T00:00:00');
  const list = (S.miniEvents || []).filter(e => e.date === S.pickedDate);
  box.innerHTML = `<div class="mdl-head"><b>${dt.getMonth() + 1}月${dt.getDate()}日</b> · ${WEEK[dt.getDay()]}
      <span>${list.length} 场</span></div>` +
    (list.map(e => `<button class="mdl-item${S.detail && e.id === S.detail.id ? ' on' : ''}" data-ev="${e.id}">
        <span class="bar" style="background:${e.groups?.[0]?.color || '#C9B9C1'}"></span>
        <span class="tx"><b>${esc(e.title)}</b><small>${esc(e.open_time || e.start_time || '')
        }${e.groups?.length ? ` · ${e.groups.length} 个团体` : ''}</small></span>
      </button>`).join('') || '<p class="mdl-empty">这天没有活动</p>');
  $$('#miniDay .mdl-item').forEach(b => b.onclick = () => openEvent(Number(b.dataset.ev)));
}

function updateMiniState() {
  if (!S.detailMode) return;
  $$('#miniGrid .mcell').forEach(x => x.classList.toggle('on', x.dataset.d === S.pickedDate));
  renderMiniDay();
}

/* ---------------- 演出详情（整页） ---------------- */

/* 打开 / 重绘演出详情：月历收成 296px 左侧条，详情占满剩下的整页。
   同一场演出内的任何改动都走「重绘 + 还原滚动位置」，不会跳回顶部。 */
async function openEvent(id, opts = {}) {
  if (S.view !== 'calendar') { S.detailBack = S.view; switchView('calendar'); }
  const pane = $('#evPane');
  const same = !opts.fresh && S.detail && S.detail.id === id;
  const keep = same ? pane.scrollTop : 0;
  const anchor = same && opts.anchor != null
    ? $(`#evInner .sitem[data-act-i="${opts.anchor}"]`) : null;
  const anchorTop = anchor ? anchor.getBoundingClientRect().top : null;

  S.detail = await api('/api/events/' + id);
  // 出席在前、缺席在后；团体内再按老成员 / 新成员 / 练习生 / 飞行成员排
  S.detail.appearances.forEach(a => sortAttendance(a));

  const first = !S.detailMode;
  if (first) {
    S.detailMode = true;
    $('#calWrap').classList.add('detail');
  }
  // 从别的月份点进来（含侧栏切到另一场）：月历条也跟着翻到那一页
  const dt = new Date(S.detail.date + 'T00:00:00');
  const otherMonth = dt.getFullYear() !== S.month.getFullYear() || dt.getMonth() !== S.month.getMonth();
  if (otherMonth) S.month = new Date(dt.getFullYear(), dt.getMonth(), 1);
  if (first || otherMonth) await loadMini();

  if (!same) {
    S.tab = 'prog'; S.pAll = false;
    // 环节表默认全部收起，展开只是看的时候的临时状态，不写库
    S.open = new Set();
  }
  S.pickedDate = S.detail.date;
  renderEvent();
  updateMiniState();

  if (!same) { pane.scrollTop = 0; }
  else {
    pane.scrollTop = keep;
    // 上面那张卡片高度变了（新增 / 删除环节），把这张卡片的视口位置挪回去
    if (anchorTop != null) {
      const fresh = $(`#evInner .sitem[data-act-i="${opts.anchor}"]`);
      if (fresh) {
        const delta = fresh.getBoundingClientRect().top - anchorTop;
        if (delta) pane.scrollTop += delta;
      }
    }
  }
  if (!opts.fromHash) {
    const h = '#/e/' + S.detail.id;
    if (!same) history.pushState({ e: S.detail.id }, '', h);
    else history.replaceState({ e: S.detail.id }, '', h);
  }
}

/* 关掉详情：月历回到整宽，回到进来时那个 tab */
function closeEvent(opts = {}) {
  if (!S.detailMode) return;
  S.detailMode = false;
  S.detail = null;
  S.open = new Set();
  S.pAll = false;
  $('#calWrap').classList.remove('detail');
  $('#evInner').innerHTML = '';
  if (!opts.silent) history.replaceState(null, '', location.pathname + location.search);
  const back = S.detailBack;
  S.detailBack = null;
  if (back && back !== 'calendar') switchView(back);
  else if (S.view === 'calendar') renderCalendar();
}

$('#scrim').onclick = () => closeSync();
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  // 后开的先关：同步抽屉压在详情页上，Esc 得先收它
  if (!$('#modalWrap').hidden) closeModal();
  else if (!$('#syncDrawer').hidden) closeSync();
  else if (S.detailMode) closeEvent();
});

/* 深链 #/e/12：刷新、分享、浏览器后退都落回同一场 */
function openFromHash() {
  const m = String(location.hash || '').match(/^#\/e\/(\d+)/);
  if (m) { openEvent(Number(m[1]), { fromHash: true }); return true; }
  return false;
}
window.addEventListener('popstate', () => {
  if (!openFromHash() && S.detailMode) closeEvent({ silent: true });
});

$('#miniPrev').onclick = () => { S.month.setMonth(S.month.getMonth() - 1); loadMini(); };
$('#miniNext').onclick = () => { S.month.setMonth(S.month.getMonth() + 1); loadMini(); };
$('#miniToday').onclick = () => { S.month = new Date(); loadMini(); };

/* ---- 卡片上的小图标（内联 SVG，跟着文字色走） ---- */
const ICONS = {
  order: '<path d="M7 4v16"/><path d="M4 7l3-3 3 3"/><path d="M17 20V4"/><path d="M14 17l3 3 3-3"/>',
  wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><path d="M10 11v6"/><path d="M14 11v6"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  up: '<path d="M18 15l-6-6-6 6"/>',
  person: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  // 特别演出的细分：蛋糕 / 学士帽 / 星光（披露、其他）。星光用实心，14px 下比描边清楚
  cake: '<path d="M20 21v-8a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8"/><path d="M4 16s.5-1 2-1 2.5 2 4 2 2.5-2 4-2 2.5 2 4 2 2-1 2-1"/><path d="M2 21h20"/><path d="M7 8v3"/><path d="M12 8v3"/><path d="M17 8v3"/><path d="M7 4h.01"/><path d="M12 4h.01"/><path d="M17 4h.01"/>',
  cap: '<path d="M21.4 10.9a1 1 0 0 0 0-1.84l-8.57-3.9a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.83l8.57 3.9a2 2 0 0 0 1.66 0z"/><path d="M22 10v6"/><path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5"/>',
  sparkle: '<path d="M10 2.5q.6 6.2 6.8 6.8Q10.6 9.9 10 16.1 9.4 9.9 3.2 9.3 9.4 8.7 10 2.5Z"/><path d="M18.2 14.2q.35 2.9 3.2 3.2-2.85.35-3.2 3.2-.35-2.85-3.2-3.2 2.85-.3 3.2-3.2Z"/>',
  // 飞行成员（外团客串 / 临时支援）：纸飞机（机翼 + 中缝折线），比实心俯视飞机更像「临时来的」
  plane: '<path d="M21.2 2.9 14.9 21.1l-4.5-7.5-7.5-3.7z"/><path d="M21.2 2.9 10.4 13.6"/>',
  // 详情页用：时间表说明的小钟、票务 / 微博 / 官宣链接
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  chev: '<path d="M9 5l7 7-7 7"/>',
  ticket: '<path d="M3 9V6h18v3a3 3 0 0 0 0 6v3H3v-3a3 3 0 0 0 0-6Z"/><path d="M9 6v12"/>',
  weibo: '<path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 9 9 0 0 1-4-.9L3 21l1.9-4.6A8.4 8.4 0 0 1 12 3a8.4 8.4 0 0 1 9 8.5Z"/>',
  link: '<path d="M10 13a5 5 0 0 0 7 0l2-2a5 5 0 0 0-7-7l-1 1"/><path d="M14 11a5 5 0 0 0-7 0l-2 2a5 5 0 0 0 7 7l1-1"/>',
};
// 实心图标（不描边）：小尺寸下实心比描边更清楚
const ICON_FILLED = new Set(['sparkle']);
function icon(name, size = 15) {
  const solid = ICON_FILLED.has(name);
  return `<svg class="ic ic-${name}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="${solid ? 'currentColor' : 'none'}"
    stroke="${solid ? 'none' : 'currentColor'}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`;
}

/* 有没有内容：什么都没录的团体在表里挂一个「未录入」，一眼看出还欠着 */
function actHasContent(a) {
  return !!(a.attendance?.length || a.setlist?.length || a.photos?.length || a.costume_id);
}

/* 环节表的一行：时间 / 环节 / 出席 / 曲目。默认收起，点一行才铺开。 */
/* 行尾动作：改次序 / 编辑 / 删除。挂在「团队名称」这一行的右端，
   只在展开的那一行露出来。收放交给行末那个箭头 —— 一个动作只留一个入口。 */
function actActionsHTML(a, i) {
  const n = (S.detail?.appearances || []).length;
  return `<div class="sactions">${[
    n > 1 ? `<button class="iconbtn2" data-a="act-move" data-i="${i}" title="改次序：点开输入第几位">${icon('order')}</button>` : '',
    `<button class="iconbtn2" data-a="edit-act" data-i="${i}" title="编辑这场参演">${icon('wrench')}</button>`,
    `<button class="iconbtn2 danger" data-a="del-act" data-i="${i}" title="移除">${icon('trash')}</button>`,
  ].join('')}</div>`;
}

function actRowHTML(a, i, open) {
  const kind = actKind(a);
  const isSP = kind === 'special';
  const name = isSP
    ? String(a.group_name || '').replace(/\s*sp$/i, '').trim()
    : String(a.group_name || '');
  const att = (a.attendance || []).length;
  const songs = (a.setlist || []).length;
  const t = String(a.slot_time || '').trim();
  // 行首图标：SP 细分与里程碑共用一套画法（星光 = 初披露 / 披露，学士帽 = 毕业），
  // 同一形状只画一次 —— 「毕业SP + 个人毕业场」不该出现两个学士帽。
  // 个人环节和普通团体行都不带标记 —— 名字本身就是那个人。
  const tagList = spTagsOf(a);
  const spIconNames = [...new Set(tagList.map(t => SP_TAG_ICON[t]))];
  if (isSP && !spIconNames.length) spIconNames.push('sparkle');   // 没标细分的 SP 也给一枚星，别让这行看起来跟团体一样
  const mark = spIconNames.length
    ? `<span class="spic">${spIconNames.map(n => icon(n, 18)).join('')}</span>`
    : '';
  const empty = kind === 'group' && !actHasContent(a) ? '<span class="empty-tag">未录入</span>' : '';
  // 图标不写字，含义全放在悬停提示里：标签中文名 +（个人里程碑指名的那个人）
  const tags = tagList.length
    ? tagList.map(t => SP_TAG_NAME[t]).join(' · ') + (a.ms_member_name ? `（${a.ms_member_name}）` : '')
    : (isSP ? '特别演出' : '');
  return `<div class="sitem${open ? ' open' : ''}" data-act-i="${i}">
    <button class="srow${isSP ? ' sp' : ''}" data-a="act-open" data-i="${i}" title="${esc(tags ? tags + ' · ' : '')}${esc(name)}">
      <span class="t${t ? '' : ' dim'}">${esc(t || '—')}</span>
      <span class="nm">${mark}<b>${esc(name)}</b>${empty}</span>
      <span class="k${att ? '' : ' zero'}">${att}</span>
      <span class="k${songs ? '' : ' zero'}">${songs}</span>
      <span class="chev">${icon('chev', 14)}</span>
    </button>
    ${open ? actActionsHTML(a, i) : ''}
    ${open ? actOpenHTML(a, i) : ''}
  </div>`;
}

/* 展开区：出席名单 / 演出曲目 / 服装照片，编辑动作挂在这一块右上 */
function actOpenHTML(a, i) {
  const kind = actKind(a);
  const att = a.attendance || [];
  const autoRoster = (a.setlist || []).length > 0;

  const chips = att.map(m => {
    const plane = m.guest ? icon('plane', 15) : '';
    const tip = [m.guest ? '飞行成员 · 本团没有任期' : '', m.status === 'absent' ? '缺席' : '出席',
      m.reason ? esc(m.reason) : ''].filter(Boolean).join(' · ');
    return `<button class="mchip${m.guest ? ' guest' : ''}${m.status === 'absent' ? ' absent' : ''}"
      data-a="toggle" data-i="${i}" data-mid="${m.member_id}" title="${tip}">${plane}${esc(m.name)}</button>`;
  }).join('') + (att.length
    ? `<button class="mchip add" data-a="add-att" data-i="${i}" title="从偶像库添加${rosterLabel(a)}">＋</button>`
    : `<button class="mchip add wide" data-a="add-att" data-i="${i}">＋ 添加${esc(rosterLabel(a))}</button>`);

  const songs = (a.setlist || []).map((sg, k) => {
    const artist = songArtist(sg);
    const orig = artist && artist !== NO_ARTIST ? ` - ${artist}` : '';
    const shown = songName(sg);
    const raw = String(sg.title || '');
    const tip = shown === raw ? `${raw}${orig}` : `${shown}${orig}　原名：${raw}`;
    return `<li>
      <span class="row-num">${String(k + 1).padStart(2, '0')}</span>
      <span class="row-song" title="${esc(tip)}">${esc(shown)}</span>${orig ? `<i class="row-orig" title="${esc(artist)}">${esc(orig)}</i>` : ''}
      ${sg.note ? `<span class="row-note">${esc(sg.note)}</span>` : ''}
      <span class="row-actions">
        <button class="iconbtn2" data-a="perf-edit" data-i="${i}" data-n="${k}" title="曲目设置：歌名 / 原唱 / 演唱成员">${icon('wrench', 15)}</button>
        <button class="iconbtn2" data-a="up" data-i="${i}" data-n="${k}" title="上移">↑</button>
        <button class="iconbtn2" data-a="down" data-i="${i}" data-n="${k}" title="下移">↓</button>
        <button class="iconbtn2 danger" data-a="delsong" data-i="${i}" data-n="${k}" title="删除这首">×</button>
      </span>
    </li>`;
  }).join('') || '<li class="empty-hint">还没有曲目</li>';

  const photos = (a.photos || []).map(ph =>
    `<img class="thumb" src="/photos/${ph.path}" data-a="zoom" data-src="/photos/${ph.path}" title="${esc(ph.member_name || '团体照')}">`).join('');

  return `<div class="sopen">
    <div class="sblk">
      <div class="lbl">${rosterLabel(a)}<small>${autoRoster
        ? (att.length ? '曲目演唱成员自动并入' : '曲目还没填演唱成员')
        : att.length ? '点击切换出席 / 缺席' : ''}</small></div>
      <div class="mchips">${chips}</div>
    </div>
    <div class="sblk">
      <div class="lbl">演出曲目<small>${(a.setlist || []).length} 首</small></div>
      <ol class="setlist">${songs}</ol>
      <button class="abtn song-add" data-a="song-add" data-i="${i}">＋ 添加曲目 · 从曲目库选</button>
    </div>
    <div class="sblk wide">
      <div class="lbl">服装照片${a.costume_name ? `<small>${esc(a.costume_name)}</small>` : ''}</div>
      <div class="thumbs">${photos}<label class="upload">+ 照片<input type="file" accept="image/*" data-a="upload" data-i="${i}" hidden></label></div>
    </div>
  </div>`;
}

/* 参演名单：一场演出里所有环节的出席人，同一个人只出现一次 */
function eventPeople() {
  const seen = new Map();
  (S.detail?.appearances || []).forEach(a => {
    (a.attendance || []).forEach(m => {
      if (seen.has(m.member_id)) return;
      seen.set(m.member_id, {
        mid: m.member_id, name: m.name,
        group: a.group_name, color: a.group_color || '#C9B9C1',
      });
    });
  });
  return [...seen.values()];
}

function renderEvent() {
  const ev = S.detail;
  if (!ev) return;
  const dt = new Date(ev.date + 'T00:00:00');
  const acts = ev.appearances || [];
  const posters = ev.posters || [];
  const nGroup = new Set(acts.filter(a => actKind(a) === 'group').map(a => a.group_id).filter(Boolean)).size;
  const nSp = acts.filter(a => actKind(a) === 'special').length;
  const nSong = acts.reduce((n, a) => n + (a.setlist || []).length, 0);
  // 有几条带时段：够两条才谈得上「按时间排」
  const timed = acts.filter(a => /\d{1,2}\s*[:：]\s*\d{2}/.test(String(a.slot_time || ''))).length;
  const tab = S.tab || 'prog';

  const poster = (p) => `<button class="pthumb" data-a="zoom" data-src="/posters/${esc(p.path)}">
      <img src="/posters/${esc(p.path)}" alt="官宣图"></button>`;

  const pcol = posters.length ? `
    <button class="pmain" data-a="zoom" data-src="/posters/${esc(posters[0].path)}" title="点击放大">
      <img src="/posters/${esc(posters[0].path)}" alt="官宣图">
    </button>
    ${posters.length > 1 ? `<div class="pthumbs">${posters.slice(1, 5).map(poster).join('')}
      ${posters.length > 5 ? `<button class="pmore" data-a="pall"><b>＋${posters.length - 5}</b></button>` : ''}</div>` : ''}
    ${posters.length > 5
      ? `<button class="pall" data-a="pall">${S.pAll ? '收起' : `查看全部 ${posters.length} 张官宣图 →`}</button>`
      : ''}
    ${S.pAll ? `<div class="pallgrid">${posters.map(poster).join('')}</div>` : ''}`
    : `<div class="pph"><span>官宣图待补</span><small>拖图进来，或从微博抓</small></div>`;

  const plinks = `
    ${ev.ticket_url ? `<a class="plink" href="${esc(ev.ticket_url)}" target="_blank" rel="noreferrer">${icon('ticket', 15)}票务链接</a>` : ''}
    ${ev.source ? `<a class="plink" href="https://weibo.com/${esc(ev.source.uid)}/${esc(ev.source.mblogid)}" target="_blank" rel="noreferrer">${icon('weibo', 15)}来源微博</a>` : ''}
    <button class="plink" data-a="roster">${icon('link', 15)}${ev.announce_url ? '官宣补齐团体' : '填官宣链接'}</button>`;

  // 分隔点只出现在两段之间：没有开演时间时，别让圆点打头
  const meta = `<span class="dpill">${dt.getMonth() + 1}.${dt.getDate()} ${WEEK[dt.getDay()]}</span>` +
    [
      ev.start_time ? `${esc(ev.start_time)} 开演` : '',
      ev.open_time ? `${esc(ev.open_time)} 开场` : '',
      ev.venue?.name ? esc(ev.venue.name) : '',
    ].filter(Boolean).map(x => `<i class="edot"></i><span>${x}</span>`).join('');

  const prices = (ev.tickets || []).length ? `<div class="dprices">${ev.tickets.map(t => {
    const price = String(t.price ?? '').trim();
    const label = String(t.label || '').trim();
    const free = price !== '' && !Number.isNaN(Number(price)) && Number(price) === 0;
    const dup = free && /无料|無料|免费|免費|免票|free/i.test(label);   // 标签本身就是「無料」，别再重复一遍
    return `<span class="dprice${free ? ' free' : ''}"><b>${free ? '无料' : '¥' + esc(price)}</b>${label && !dup ? `<i>${esc(label)}</i>` : ''}</span>`;
  }).join('')}</div>` : '';

  const thead = `<div class="thead">
      <div class="l">${icon('clock', 14)}时间表按官宣整理，现场可能微调</div>
      <div class="tools">
        ${timed >= 2 ? `<button class="tool" data-a="timesort" title="按每条的开始时间重排，人工调过的顺序会被覆盖">按时间排序</button>` : ''}
        <button class="tool" data-a="add-act">＋ 添加环节</button>
      </div>
    </div>`;

  const sheet = acts.length ? `${thead}
    <div class="sheet">
      <div class="shead"><span class="t">时间</span><span class="nm">环节</span><span class="k">出席</span><span class="k">曲目</span><span class="chev"></span></div>
      ${acts.map((a, i) => actRowHTML(a, i, S.open.has(i))).join('')}
    </div>` : `${thead}
    <div class="blank">
      <div class="blank-ic">＋</div>
      <b>还没有环节记录</b>
      <p>18 个环节的场次是少数，大部分先只有一张官宣图</p>
      <div class="blank-btns">
        ${posters.length ? `<button class="chip primary" data-a="vision">AI 识图拆时间表</button>` : ''}
        <button class="chip" data-a="add-act">手动添加</button>
      </div>
    </div>`;

  const people = eventPeople();
  const who = `<div class="whohead"><span>${people.length} 位偶像 · ${new Set(people.map(x => x.group)).size} 个团体</span>
      <span>点名字进偶像页</span></div>
    <div class="people">${people.slice(0, 40).map(x => `<button class="pcard" data-a="goto-idol" data-mid="${x.mid}" title="在偶像页打开">
        <span class="av" style="background:${x.color};color:${isPaleColor(x.color) ? '#6E5F6B' : '#fff'}">${esc(String(x.name || '').slice(0, 1))}</span>
        <span class="tx"><b>${esc(x.name)}</b><small>${esc(x.group || '')}</small></span>
      </button>`).join('')}${people.length > 40
      ? `<div class="pcard more"><span class="tx"><b>还有 ${people.length - 40} 位</b><small>直接搜索更快</small></span></div>` : ''}</div>`;

  const info = `<div class="info">
    <div class="irow"><div class="ik">日期</div><div class="iv"><b>${dt.getFullYear()} 年 ${dt.getMonth() + 1} 月 ${dt.getDate()} 日</b> · ${WEEK[dt.getDay()]}${
    ev.start_time ? ` · ${esc(ev.start_time)} 开演` : ''}</div></div>
    <div class="irow"><div class="ik">场地</div><div class="iv">${ev.venue?.name ? `<b>${esc(ev.venue.name)}</b>` : '待定'}${
    ev.venue?.address ? `<br>${esc(ev.venue.address)}` : ''}</div></div>
    ${(ev.tickets || []).length ? `<div class="irow"><div class="ik">票价</div><div class="iv">${
      ev.tickets.map(t => `<b>${String(t.price ?? '') === '0' ? '无料' : '¥' + esc(t.price ?? '')}</b>${t.label ? ' ' + esc(t.label) : ''}`).join('　')
      }</div></div>` : ''}
    <div class="irow"><div class="ik">链接</div><div class="iv">${[
      ev.ticket_url ? `<a href="${esc(ev.ticket_url)}" target="_blank" rel="noreferrer">票务</a>` : '',
      ev.announce_url ? `<a href="${esc(ev.announce_url)}" target="_blank" rel="noreferrer">官宣</a>` : '',
      ev.source ? `<a href="https://weibo.com/${esc(ev.source.uid)}/${esc(ev.source.mblogid)}" target="_blank" rel="noreferrer">来源微博</a>` : '',
    ].filter(Boolean).join(' · ') || '<span style="color:var(--ink-4)">还没有挂链接</span>'}</div></div>
    <div class="irow"><div class="ik">备注</div><div class="iv">${ev.note ? esc(ev.note) : '<button class="ilink" data-a="edit">还没有备注，点这里写一条</button>'}</div></div>
    <div class="irow"><div class="ik">数据来源</div><div class="iv">${
      [posters.length ? `官宣海报 ${posters.length} 张` : '', ev.source ? '官宣微博' : '', nGroup ? `${nGroup} 个团体的参演记录` : '']
        .filter(Boolean).join(' · ') || '手动录入'}</div></div>
  </div>`;

  $('#evInner').innerHTML = `
    <div class="dtop">
      <button class="dback" data-a="cal-back">‹ 月历</button>
      <div class="dacts">
        ${posters.length ? `<button class="chip accent" data-a="vision">AI 识图</button>` : ''}
        <button class="chip primary" data-a="edit">编辑演出</button>
        <button class="chip" data-a="roster">${ev.announce_url ? '官宣补齐' : '填官宣链接'}</button>
        <span class="dmore">
          <button class="chip sq" data-a="menu" title="更多">⋯</button>
          <div class="dmenu" id="dMenu" hidden>
            <button data-a="timesort" ${timed >= 2 ? '' : 'disabled'}>按时间排序</button>
            <button data-a="copy-link">复制这场链接</button>
            <button class="danger" data-a="del">删除演出</button>
          </div>
        </span>
      </div>
    </div>

    <div class="cols">
      <div class="pcol">
        ${pcol}
        <div class="plinks">${plinks}</div>
      </div>
      <div class="ccol">
        <h1 class="etitle">${esc(ev.title)}</h1>
        <div class="emeta">${meta}</div>
        ${ev.venue?.address ? `<p class="eaddr">${esc(ev.venue.address)}</p>` : ''}
        ${prices}
        <div class="estats">
          <span><b>${acts.length}</b> 个环节</span><i class="edot"></i>
          <span><b>${nGroup}</b> 个团体</span>
          ${nSp ? `<i class="edot"></i><span><b>${nSp}</b> 场特别演出</span>` : ''}
          <i class="edot"></i><span><b>${nSong}</b> 首曲目</span>
        </div>

        <div class="tabs2" id="evTabs">
          <button data-t="prog" class="${tab === 'prog' ? 'on' : ''}">环节<span class="cnt">${acts.length}</span></button>
          <button data-t="who" class="${tab === 'who' ? 'on' : ''}">参演名单${people.length ? `<span class="cnt">${people.length}</span>` : ''}</button>
          <button data-t="info" class="${tab === 'info' ? 'on' : ''}">资料</button>
        </div>

        ${tab === 'prog' ? sheet : tab === 'who' ? who : info}
      </div>
    </div>`;
}

$('#evInner').addEventListener('click', async e => {
  // tab 切换先拦，它没有 data-a
  const tb = e.target.closest('#evTabs [data-t]');
  if (tb) { S.tab = tb.dataset.t; renderEvent(); return; }
  const el = e.target.closest('[data-a]');
  if (!el) return;
  const act = el.dataset.a;
  const i = Number(el.dataset.i);
  const a = S.detail?.appearances?.[i];
  if (act === 'cal-back') return closeEvent();
  if (act === 'zoom') return lightbox(el.dataset.src);
  if (act === 'edit') return openEventForm(S.detail);
  if (act === 'menu') {
    const m = $('#dMenu');
    if (m) m.hidden = !m.hidden;
    return;
  }
  if (act === 'copy-link') {
    try { await navigator.clipboard.writeText(location.href); toast('链接已复制'); }
    catch { toast(location.href, 8000); }
    return;
  }
  if (act === 'pall') { S.pAll = !S.pAll; renderEvent(); return; }
  if (act === 'del') {
    if (!confirm('删除这场演出？出席与曲目记录一并删除。')) return;
    await api('/api/events/' + S.detail.id, { method: 'DELETE' });
    closeEvent(); refresh(); return;
  }
  if (act === 'add-act') return addActDialog();
  if (act === 'act-open' || act === 'act-toggle') {
    // 只重绘这一行，不整页刷新，滚动位置保持不动；展开状态记进库，刷新后还在
    const open = act === 'act-open' ? !S.open.has(i) : false;
    if (open) S.open.add(i); else S.open.delete(i);
    const host = el.closest('.sitem');
    const pane = $('#evPane');
    if (!host || !pane) return;
    const topBefore = host.getBoundingClientRect().top;
    host.outerHTML = actRowHTML(a, i, open);
    const fresh = $(`#evInner .sitem[data-act-i="${i}"]`);
    if (fresh) {
      // 行高变了，把它在视口里的位置挪回原处，滚动条不跳
      const delta = fresh.getBoundingClientRect().top - topBefore;
      if (delta) pane.scrollTop += delta;
    }
    return;
  }
  if (act === 'act-move') {
    // 序号在表格里是只读的，移动直接用输入框问第几位
    const total = S.detail.appearances.length;
    const cur = i + 1;
    const raw = prompt(`把「${a.group_name}」挪到第几位？（1–${total}）`, String(cur));
    if (raw == null) return;
    const to = Math.min(total, Math.max(1, Math.round(Number(raw) || cur)));
    if (to === cur) return;
    const list = S.detail.appearances.map(x => x.id);
    const [moved] = list.splice(i, 1);
    list.splice(to - 1, 0, moved);
    await api(`/api/events/${S.detail.id}/appearance-order`, { method: 'PUT', body: { ids: list } });
    await openEvent(S.detail.id, { anchor: to - 1 });
    toast(`「${a.group_name}」已挪到第 ${to} 位`);
    return;
  }
  if (act === 'vision' && S.detail) return visionSync(S.detail.id);
  if (act === 'timesort' && S.detail) {
    el.disabled = true;
    try {
      const r = await api(`/api/events/${S.detail.id}/sort-by-time`, { method: 'POST', body: {} });
      await openEvent(S.detail.id);
      toast(r.sorted ? `已按演出时间重排 ${r.sorted} 条` : '这场没有足够的演出时段，排不了');
    } finally {
      el.disabled = false;
    }
    return;
  }
  if (act === 'roster' && S.detail) {
    const eid = S.detail.id, url = S.detail.announce_url;
    if (!url) return promptForm('活动官宣链接', '主办方官宣微博链接', v => rosterSync(eid, v));
    return rosterSync(eid, url);
  }
  if (act === 'edit-act') return actEditDialog(i);
  if (act === 'goto-idol') {
    S.iid = Number(el.dataset.mid);
    // 没标喜欢的会被「只看喜欢」筛掉，从演出跳过来时先放开筛选，否则选中的人看不见
    const who = S.data.members.find(x => x.id === S.iid);
    if (who && S.ifav && !(Number(who.like_level) > 0)) S.ifav = false;
    S.detailBack = null;
    closeEvent();
    switchView('idols');
    return;
  }
  if (act === 'del-act') {
    const msg = actKind(a) === 'group'
      ? `从本场移除「${a.group_name}」？其出席与曲目记录会删除。`
      : `从本场移除「${a.group_name}」这个环节？`;
    if (!confirm(msg)) return;
    await api('/api/appearances/' + a.id, { method: 'DELETE' });
    return openEvent(S.detail.id);
  }
  if (act === 'toggle') {
    const mid = Number(el.dataset.mid);
    const items = a.attendance.map(m => ({
      member_id: m.member_id,
      status: m.member_id === mid ? (m.status === 'present' ? 'absent' : 'present') : m.status,
      reason: m.reason,
    }));
    await api(`/api/appearances/${a.id}/attendance`, { method: 'PUT', body: { items } });
    return openEvent(S.detail.id, { anchor: i });
  }
  if (act === 'up' || act === 'down' || act === 'delsong') {
    const n = Number(el.dataset.n);
    const list = a.setlist.map(s => ({
      song_id: s.song_id, note: s.note,
      member_ids: songMids(s, a),
    }));
    if (act === 'delsong') list.splice(n, 1);
    else {
      const to = act === 'up' ? n - 1 : n + 1;
      if (to < 0 || to >= list.length) return;
      [list[n], list[to]] = [list[to], list[n]];
    }
    await api(`/api/appearances/${a.id}/setlist`, { method: 'PUT', body: { items: list } });
    return openEvent(S.detail.id, { anchor: i });
  }
  if (act === 'add-att') return attDialog(i);
  if (act === 'song-add') return setlistDialog(i, -1);
  if (act === 'perf-edit') return setlistDialog(i, Number(el.dataset.n));
});

$('#evInner').addEventListener('change', async e => {
  const el = e.target.closest('[data-a]');
  if (!el) return;
  const i = Number(el.dataset.i);
  const a = S.detail.appearances[i];
  if (el.dataset.a === 'upload') {
    const f = el.files[0];
    if (!f) return;
    // 服装下拉框去掉了，第一次传照片时按「日期 服装」自动建一套，照片才有地方挂
    if (!a.costume_id) {
      const name = `${S.detail.date} 服装`;
      const hit = S.data.costumes.find(c => c.group_id === a.group_id && c.name === name);
      const cs = hit || await api('/api/costumes', { method: 'POST', body: { group_id: a.group_id, name } });
      await api('/api/appearances/' + a.id, { method: 'PATCH', body: { costume_id: cs.id } });
      a.costume_id = cs.id;
      await refresh();
    }
    const fd = new FormData();
    fd.append('file', f); fd.append('taken_on', S.detail.date);
    await api(`/api/costumes/${a.costume_id}/photos`, { method: 'POST', body: fd });
    return openEvent(S.detail.id, { anchor: i });
  }
});

/* 成员 → 所属团体名：选人时用来认人（同名 / 外团客串） */
function memberGroupNames() {
  const gmap = new Map((S.data.groups || []).map(g => [g.id, g.name]));
  const out = new Map();
  (S.data.memberships || []).forEach(x => {
    const n = gmap.get(x.group_id);
    if (!n) return;
    if (!out.has(x.member_id)) out.set(x.member_id, []);
    out.get(x.member_id).push(n);
  });
  return out;
}

/* 出席名单后面的 ＋：从偶像库挑人补进这一场的出席名单。
   分组顺序 = 最可能先选的排前面：本团成员 → 本场其他团体成员 → 其他偶像。
   本团成员按演出当天在任算（含练习生），跟曲目候选池同一个口径，
   已经毕业 / 还没加入的人不会挤到第一组。 */
function attDialog(i) {
  const a = S.detail.appearances[i];
  const here = new Set(a.attendance.map(m => m.member_id));
  const gmems = memberGroupNames();
  const date = S.detail.date;
  const onDuty = x => !(x.joined_on && x.joined_on > date)
    && !(x.left_on && x.left_on < date)
    && ['active', 'trainee'].includes(x.phase || 'active');
  // 本团成员
  const mine = new Set();
  if (a.group_id) {
    (S.data.memberships || []).forEach(x => {
      if (x.group_id === a.group_id && onDuty(x)) mine.add(x.member_id);
    });
  }
  // 本场其他团体：这场里别的环节的团体成员，外加已经在别的环节名单上的人（外团客串的）
  const otherGids = new Set((S.detail.appearances || [])
    .filter(x => x.id !== a.id && x.group_id).map(x => x.group_id));
  const otherEvt = new Set();
  (S.data.memberships || []).forEach(x => {
    if (otherGids.has(x.group_id) && onDuty(x) && !mine.has(x.member_id)) otherEvt.add(x.member_id);
  });
  (S.detail.appearances || []).forEach(x => {
    if (x.id !== a.id) x.attendance.forEach(m => { if (!mine.has(m.member_id)) otherEvt.add(m.member_id); });
  });
  const all = (S.data.members || []).slice()
    .sort((x, y) => String(x.name).localeCompare(String(y.name), 'zh'));
  const chip = m => {
    const gs = gmems.get(m.id) || [];
    const dup = here.has(m.id);
    const n = [m.name, gs.join(' ')].join(' ').toLowerCase();
    return `<label class="${dup ? 'dim' : ''}" data-n="${esc(n)}"><input type="checkbox" value="${m.id}" ${dup ? 'disabled' : ''}>${esc(m.name)}${gs.length ? `<i class="mn">${esc(gs.join(' / '))}</i>` : ''}${dup ? '<i class="mn">已在场</i>' : ''}</label>`;
  };
  const block = (title, arr) => arr.length
    ? `<div class="pickgroup"><div class="pgtitle">${title}</div><div class="pick">${arr.map(chip).join('')}</div></div>`
    : '';
  openModal(`<h3>添加${esc(rosterLabel(a))} · ${esc(a.group_name)}</h3>
    <p class="hint">从偶像库选人加进本场${esc(rosterLabel(a))}；外团客串、临时加入的都从这里补。</p>
    <div class="field"><input id="atQ" placeholder="搜索偶像名 / 团体名"></div>
    <div id="atList" style="max-height:340px;overflow:auto">
      ${block('本团成员', all.filter(m => mine.has(m.id)))}
      ${block('本场其他团体', all.filter(m => !mine.has(m.id) && otherEvt.has(m.id)))}
      ${block('其他偶像', all.filter(m => !mine.has(m.id) && !otherEvt.has(m.id)))}
    </div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="atOk">加入名单</button>
    </div>`);
  $('#atQ').oninput = e => {
    const q = e.target.value.trim().toLowerCase();
    $$('#atList label').forEach(l => { l.hidden = !!q && !(l.dataset.n || '').includes(q); });
    // 整块都搜不到就跟着收起来，别留一堆空标题
    $$('#atList .pickgroup').forEach(g => {
      g.hidden = ![...g.querySelectorAll('label')].some(l => !l.hidden);
    });
  };
  $('#atOk').onclick = async () => {
    const ids = $$('#atList input[type=checkbox]:checked')
      .filter(x => !x.disabled).map(x => Number(x.value));
    if (!ids.length) return toast('先选人');
    closeModal();
    for (const mid of ids) {
      await api(`/api/appearances/${a.id}/attendance/members`, { method: 'POST', body: { member_id: mid } });
    }
    await openEvent(S.detail.id, { anchor: i });
    toast(`已加入 ${ids.length} 位${rosterLabel(a)}`);
  };
}

/* 环节的候选人员 = 当前名单 ∪ 团体当天的在任成员。
   名单一旦被曲目并集重算过，就用它当池子会把「加人」这条路堵死，
   所以团体成员始终在池子里，客串的人靠名单带进来。 */
function actRosterPool(a) {
  const att = (a.attendance || []).map(m => ({ member_id: m.member_id, name: m.name, status: m.status }));
  const attById = new Map(att.map(m => [m.member_id, m]));
  const date = S.detail.date;
  const ids = new Set(att.map(m => m.member_id));
  if (actKind(a) === 'solo') {
    if (a.member_id) ids.add(a.member_id);
  } else if (a.group_id) {
    (S.data.memberships || []).forEach(x => {
      if (x.group_id !== a.group_id) return;
      if (x.joined_on && x.joined_on > date) return;
      if (x.left_on && x.left_on < date) return;
      // 暂休 / 已毕业的不算：任期这一段的 phase 才说明他当时上不上台
      if (!['active', 'trainee'].includes(x.phase || 'active')) return;
      ids.add(x.member_id);
    });
  }
  const byId = new Map((S.data.members || []).map(m => [m.id, m]));
  return [...ids].map(id => {
    const hit = attById.get(id), m = byId.get(id);
    const name = hit?.name || m?.name;
    if (!name) return null;
    return { member_id: id, name, status: hit?.status || 'present' };
  }).filter(Boolean)
    .sort((x, y) => String(x.name).localeCompare(String(y.name), 'zh'));
}

/* 曲目：n = -1 是「添加曲目」（老流程：搜歌 → 选歌 → 勾人 → 添加），
   否则点的是行尾扳手 → 「曲目设置」（换歌 / 改歌名原唱 / 改演唱成员，缺人当场从偶像库搜）。
   保存后名单按所有曲目的并集重算，卡片上的演出人员跟着更新。
   曲目库是全局的（一首歌可以被不同团、不同人反复唱），新建时把当前团体记为原唱。 */
function setlistDialog(i, n) {
  const a = S.detail.appearances[i];
  const editing = n >= 0;
  const cur = editing ? a.setlist[n] : null;
  const pool = actRosterPool(a);
  const poolIds = new Set(pool.map(m => m.member_id));
  // 新增默认全选（大部分场景是全员上）：有名单就按名单，没有就按池子；
  // 编辑按已存的人回填，避免把没上台的人也带回来
  const seed = a.attendance.length ? a.attendance.map(m => m.member_id) : pool.map(m => m.member_id);
  const checked = new Set(cur ? songMids(cur, a) : seed);
  const gmems = memberGroupNames();
  const all = (S.data.members || []).slice();
  // 同场其他团体的人多半是来客串的，搜人时排前面
  const sameEvent = new Set();
  (S.detail.appearances || []).forEach(x => {
    if (x.id !== a.id) x.attendance.forEach(m => sameEvent.add(m.member_id));
  });
  const lib = (S.data.songs || []).slice()
    .sort((x, y) => songName(x).localeCompare(songName(y), 'zh'));
  // 跟卡片里的曲目一个口径：优先中文译名，原名放括号里，再跟原唱。
  // 选歌时既认得出是哪首，也仍能看见原始歌名
  const songOpt = s => {
    const artist = songArtist(s);
    const shown = songName(s);
    const raw = String(s.title || '').trim();
    const rawTag = shown !== raw ? `（${esc(raw)}）` : '';
    return `<option value="${s.id}" ${cur && cur.song_id === s.id ? 'selected' : ''}>${esc(shown)}${rawTag}${artist && artist !== NO_ARTIST ? ' - ' + esc(artist) : ''}</option>`;
  };

  // 演唱成员那一块，两个模式共用
  const pickBlock = `<div class="field"><label>演唱成员<span class="hint">${editing
    ? `勾上的人一并进${esc(rosterLabel(a))}`
    : pool.length ? `默认全选${esc(rosterLabel(a))}` : '从下面搜人加进来'}</span></label>
      <div class="pick perfpick" id="sgPick"></div>
      <input id="sgAdd" placeholder="搜偶像名 / 团体名，点名字直接加进来" style="margin-top:8px">
      <div class="sgadd" id="sgAddList" hidden></div>
      <p class="hint" style="margin-top:8px">取消勾选就是这首歌的小分队；${esc(rosterLabel(a))}会重算成所有曲目的并集，手工加的人不受影响。</p>
    </div>`;

  if (editing) {
    openModal(`<h3>曲目设置 · ${esc(a.group_name)}</h3>
      <div class="field"><label>关联曲目<span class="hint">换一首 = 这个位置换成别的歌</span></label>
        <select id="sgSel">
          ${lib.map(songOpt).join('')}
          <option value="__new">＋ 新建曲目（存进曲目库）</option>
        </select>
      </div>
      <div class="grid2">
        <div class="field"><label>歌名</label><input id="sgTitle" value="${esc(cur?.title || '')}" placeholder="例：星を数えて"></div>
        <div class="field"><label>原唱<span class="hint">留空 = 本团</span></label><input id="sgSinger" value="${esc((cur?.singer || '').trim())}" placeholder="外团翻唱才填"></div>
      </div>
      ${pickBlock}
      <div class="modal-actions">
        <button class="btn ghost" data-close>取消</button>
        <button class="btn solid" id="sgOk">保存</button>
      </div>`);
    // 换歌：歌名 / 原唱跟着曲目库走，人不动（多半还是同一批人唱）
    $('#sgSel').onchange = e => {
      const v = e.target.value;
      if (v === '__new') {
        $('#sgTitle').value = '';
        $('#sgSinger').value = '';
        $('#sgTitle').focus();
        return;
      }
      const s = lib.find(x => String(x.id) === v);
      if (!s) return;
      $('#sgTitle').value = s.title || '';
      $('#sgSinger').value = String(s.singer || '').trim();
    };
  } else {
    openModal(`<h3>添加曲目 · ${esc(a.group_name)}</h3>
      <div class="field"><label>选一首曲目</label>
        <input id="sgQ" placeholder="搜歌名 / 中文译名 / 原唱">
        <select id="sgSel" style="margin-top:6px">
          <option value="">从曲目库选…</option>
          ${lib.map(songOpt).join('')}
          <option value="__new">＋ 新建曲目（存进曲目库）</option>
        </select>
      </div>
      <div class="field" id="sgNewWrap" hidden><label>新曲目名</label><input id="sgNew" placeholder="例：星を数えて"></div>
      ${pickBlock}
      <div class="modal-actions">
        <button class="btn ghost" data-close>取消</button>
        <button class="btn solid" id="sgOk">添加</button>
      </div>`);
    $('#sgSel').onchange = e => {
      $('#sgNewWrap').hidden = e.target.value !== '__new';
      if (e.target.value === '__new') $('#sgNew').focus();
    };
    // 歌名 / 中文译名 / 罗马音 / 原唱 / 别名全能搜，跟曲库那页同一个口径
    $('#sgQ').oninput = e => {
      const kw = e.target.value.trim().toLowerCase();
      const hit = lib.filter(s => songMatches(s, kw));
      const keep = $('#sgSel').value;
      $('#sgSel').innerHTML = '<option value="">从曲目库选…</option>'
        + hit.map(songOpt).join('')
        + '<option value="__new">＋ 新建曲目（存进曲目库）</option>';
      if (keep && $('#sgSel').querySelector(`option[value="${keep}"]`)) $('#sgSel').value = keep;
    };
  }

  // 勾选状态先记在集合里：搜人加人后重绘复选框，勾过的不会丢
  const paintPick = () => {
    $('#sgPick').innerHTML = pool.length
      ? pool.map(m => {
        const off = m.status === 'absent' && !checked.has(m.member_id);
        return `<label class="${off ? 'dim' : ''}" title="${off ? '缺席，不能选' : ''}"><input type="checkbox" value="${m.member_id}" ${checked.has(m.member_id) ? 'checked' : ''} ${off ? 'disabled' : ''}>${esc(m.name)}</label>`;
      }).join('')
      : `<p class="hint">${esc(rosterLabel(a))}还是空的 — 在下面搜名字，点一下就能加进来。</p>`;
  };
  paintPick();
  $('#sgPick').addEventListener('change', e => {
    const cb = e.target.closest('input[type=checkbox]');
    if (!cb) return;
    cb.checked ? checked.add(Number(cb.value)) : checked.delete(Number(cb.value));
  });

  // 候选人以外的人（外团、临时支援）：直接搜全库，点一下就进这个环节
  const paintAdd = kw => {
    const box = $('#sgAddList');
    const q = (kw || '').trim().toLowerCase();
    if (!q) { box.hidden = true; box.innerHTML = ''; return; }
    const hits = all.filter(m => {
      if (poolIds.has(m.id)) return false;
      const gs = (gmems.get(m.id) || []).join(' ');
      return `${m.name} ${gs}`.toLowerCase().includes(q);
    }).sort((x, y) => (sameEvent.has(y.id) - sameEvent.has(x.id))
      || String(x.name).localeCompare(String(y.name), 'zh')).slice(0, 10);
    box.hidden = false;
    box.innerHTML = hits.length
      ? hits.map(m => {
        const gs = gmems.get(m.id) || [];
        return `<button class="sgaddrow" data-mid="${m.id}">＋ ${esc(m.name)}${gs.length ? `<i>${esc(gs.join(' / '))}</i>` : ''}${sameEvent.has(m.id) ? '<i class="same">本场</i>' : ''}</button>`;
      }).join('')
      : '<p class="hint">没这个人 — 先去偶像页建一个，再回来勾。</p>';
  };
  $('#sgAdd').oninput = e => paintAdd(e.target.value);
  $('#sgAddList').addEventListener('click', e => {
    const row = e.target.closest('[data-mid]');
    if (!row) return;
    const id = Number(row.dataset.mid);
    const m = all.find(x => x.id === id);
    if (!m) return;
    pool.push({ member_id: id, name: m.name, status: 'present' });
    poolIds.add(id);
    checked.add(id);
    paintPick();
    paintAdd($('#sgAdd').value);
  });

  $('#sgOk').onclick = async () => {
    const mids = $$('#sgPick input[type=checkbox]:checked')
      .filter(x => !x.disabled).map(x => Number(x.value));
    const items = a.setlist.map(s => ({
      song_id: s.song_id, note: s.note, member_ids: songMids(s, a),
    }));

    if (!editing) {
      const sel = $('#sgSel').value;
      if (!sel) return toast('先选一首曲目');
      let song = null;
      if (sel === '__new') {
        const title = $('#sgNew').value.trim();
        if (!title) return toast('填个曲名');
        song = await api('/api/songs', { method: 'POST', body: { title, group_id: a.group_id || null } });
      } else {
        song = lib.find(s => String(s.id) === sel);
      }
      if (!song) return toast('曲目没找到');
      items.push({ song_id: song.id, note: null, member_ids: mids });
      const r = await api(`/api/appearances/${a.id}/setlist`, { method: 'PUT', body: { items } });
      closeModal();
      await refresh();
      await openEvent(S.detail.id, { anchor: i });
      toast(`已添加曲目：${songName(song)}${r?.roster > 0 ? ` · ${rosterLabel(a)} ${r.roster} 人` : ''}`);
      return;
    }

    const title = $('#sgTitle').value.trim();
    if (!title) return toast('填个歌名');
    const singer = $('#sgSinger').value.trim();
    const sel = $('#sgSel').value;
    let songId = 0, touched = false;
    if (sel === '__new') {
      const song = await api('/api/songs', {
        method: 'POST', body: { title, singer: singer || null, group_id: a.group_id || null },
      });
      songId = song.id;
      touched = true;
    } else {
      songId = Number(sel || cur?.song_id || 0);
      if (!songId) return toast('先选一首曲目');
      const src = lib.find(s => s.id === songId) || cur || {};
      // 改了歌名 / 原唱 = 改曲目库里的这条，别的地方也会跟着变
      if (title !== String(src.title || '').trim() || singer !== String(src.singer || '').trim()) {
        await api('/api/songs/' + songId, { method: 'PATCH', body: { title, singer: singer || null } });
        touched = true;
      }
    }
    items[n] = { song_id: songId, note: cur.note, member_ids: mids };
    const r = await api(`/api/appearances/${a.id}/setlist`, { method: 'PUT', body: { items } });
    closeModal();
    if (touched) await refresh();
    await openEvent(S.detail.id, { anchor: i });
    toast(`已保存：${title}${r?.roster > 0 ? ` · ${rosterLabel(a)} ${r.roster} 人` : ''}`);
  };
}

/* 个人里程碑要指名是谁，而且可以一次好几位（两人同时毕业、整团初披露）。
   本场出席的排最前（毕业 / 初披露多半就发生在这场的人里），全体偶像兜底 ——
   刚出道、还没进出席名单的人也选得到。277 个人不能平铺，套一层搜索框。 */
function msMemberPicks(a, sel = []) {
  const here = new Set((sel || []).map(Number));
  // 「本场出席」取整场所有环节的名单并集：要毕业 / 刚披露的人多半在别的环节上台
  const att = [], seen = new Set();
  (S.detail?.appearances || []).forEach(x => (x.attendance || []).forEach(m => {
    if (m.status === 'absent' || seen.has(m.member_id)) return;
    seen.add(m.member_id);
    att.push({ member_id: m.member_id, name: m.name });
  }));
  const rest = (S.data.members || []).filter(m => !seen.has(m.id));
  const gmems = memberGroupNames();
  const chip = (id, name) => {
    const gs = gmems.get(Number(id)) || [];
    const n = [name, gs.join(' ')].join(' ').toLowerCase();
    return `<label data-n="${esc(n)}" data-nm="${esc(name)}"><input type="checkbox" value="${id}" ${here.has(Number(id)) ? 'checked' : ''}>${esc(name)}${gs.length ? `<i class="mn">${esc(gs.join(' / '))}</i>` : ''}</label>`;
  };
  const byName = (list, nameOf) => list.slice()
    .sort((x, y) => String(nameOf(x)).localeCompare(String(nameOf(y)), 'zh'));
  const block = (title, arr, idOf, nameOf) => arr.length
    ? `<div class="pickgroup"><div class="pgtitle">${title}</div><div class="pick">${arr.map(m => chip(idOf(m), nameOf(m))).join('')}</div></div>`
    : '';
  return block('本场出席', byName(att, m => m.name), m => m.member_id, m => m.name)
    + block('其他偶像', byName(rest, m => m.name), m => m.id, m => m.name);
}

/* 编辑单条参演：改类型（团体 / 个人 / 特别演出）、名字、时段、备注。
   拼盘里常有单人偶像上阵、或者 OCR 把名字认错，都从这里手改。 */
function actEditDialog(i) {
  const a = S.detail.appearances[i];
  const cur0 = actKind(a);
  const has = a.attendance.length || a.setlist.length || a.costume_id;
  const opt = (k) => `<label><input type="radio" name="akind" value="${k}" ${cur0 === k ? 'checked' : ''}>${KIND_NAME[k]}</label>`;
  openModal(`<h3>编辑参演</h3>
    <div class="field"><label>类型</label>
      <div class="pick" id="kseg">${opt('group')}${opt('solo')}${opt('special')}</div>
    </div>
    <div class="field" id="fGrp"><label>团体</label>
      <select id="eGrp">
        ${a.group_id ? '' : '<option value="">（先选一个团体）</option>'}
        ${S.data.groups.map(g =>
        `<option value="${g.id}" ${g.id === a.group_id ? 'selected' : ''}>${esc(g.name)}</option>`).join('')}
      </select>
    </div>
    <div class="field" id="fName"><label>名称</label>
      <input id="eName" value="${esc(a.group_name || '')}" placeholder="例：织织Kaori">
    </div>
    <div class="field" id="fTags"><label>特别演出细分（可多选）</label>${spTagPicks(spTagsOf(a))}</div>
    <div class="field" id="fMs"><label>里程碑（可多选）</label>${msTagPicks(spTagsOf(a))}</div>
    <div class="field" id="fMsWho" hidden><label>对应的偶像（可多选）</label>
      <input id="eMsQ" placeholder="搜索偶像名 / 团体名">
      <div class="mspick">
        <div id="eMsList" class="mspick-list">
          ${msMemberPicks(a, a.ms_member_ids || (a.ms_member_id ? [a.ms_member_id] : []))}
        </div>
      </div>
      <p class="hint" id="eMsHint"></p>
    </div>
    <div class="grid2">
      <div class="field"><label>时段</label><input id="eSlot" value="${esc(a.slot_time || '')}" placeholder="14:00–14:15"></div>
      <div class="field"><label>备注</label><input id="eNote" value="${esc(a.note || '')}"></div>
    </div>
    <p class="hint" id="eHint"></p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="eOk">保存</button>
    </div>`);

  // 勾了个人里程碑才需要指名是谁；没勾就把选人区收起来，省得看着像必填
  const msSelIds = () => $$('#eMsList input[type=checkbox]').filter(x => x.checked).map(x => Number(x.value));
  const syncMsWho = () => {
    const picked = $$('#eMsList label').filter(l => $('input', l).checked).map(l => l.dataset.nm);
    $('#eMsHint').textContent = picked.length
      ? `已选 ${picked.length} 位：${picked.join('、')}`
      : '还没选 —— 勾了个人里程碑就得指名至少一位。';
  };
  $('#eMsQ').oninput = e => {
    const q = e.target.value.trim().toLowerCase();
    $$('#eMsList label').forEach(l => { l.hidden = !!q && !(l.dataset.n || '').includes(q); });
    // 整块都搜不到就跟着收起来，别留一堆空标题
    $$('#eMsList .pickgroup').forEach(g => {
      g.hidden = ![...g.querySelectorAll('label')].some(l => !l.hidden);
    });
  };
  $('#eMsList').onchange = syncMsWho;
  const syncMs = () => {
    const k = $('#kseg input:checked').value;
    // 团体里程碑只对团体环节成立：换成个人 / 特别演出时连勾选一起取消
    $$('#msTags label[data-grp="g"]').forEach(l => {
      l.hidden = k !== 'group';
      if (l.hidden) $('input', l).checked = false;
    });
    $('#fMsWho').hidden = !PERSON_MS.some(t => $(`#msTags input[value="${t}"]`)?.checked);
    syncMsWho();
  };
  const sync = () => {
    const k = $('#kseg input:checked').value;
    $('#fGrp').hidden = k !== 'group';
    $('#fName').hidden = k === 'group';
    $('#fTags').hidden = k !== 'special';
    syncMs();
    $('#eHint').textContent = k === 'group'
      ? '团体参演带出席名单、曲目和服装。首演、解散前最后一场从下面勾里程碑。'
      : (cur0 === 'group' && has
        ? '改成' + KIND_NAME[k] + '后只占时间表里的一个位置，保存时会清空这一档原有的演出人员、曲目与服装绑定。'
        : KIND_NAME[k] + '在时间表里占一个位置，能记演出人员和曲目。'
        + (k === 'special' ? '细分标签可多选。' : ''));
  };
  $('#kseg').onchange = sync;
  $('#msTags').onchange = syncMs;
  bindSpTagPicks($('#spTags'));
  sync();

  $('#eOk').onclick = async () => {
    const kind = $('#kseg input:checked').value;
    const body = {
      kind, slot_time: $('#eSlot').value.trim() || null, note: $('#eNote').value.trim() || null,
    };
    // SP 细分只在特别演出下有意义，里程碑三类环节都能勾（初披露 / 毕业不一定是 SP）
    const ms = pickedSpTags($('#msTags'));
    const needWho = PERSON_MS.some(t => ms.includes(t));
    const whoIds = msSelIds();
    if (needWho && !whoIds.length) return toast('勾了个人里程碑，先选至少一位偶像');
    body.sp_tags = [...(kind === 'special' ? pickedSpTags($('#spTags')) : []), ...ms];
    body.ms_member_ids = needWho ? whoIds : [];
    if (cur0 === 'group' && has) {
      const changeGroup = kind === 'group' && Number($('#eGrp').value) !== a.group_id;
      if (kind !== 'group' || changeGroup) {
        if (!confirm(`这一档已有出席名单 / 曲目 / 服装，换成${KIND_NAME[kind]}${changeGroup ? '或别的团体' : ''}会清空它们，继续？`)) return;
      }
    }
    if (kind === 'group') {
      body.group_id = Number($('#eGrp').value);
      if (!body.group_id) return toast('先选一个团体');
    } else {
      const name = $('#eName').value.trim();
      if (!name) return toast('填个名称');
      body.label = name;
    }
    closeModal();
    await api('/api/appearances/' + a.id, { method: 'PATCH', body });
    await openEvent(S.detail.id);
  };
}

async function addActDialog() {
  const used = new Set(S.detail.appearances.map(a => a.group_id).filter(Boolean));
  const avail = S.data.groups.filter(g => !used.has(g.id));
  openModal(`<h3>添加参演</h3>
    ${avail.length
      ? `<div class="pick" id="grpPick">${avail.map(g => `<label><input type="checkbox" value="${g.id}">${esc(g.name)}</label>`).join('')}</div>`
      : '<p class="hint">所有团体都已在本场了。</p>'}
    <div class="spbox">
      <label class="checkline"><input type="checkbox" id="spOn"> 另外加一条不属于团体的演出（单人偶像 / 生日 sp）</label>
      <div id="spFields" hidden>
        <div class="field"><label>类型</label>
          <div class="pick" id="spKind">
            <label><input type="radio" name="spk" value="solo" checked>个人</label>
            <label><input type="radio" name="spk" value="special">特别演出</label>
          </div>
        </div>
        <div class="field" id="spTagField" hidden><label>细分（可多选）</label>${spTagPicks()}</div>
        <div class="grid2">
          <div class="field"><label>名称</label><input id="spName" placeholder="例：织织Kaori / 麒麟生日sp"></div>
          <div class="field"><label>时段</label><input id="spTime" placeholder="19:30–20:30"></div>
        </div>
        <p class="hint" id="spHint">在时间表里占一个位置；建成后能记演出人员和曲目。</p>
      </div>
    </div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="actOk">添加</button>
    </div>`);
  $('#spOn').onchange = e => { $('#spFields').hidden = !e.target.checked; };
  const spKindSync = () => {
    $('#spTagField').hidden = $('#spKind input:checked').value !== 'special';
  };
  $('#spKind').onchange = spKindSync;
  bindSpTagPicks($('#spTags'));
  $('#actOk').onclick = async () => {
    const ids = avail.length ? $$('#grpPick input[type=checkbox]:checked').map(x => Number(x.value)) : [];
    for (const gid of ids) await api(`/api/events/${S.detail.id}/appearances`, { method: 'POST', body: { group_id: gid } });
    if ($('#spOn').checked) {
      const label = $('#spName').value.trim();
      if (!label) return toast('填个名称');
      const kind = $('#spKind input:checked').value;
      const body = { kind, label, slot_time: $('#spTime').value.trim() || null };
      if (kind === 'special') body.sp_tags = pickedSpTags($('#spTags'));
      await api(`/api/events/${S.detail.id}/appearances`, { method: 'POST', body });
    }
    if (!ids.length && !$('#spOn').checked) return toast('没有选中任何内容');
    closeModal(); openEvent(S.detail.id);
  };
}

/* ---------------- 弹窗 ---------------- */

function openModal(html, cls = '') {
  const m = $('#modal');
  m.className = 'modal' + (cls ? ' ' + cls : '');
  m.innerHTML = html;
  $('#modalWrap').hidden = false;
  $$('[data-close]', m).forEach(b => b.onclick = closeModal);
}
function closeModal() { $('#modalWrap').hidden = true; $('#modal').innerHTML = ''; }
$('#modalWrap').addEventListener('click', e => { if (e.target.id === 'modalWrap') closeModal(); });

$('#newEventBtn').onclick = () => openEventForm(null);

/* 票档：无料 / 收费，收费按四类票记价格。label 用统一写法，识图读进来的旧写法（前売 / 当日 / 票务）归到对应类 */
const TICKET_KINDS = [
  { key: 'presale', label: '预售/早料' },
  { key: 'vip', label: 'VIP票' },
  { key: 'svip', label: 'SVIP票' },
  { key: 'normal', label: '普通票' },
];

function ticketKindOf(text) {
  const s = String(text || '');
  if (/svip/i.test(s)) return 'svip';
  if (/vip/i.test(s)) return 'vip';
  if (/预售|預售|早料|早鸟|早鳥|前売|前售/.test(s)) return 'presale';
  if (/普通|当日|现场|現場|一般|票务|票務|价格|價格|票价|票價|全价|全價|单日|通票/.test(s)) return 'normal';
  return null;
}

function openEventForm(ev) {
  const isEdit = !!ev;
  const d = ev || { date: ymd(new Date()), title: '', open_time: '', start_time: '', ticket_url: '', note: '', venue: null };
  const selected = new Set((ev?.appearances || []).map(a => a.group_id));
  const tks = ev?.tickets || [];
  const prices = {};
  let freeLabel = '';
  let anyPaid = false;
  tks.forEach(t => {
    const price = String(t.price ?? '').trim();
    if (price !== '' && Number(price) === 0) { freeLabel = freeLabel || String(t.label || '').trim(); return; }
    const k = ticketKindOf(t.label);
    if (k && prices[k] == null) prices[k] = price;
    if (price) anyPaid = true;
  });
  const freeMode = !anyPaid && tks.length > 0;
  openModal(`
    <h3>${isEdit ? '编辑演出' : '新建演出'}</h3>
    <div class="grid2">
      <div class="field"><label>日期</label><input type="date" id="f-date" value="${d.date}"></div>
      <div class="field"><label>会场</label><input id="f-venue" list="venueList" value="${esc(d.venue?.name || '')}" placeholder="输入名称自动匹配">
        <datalist id="venueList">${S.data.venues.map(v => `<option value="${esc(v.name)}">`).join('')}</datalist></div>
    </div>
    <div class="field"><label>标题</label><input id="f-title" value="${esc(d.title)}" placeholder="例：MIX UP LIVE!! vol.6"></div>
    <div class="grid2">
      <div class="field"><label>开场</label><input id="f-open" value="${esc(d.open_time || '')}" placeholder="17:30"></div>
      <div class="field"><label>开演</label><input id="f-start" value="${esc(d.start_time || '')}" placeholder="18:00"></div>
    </div>
    <div class="field"><label>票价</label>
      <div class="pick" id="f-mode">
        <label><input type="radio" name="pmode" value="paid" ${freeMode ? '' : 'checked'}>收费</label>
        <label><input type="radio" name="pmode" value="free" ${freeMode ? 'checked' : ''}>无料</label>
      </div>
    </div>
    <div class="field" id="f-kinds" ${freeMode ? 'hidden' : ''}>
      <label>票档 · 勾上再填价格</label>
      <div class="tklist">${TICKET_KINDS.map(k => `<div class="tkrow">
        <label><input type="checkbox" data-tk="${k.key}" ${prices[k.key] != null ? 'checked' : ''}>${esc(k.label)}</label>
        <input class="tkp" data-price="${k.key}" value="${esc(prices[k.key] ?? '')}" placeholder="价格" ${prices[k.key] != null ? '' : 'hidden'}>
      </div>`).join('')}</div>
    </div>
    <div class="grid2">
      <div class="field"><label>票务链接</label><input id="f-ticket" value="${esc(d.ticket_url || '')}" placeholder="https://"></div>
      <div class="field"><label>备注</label><input id="f-note" value="${esc(d.note || '')}"></div>
    </div>
    <div class="field"><label>活动官宣链接（可选）</label>
      <input id="f-announce" value="${esc(d.announce_url || '')}" placeholder="主办方发布的活动官宣微博，用来补齐同台团体"></div>
    <div class="field"><label>参演团体</label>
      <div class="pick" id="f-groups">${S.data.groups.map(g => `<label><input type="checkbox" value="${g.id}" ${selected.has(g.id) ? 'checked' : ''}>${esc(g.name)}</label>`).join('')}</div>
    </div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="saveEvent">${isEdit ? '保存' : '创建'}</button>
    </div>`);
  const isFreeMode = () => $('#modal input[name=pmode]:checked')?.value === 'free';
  $('#f-mode').onchange = () => { $('#f-kinds').hidden = isFreeMode(); };
  $$('#modal input[data-tk]').forEach(ck => {
    ck.onchange = () => {
      const inp = $(`#modal input[data-price="${ck.dataset.tk}"]`);
      inp.hidden = !ck.checked;
      if (ck.checked) inp.focus();
    };
  });
  $('#saveEvent').onclick = async () => {
    const body = {
      date: $('#f-date').value, title: $('#f-title').value.trim(),
      venue_name: $('#f-venue').value.trim(),
      open_time: $('#f-open').value.trim() || null,
      start_time: $('#f-start').value.trim() || null,
      ticket_url: $('#f-ticket').value.trim() || null,
      note: $('#f-note').value.trim() || null,
      announce_url: $('#f-announce').value.trim() || null,
      group_ids: $$('#f-groups input:checked').map(x => Number(x.value)),
    };
    if (!body.date || !body.title) return toast('日期与标题必填');
    if (isFreeMode()) {
      body.tickets = [{ label: freeLabel || '无料', price: '0' }];
    } else {
      const tickets = [];
      for (const k of TICKET_KINDS) {
        const ck = $(`#modal input[data-tk="${k.key}"]`);
        if (!ck || !ck.checked) continue;
        const v = $(`#modal input[data-price="${k.key}"]`).value.trim();
        if (!/^\d+(\.\d+)?$/.test(v)) return toast(`「${k.label}」还没填价格`);
        tickets.push({ label: k.label, price: v });
      }
      body.tickets = tickets;
    }
    const saved = isEdit
      ? await api('/api/events/' + ev.id, { method: 'PUT', body })
      : await api('/api/events', { method: 'POST', body });
    closeModal(); await refresh();
    openEvent(saved.id);
    toast(isEdit ? '已保存' : '已创建');
  };
}

/* ---------------- 团体 ---------------- */

function renderGroups() {
  const box = $('#groupList');
  if (!S.data.groups.length) {
    S.gid = null;
    box.innerHTML = '<div class="glist-title">团体 · 0</div><p class="empty">还没有团体</p>';
    const detail = $('#groupDetail');
    detail.innerHTML = `<div class="gd-empty">
      <svg width="34" height="34" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M12 2L14.1 9.9L22 12L14.1 14.1L12 22L9.9 14.1L2 12L9.9 9.9Z" fill="#FBD3DE"/>
      </svg>
      <p>还没有团体</p>
      <span>建团体时把官博链接填上，成员和整月行程可以一键导入。</span>
      <button class="btn solid" data-firstgroup>＋ 新建团体</button>
    </div>`;
    detail.onclick = e => { if (e.target.closest('[data-firstgroup]')) groupForm(null); };
    return;
  }
  const active = S.data.groups.filter(g => g.status === 'active').length;
  const list = S.gfav ? S.data.groups.filter(g => g.favorite) : S.data.groups;
  // 默认只看喜欢：进来先选中喜欢里的第一个；没有喜欢的退回全部的第一个。
  // 手动切筛选后当前团若被筛掉，挪到第一个能看到的；列表为空则保持原详情不动
  if (!S.gid) S.gid = (list[0] || S.data.groups[0]).id;
  else if (list.length && !list.some(g => g.id === S.gid)) S.gid = list[0].id;
  box.innerHTML = `<div class="glist-head">
      <span class="glist-title">团体 · ${list.length}</span>
      <button class="mini heart ${S.gfav ? 'on' : ''}" data-gfavonly
        title="${S.gfav ? '正在只显示喜欢的团体，点一下看全部' : '只显示喜欢的团体'}">${S.gfav ? '♥' : '♡'} 只看喜欢</button>
    </div>` +
    (list.map(g => {
      const on = S.gid === g.id;
      return `<button class="gitem ${on ? 'on' : ''}" data-gid="${g.id}" style="--c:${g.color}">
        <i class="gbar"></i>
        <span class="gcol">
          <span class="gname">${esc(g.name)}</span>
          <span class="gsub">${g.members.length} 名成员${g.formed_on ? ' · ' + g.formed_on.slice(0, 7).replace('-', '.') + ' 结成' : ''}</span>
        </span>
        ${g.favorite ? '<i class="gstar" title="已喜欢">♥</i>' : ''}
      </button>`;
    }).join('') || `<p class="empty">还没有喜欢的团体<br><span>打开某个团体的详情，点右上「♡ 喜欢」</span></p>`) +
    `<div class="gfoot">${S.gfav ? `喜欢 ${list.length} 个 · ` : ''}共 ${S.data.groups.length} 个团体 · ${active} 个现役</div>`;
  if (S.gid) renderGroupDetail(S.gid);
}

$('#groupList').addEventListener('click', e => {
  if (e.target.closest('[data-gfavonly]')) {
    S.gfav = !S.gfav;
    return renderGroups();
  }
  const b = e.target.closest('[data-gid]');
  if (!b) return;
  S.gid = Number(b.dataset.gid);
  renderGroups();
});

const LINK_LABEL = { x: 'X (Twitter)', twitter: 'X (Twitter)', instagram: 'Instagram', youtube: 'YouTube', site: '官方サイト', hp: '官网' };

function linkRow(raw) {
  let links = {};
  try { links = JSON.parse(raw || '{}') || {}; } catch { }
  const items = Object.entries(links).filter(([, v]) => typeof v === 'string' && /^https?:/i.test(v));
  if (!items.length) return '';
  return `<div class="glinks"><span class="lbl">链接</span>${items.map(([k, v]) =>
    `<a href="${esc(v)}" target="_blank" rel="noreferrer">${esc(LINK_LABEL[k.toLowerCase()] || k)}</a>`).join('')}</div>`;
}

async function deleteGroupDialog(g) {
  const c = g.counts || {};
  const rowsHtml = [
    [c.appearances, '场参演记录', '会在这些演出里一并移除'],
    [c.memberships, '名成员任期', '成员本身保留，只是脱离这个团'],
    [c.songs, '首曲目', ''],
    [c.costumes, '套服装', c.photos ? `含 ${c.photos} 张照片` : ''],
  ].filter(([n]) => Number(n) > 0)
    .map(([n, label, hint]) => `<li><b>${n}</b> ${label}${hint ? `<i>${hint}</i>` : ''}</li>`)
    .join('');

  openModal(`<h3>删除团体</h3>
    <p class="delname">${esc(g.name)}</p>
    ${rowsHtml ? `<ul class="delist">${rowsHtml}</ul>` : '<p class="hint">这个团还没有任何关联数据。</p>'}
    <p class="hint">${Number(c.photos) > 0 ? '照片文件会一起从磁盘删掉。' : ''}删除后无法撤销。</p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn danger" id="gDelOk">删除</button>
    </div>`);

  $('#gDelOk').onclick = async () => {
    const btn = $('#gDelOk');
    btn.disabled = true;
    try {
      const r = await api('/api/groups/' + g.id, { method: 'DELETE' });
      closeModal();
      S.gid = null;                       // 指向已删的团会让详情 404
      await refresh();
      renderGroups();
      const n = (r.deleted && r.deleted.appearances) || 0;
      toast(`已删除「${g.name}」${n ? `，移除 ${n} 场参演` : ''}`);
    } finally {
      btn.disabled = false;
    }
  };
}

// 白色 / 银色 / 浅粉 / 黄这类浅应援色在纸色底上看不出边：条要描边、名字转深色
function isPaleColor(hex) {
  const h = (hex || '').replace('#', '');
  if (h.length < 6) return false;
  const [r, g, b] = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.7;
}

// 成员任期时间线：横轴时间、每行一人，条用应援色（未设为灰），毕业/暂休也在图上
// 没填加入日期的成员用 fallbackDate（团体结成日 / 首场演出）顶上，保证图能画出来
function memberTimeline(memberships, fallbackDate) {
  if (!memberships.length) return '';
  const today = ymd(new Date());
  const pt = s => (s ? Date.parse(s) : null);
  const now = pt(today);
  let fb = pt(fallbackDate);
  if (!fb || fb > now) fb = now - 365 * 86400000;      // 兜底日期在未来（如未办的首演）：退到一年前
  const startOf = m => pt(m.joined_on) || fb;
  const rows = [...memberships]
    .sort((a, b) => (a.joined_on || '9999') < (b.joined_on || '9999') ? -1 : 1);
  let t0 = Math.min(...rows.map(startOf));
  const t1 = Math.max(now, ...rows.map(m => pt(m.left_on) || 0));
  if (!isFinite(t0) || !isFinite(t1) || t1 <= t0) return '';

  const W = 780, padL = 92, padR = 10, top = 14, rowH = 17, axisH = 20;
  const H = top + rows.length * rowH + axisH;
  const x = t => padL + (t - t0) / (t1 - t0) * (W - padL - padR);

  let grid = '';
  for (let y = new Date(t0).getFullYear(); y <= new Date(t1).getFullYear(); y++) {
    const t = Date.parse(`${y}-01-01`);
    if (t <= t0 || t >= t1) continue;
    grid += `<line x1="${x(t)}" y1="${top - 4}" x2="${x(t)}" y2="${H - axisH}" stroke="#F0DFD6" stroke-width="1"/>
      <text x="${x(t)}" y="${H - 6}" font-size="9" fill="#B9A5B0" text-anchor="middle">${y}</text>`;
  }

  const bars = rows.map((m, i) => {
    let a = Math.max(Math.min(startOf(m), t1), t0);
    let b = Math.max(pt(m.left_on) || t1, a);
    b = Math.min(b, t1);
    if (b - a < 86400000) b = Math.min(a + 30 * 86400000, t1);   // 窗口边缘：给个可见的短条
    const c = m.member_color || '#C9C0C6';
    const pale = isPaleColor(c);
    const label = m.name.length > 8 ? m.name.slice(0, 8) + '…' : m.name;
    const status = m.left_on ? '已离团' : ['graduated', 'hiatus'].includes(m.status) ? '暂休/毕业' : '现役';
    return `<text x="${padL - 6}" y="${top + i * rowH + rowH / 2 + 3}" font-size="9.5" fill="${pale ? '#3B2F3D' : c}" text-anchor="end">${esc(label)}</text>
      <rect x="${x(a)}" y="${top + i * rowH}" width="${Math.max(x(b) - x(a), 2)}" height="${rowH - 6}" rx="4" fill="${c}"${pale ? ' stroke="#B9A6AF" stroke-width="1"' : ''}>
        <title>${esc(m.name)}　${m.joined_on || '？'} → ${m.left_on || '至今'}（${status}${m.role ? ' · ' + m.role : ''}）</title>
      </rect>`;
  }).join('');

  return `<p class="msub">任期时间线</p>
    <div class="tl-wrap"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="成员任期时间线">${grid}${bars}</svg></div>
    <p class="tl-legend"><i style="background:#C9C0C6"></i>未设应援色 · 灰条到今天 = 还在团里 · 色名/颜色在「编辑任期」的下拉框里选</p>`;
}

function memberTail(m) {  if (m.left_on) return `${m.joined_on || ''} → ${m.left_on}`;
  if (m.joined_on) return `${m.joined_on} —`;
  return (m.note || '').replace(/^微博\s*/, '');
}

/* ---------------- 团体图片：团徽 / 公式照 / 其它 ---------------- */
const GROUP_IMG_KIND = { logo: '团徽', photocard: '公式照', photo: '图片' };

/* 卡片只用缩略图（长边 640），点开看大图时才读原图 */
const imgThumb = x => `/photos/${encodeURIComponent(x.thumb || x.path)}`;
const imgFull = x => `/photos/${encodeURIComponent(x.path)}`;

function fmtSize(n) {
  if (!n) return '';
  return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
}

function groupMedia(g) {
  const imgs = g.images || [];
  const cards = imgs.map(x => {
    const cap = x.kind === 'photocard'
      ? `<span class="gcap${x.member_id ? '' : ' dim'}">${esc(x.member_name || '未关联')}</span>`
      : (x.caption ? `<span class="gcap">${esc(x.caption)}</span>` : '');
    return `<button class="gcard ${x.kind}" data-imgview="${x.id}" title="${esc([GROUP_IMG_KIND[x.kind] || '图片', x.width ? x.width + '×' + x.height : '', fmtSize(x.bytes), x.caption || ''].filter(Boolean).join(' · '))}">
      <img src="${imgThumb(x)}" alt="" loading="lazy">
      <span class="gtag">${GROUP_IMG_KIND[x.kind] || '图片'}</span>${cap}
    </button>`;
  }).join('');
  const n = imgs.length;
  return `<div class="gmedia">
    <div class="gmedia-h">
      <h4>团体图片${n ? `<span class="gmedia-n">${n} 张 · ${imgs.filter(x => x.kind === 'logo').length} 个团徽</span>` : ''}</h4>
      <span class="spacer"></span>
      <button class="mini" data-imgnav>从导航页取图</button>
      <button class="mini" data-imgadd>上传图片</button>
    </div>
    ${n
      ? `<div class="gmedia-grid">${cards}<button class="gcard add" data-imgadd title="添加图片">＋</button></div>`
      : `<button class="gmedia-empty" data-imgadd>＋ 添加团徽 / 公式照 / 其它图片</button>`}
  </div>`;
}

/* 点图先看大图，要看细节再「查看原图」，改信息走「编辑」 */
function imgViewDialog(g, img) {
  openModal(`<div class="imgview"><img src="${imgFull(img)}" alt=""></div>
    <p class="imgview-meta">
      <b>${esc(GROUP_IMG_KIND[img.kind] || '图片')}</b>
      ${img.width ? `<span>${img.width}×${img.height}</span>` : ''}
      ${img.bytes ? `<span>${fmtSize(img.bytes)}</span>` : ''}
      ${img.kind === 'photocard' ? `<span>${esc(img.member_name || '未关联成员')}</span>` : ''}
      ${img.caption ? `<span>${esc(img.caption)}</span>` : ''}
      ${img.source === 'url' ? '<span>来自导航博</span>' : ''}
    </p>
    <div class="modal-actions">
      <button class="btn ghost" data-imgopen>查看原图</button>
      <span class="spacer"></span>
      <button class="btn ghost" data-close>关闭</button>
      <button class="btn solid" data-imgeditview>编辑</button>
    </div>`, 'wide');
  $('[data-imgopen]').onclick = () => window.open(imgFull(img), '_blank');
  $('[data-imgeditview]').onclick = () => { closeModal(); imgEditDialog(g, img); };
}

/* 公式照关联成员：只列本团任期里的人 */
function imgMemberOpts(g, cur) {
  const list = (g.memberships || []).map(m =>
    `<option value="${m.member_id}" ${Number(cur) === m.member_id ? 'selected' : ''}>${esc(m.name)}${m.left_on ? '（已离团）' : ''}</option>`).join('');
  return `<option value="">不关联</option>${list}`;
}

function imgKindSelect(cur) {
  return `<select id="giKind">${Object.entries(GROUP_IMG_KIND)
    .map(([k, v]) => `<option value="${k}" ${cur === k ? 'selected' : ''}>${v}</option>`).join('')}</select>`;
}

/* 上传：一次可以传一批，只定类型；成员 / 说明这类个体信息传完在「编辑」里逐张加 */
function imgAddDialog(g) {
  openModal(`<h3>上传图片 · ${esc(g.name)}</h3>
    <div class="field"><label>图片<span class="hint">可多选</span></label>
      <input type="file" id="giFile" accept="image/*" multiple></div>
    <div class="field"><label>类型</label>${imgKindSelect('photo')}</div>
    <div class="field"><label>说明<span class="hint">只对单张生效，可不填</span></label>
      <input id="giCap" placeholder="例：2026 夏季公式照"></div>
    <p class="hint" id="giTip"></p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="giOk">上传</button>
    </div>`);
  const k = $('#giKind'), tip = $('#giTip');
  const sync = () => {
    tip.textContent = k.value === 'logo' ? '团徽可以存多张，传新的不会顶掉旧的。'
      : k.value === 'photocard' ? '传完点开图片，可以逐张关联成员、补说明。'
        : '合影、官宣图、活动照都可以放这里。';
  };
  k.onchange = sync; sync();
  $('#giOk').onclick = async () => {
    const files = [...($('#giFile').files || [])];
    if (!files.length) return toast('先选图片');
    const btn = $('#giOk');
    btn.disabled = true; btn.textContent = '上传中…';
    let bad = 0;
    for (const f of files) {
      const fd = new FormData();
      fd.append('file', f);
      fd.append('kind', k.value);
      fd.append('caption', files.length > 1 ? '' : $('#giCap').value.trim());
      try { await api(`/api/groups/${g.id}/images`, { method: 'POST', body: fd }); }
      catch (e) { bad++; }
    }
    btn.disabled = false; btn.textContent = '上传';
    closeModal();
    await refresh();
    await renderGroupDetail(g.id);
    const ok = files.length - bad;
    toast(bad ? `存入 ${ok} / ${files.length} 张，${bad} 张打不开` : `已存入 ${ok} 张，点开图片可编辑`);
  };
}

function imgEditDialog(g, img) {
  openModal(`<h3>编辑图片</h3>
    <div class="imgpreview"><img src="${imgThumb(img)}" alt="">
      <span class="imgsize">${[img.width ? img.width + '×' + img.height : '', fmtSize(img.bytes)].filter(Boolean).join(' · ')}</span></div>
    <div class="grid2">
      <div class="field"><label>类型</label>${imgKindSelect(img.kind)}</div>
      <div class="field"><label>关联成员<span class="hint">仅公式照</span></label>
        <select id="giMember" ${img.kind === 'photocard' ? '' : 'disabled'}>${imgMemberOpts(g, img.member_id)}</select></div>
    </div>
    <div class="field"><label>说明</label><input id="giCap" value="${esc(img.caption || '')}"></div>
    <div class="modal-actions">
      <button class="btn danger" id="giDel">删除这张</button>
      <span class="spacer"></span>
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="giOk">保存</button>
    </div>`);
  const k = $('#giKind'), m = $('#giMember');
  k.onchange = () => { m.disabled = k.value !== 'photocard'; };
  $('#giOk').onclick = async () => {
    await api(`/api/groups/${g.id}/images/${img.id}`, {
      method: 'PATCH',
      body: { kind: k.value, member_id: m.disabled ? null : (m.value || null), caption: $('#giCap').value.trim() },
    });
    closeModal(); await refresh(); await renderGroupDetail(g.id); toast('已保存');
  };
  $('#giDel').onclick = async () => {
    if (!confirm('删掉这张图片？')) return;
    await api(`/api/groups/${g.id}/images/${img.id}`, { method: 'DELETE' });
    closeModal(); await refresh(); await renderGroupDetail(g.id); toast('已删除');
  };
}

/* 从导航博把图搬进来：批量勾选，只定类型；成员关联在导入后逐张点开设 */
async function imgNavDialog(g) {
  let d;
  try { d = await api(`/api/groups/${g.id}/nav-images`); }
  catch (e) { return toast('取不到导航博的图片'); }
  if (!d.urls || !d.urls.length) return toast('这条导航博里没有图片');
  const done = new Set(d.imported || []);
  const fresh = d.urls.filter(u => !done.has(u)).length;
  openModal(`<h3>从导航页取图</h3>
    <p class="hint">${d.post ? esc((d.post.posted_at || '导航博').slice(0, 16)) : '最近一条导航博'} 里共 ${d.urls.length} 张图，勾选后按原图存进本团${done.size ? `（${done.size} 张已导入）` : ''}。</p>
    <div class="navpics">${d.urls.map((u, n) => `<label class="navpic${done.has(u) ? ' dim' : ''}">
        <input type="checkbox" value="${n}" ${done.has(u) ? 'disabled' : ''}>
        <img src="/api/img?t=1&url=${encodeURIComponent(u)}" alt="" loading="lazy">
        ${done.has(u) ? '<i>已导入</i>' : ''}
      </label>`).join('')}</div>
    <div class="field"><label>导入为</label>${imgKindSelect('photocard')}</div>
    <p class="hint">成员关联、说明在导入后点开图片逐张设。</p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="giOk">导入选中</button>
    </div>`);
  const k = $('#giKind');
  $('#giOk').onclick = async () => {
    const picks = $$('.navpic input:checked').map(x => d.urls[Number(x.value)]);
    if (!picks.length) return toast(fresh ? '先勾几张图' : '没有可导入的了');
    const btn = $('#giOk');
    btn.disabled = true;
    let ok = 0;
    for (const u of picks) {
      btn.textContent = `导入中 ${ok + 1}/${picks.length}…`;
      try {
        await api(`/api/groups/${g.id}/images/link`, { method: 'POST', body: { url: u, kind: k.value } });
        ok++;
      } catch (e) { /* 单张失败不打断，最后按成功数报 */ }
    }
    closeModal(); await refresh(); await renderGroupDetail(g.id);
    toast(ok === picks.length ? `已导入 ${ok} 张原图` : `导入 ${ok} / ${picks.length} 张，其余取不到`);
  };
}

async function renderGroupDetail(gid) {
  const g = await api('/api/groups/' + gid);
  const box = $('#groupDetail');
  const aliases = JSON.parse(g.aliases || '[]');
  const meta = [g.kana, ...aliases, g.formed_on ? `结成 ${g.formed_on}` : '', gstat(g.status)].filter(Boolean);
  const upAll = S.ahead.filter(e => e.groups.some(x => x.id === gid));
  const upcoming = upAll.slice(0, 3);
  const activeCount = g.memberships.filter(m => !m.left_on && !['graduated', 'hiatus'].includes(m.status)).length;

  box.innerHTML = `
    <div class="gd-head">
      <div>
        <h2 class="gtitle">${esc(g.name)}</h2>
        <p class="gmeta">${meta.map(m => `<span>${esc(m)}</span>`).join('')}</p>
      </div>
      <span class="spacer"></span>
      <button class="mini heart ${g.favorite ? 'on' : ''}" data-gfav="${gid}">${g.favorite ? '♥ 已喜欢' : '♡ 喜欢'}</button>
      <button class="mini" data-gedit>编辑资料</button>
      <button class="mini danger" data-gdel>删除团体</button>
    </div>

    ${(() => {
      const src = sourceFor(gid);
      const pend = g.pending || 0;
      return `<div class="gsrc ${src ? '' : 'off'}">
        <span class="gsrc-k">官博</span>
        ${src
          ? `<span class="gsrc-name">@${esc(src.screen_name || src.uid)}</span>
             <span class="gsrc-t">${src.last_sync_at ? '上次同步 ' + esc(src.last_sync_at.slice(5, 16)) : '还没同步过'}</span>`
          : '<span class="gsrc-t">未绑定，绑定后可一键导入成员与行程</span>'}
        <span class="spacer"></span>
        ${pend ? `<button class="mini accent" data-wbpending>待确认 ${pend}</button>` : ''}
        ${src ? `<button class="mini" data-wbsync="${gid}">同步</button>` : ''}
        <button class="mini" data-wblink="${gid}">贴链接</button>
        <button class="mini" data-wbbind="${gid}">${src ? '更换' : '绑定'}</button>
      </div>`;
    })()}

    ${groupMedia(g)}

    <div class="stats">
      <div class="stat rose"><b>${g.stats.shows || 0}</b><span>累计参演场次</span></div>
      <div class="stat mint"><b>${activeCount}</b><span>现役成员</span></div>
      <div class="stat butter"><b>${g.songs.length}</b><span>曲目库</span></div>
    </div>

    <div class="ggrid ggrid-one">
      <div class="gblock">
        ${(() => {
          const on = m => !m.left_on && !['graduated', 'hiatus'].includes(m.status);
          const cur = g.memberships.filter(on);
          const former = g.memberships.filter(m => !on(m));
          const tenure = m => `${m.joined_on ? m.joined_on.slice(0, 7).replace('-', '.') : '？'} → ${m.left_on ? m.left_on.slice(0, 7).replace('-', '.') : '至今'}`;
          const mrow = m => `<div class="mrow">
            <div class="mrow-top">
              <button class="linkish mname" data-idol="${m.member_id}">${esc(m.name)}</button>${colorTag(m.member_color)}
              <button class="del" data-delmb="${m.id}">×</button>
            </div>
            <button class="mdate edate" data-tenure="${m.id}" title="点此编辑加入 / 离团日期、角色与应援色">${m.role ? esc(m.role) + ' · ' : ''}${tenure(m)}</button>
          </div>`;
          return `
            <div class="mcols">
              <div class="mcol">
                <h4>现役成员 · ${cur.length}<span class="spacer"></span><button class="mini" data-addmember>添加</button></h4>
                ${cur.map(mrow).join('') || '<p class="empty-hint">暂无现役成员</p>'}
              </div>
              <div class="mcol">
                <h4>暂休 / 毕业 · ${former.length}</h4>
                ${former.map(mrow).join('') || '<p class="empty-hint">暂无</p>'}
              </div>
            </div>
            ${memberTimeline(g.memberships, g.formed_on || g.stats.first_on || null)}`;
        })()}
      </div>

      <div class="gblock">
        <h4>曲目库 · ${g.songs.length}<span class="spacer"></span><button class="mini" data-addsong>添加</button></h4>
        ${g.songs.map(s => `<div class="line"><span class="lname" title="${esc(s.title)}">${esc(songName(s))}</span><span class="spacer"></span>
          <button class="del" data-delsong="${s.id}">×</button></div>`).join('') || '<p class="empty-hint">暂无曲目</p>'}
      </div>
    </div>

    ${upcoming.length ? `<div class="gsec">
      <div class="gsec-h"><h4>近期行程 · ${upAll.length} 场</h4><span class="spacer"></span>
        <button class="linkish" data-gocal="${gid}">查看月历</button></div>
      <div class="strip">${upcoming.map(e => {
        const dt = new Date(e.date + 'T00:00:00');
        return `<button class="trip" data-open="${e.id}">
          <span class="trip-d"><b>${mmdd(e.date)}</b><i>${WEEK[dt.getDay()]}${e.start_time ? ' ' + esc(e.start_time) : ''}</i></span>
          <span class="trip-c"><span>${esc(e.title)}</span><em>${esc(e.venue || '会场待定')}</em></span>
        </button>`;
      }).join('')}</div>
    </div>` : ''}

    ${linkRow(g.links)}
    ${g.note ? `<p class="gnote">备注：${esc(g.note)}</p>` : ''}`;

  box.onclick = async e => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.open) return openEvent(Number(t.dataset.open));
    if (t.dataset.gocal) { S.filter = Number(t.dataset.gocal); switchView('calendar'); return; }
    if (t.hasAttribute('data-wbpending')) return openSync(gid);
    if (t.hasAttribute('data-imgadd')) return imgAddDialog(g);
    if (t.hasAttribute('data-imgnav')) return imgNavDialog(g);
    if (t.dataset.imgview) {
      const img = (g.images || []).find(x => x.id === Number(t.dataset.imgview));
      if (img) return imgViewDialog(g, img);
    }
    if (t.dataset.wbsync) return pullSync(Number(t.dataset.wbsync), null);
    if (t.dataset.wblink) return promptForm('同步单条活动博', '微博链接', v => pullSync(Number(t.dataset.wblink), v));
    if (t.dataset.wbbind) return bindSourceForm(Number(t.dataset.wbbind));
    if (t.dataset.idol) { S.iid = Number(t.dataset.idol); return switchView('idols'); }
    if (t.dataset.tenure) {
      const m = g.memberships.find(x => x.id === Number(t.dataset.tenure));
      if (m) return tenureForm(m, async () => { await refresh(); renderGroupDetail(gid); });
    }
    if (t.dataset.delmb) { await api('/api/memberships/' + t.dataset.delmb, { method: 'DELETE' }); await refresh(); return renderGroupDetail(gid); }
    if (t.dataset.delsong) { await api('/api/songs/' + t.dataset.delsong, { method: 'DELETE' }); await refresh(); return renderGroupDetail(gid); }
    if (t.hasAttribute('data-addmember')) return memberForm(gid);
    if (t.hasAttribute('data-addsong')) return promptForm('添加曲目', '曲名', async v => {
      await api('/api/songs', { method: 'POST', body: { title: v, group_id: gid } });
      await refresh(); renderGroupDetail(gid);
    });
    if (t.dataset.gfav) {
      const cur = S.data.groups.find(x => x.id === gid);
      await api('/api/groups/' + gid, { method: 'PATCH', body: { favorite: cur && cur.favorite ? 0 : 1 } });
      await refresh(); renderFilter(); renderGroups();
      return;
    }
    if (t.hasAttribute('data-gedit')) return groupForm(g);
    if (t.hasAttribute('data-gdel')) return deleteGroupDialog(g);
  };
}

function promptForm(title, label, cb) {
  openModal(`<h3>${title}</h3>
    <div class="field"><label>${label}</label><input id="pf"></div>
    <div class="modal-actions"><button class="btn ghost" data-close>取消</button>
    <button class="btn solid" id="pfOk">确定</button></div>`);
  const go = async () => { const v = $('#pf').value.trim(); if (!v) return; closeModal(); await cb(v); };
  $('#pfOk').onclick = go;
  $('#pf').onkeydown = e => { if (e.key === 'Enter') go(); };
  setTimeout(() => $('#pf')?.focus(), 40);
}

function tenureForm(ship, afterSave) {
  openModal(`<h3>编辑任期 · ${esc(ship.name)}</h3>
    <div class="grid2">
      <div class="field"><label>加入日期</label><input type="date" id="tj" value="${esc(ship.joined_on || '')}"></div>
      <div class="field"><label>离团日期</label><input type="date" id="tl" value="${esc(ship.left_on || '')}"></div>
    </div>
    <div class="grid2">
      <div class="field"><label>角色</label><input id="tr" value="${esc(ship.role || '')}" placeholder="正式成员 / 练习生…"></div>
      <div class="field"><label>本团应援色</label>
        <div class="csel"><span class="csw" id="tc-sw" style="background:${ship.member_color || '#D8C6CE'}"></span>
        <select id="tc">
          <option value="">不设应援色</option>
          ${MCOLORS.map(([n, h]) => `<option value="${h}" ${(ship.member_color || '').toLowerCase() === h.toLowerCase() ? 'selected' : ''}>${n}</option>`).join('')}
        </select></div></div>
    </div>
    <p class="hint">离团日期留空 = 现役。应援色跟任期走：同一人兼任 / 转团后各团颜色互不影响；色名会显示在成员名后面。</p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="tOk">保存</button>
    </div>`);
  $('#tc').onchange = e => { $('#tc-sw').style.background = e.target.value || '#D8C6CE'; };
  $('#tOk').onclick = async () => {
    if ($('#tl').value && $('#tj').value && $('#tl').value < $('#tj').value) return toast('离团日期不能早于加入日期');
    await api('/api/memberships/' + ship.id, { method: 'PATCH', body: {
      joined_on: $('#tj').value || null,
      left_on: $('#tl').value || null,
      role: $('#tr').value.trim() || null,
      color: $('#tc').value || null,
    } });
    closeModal();
    await afterSave();
    toast('已保存');
  };
}

function memberForm(gid) {
  openModal(`<h3>添加成员</h3>
    <div class="field"><label>成员</label>
      <input id="mf" list="mfl" placeholder="输入名字，或从已有成员中选">
      <datalist id="mfl">${S.data.members.map(m => `<option value="${esc(m.name)}">`).join('')}</datalist>
    </div>
    <div class="grid2">
      <div class="field"><label>加入日期</label><input type="date" id="mjoin"></div>
      <div class="field"><label>角色</label><input id="mrole" placeholder="メンバー"></div>
    </div>
    <div class="modal-actions"><button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="mfOk">添加</button></div>`);
  $('#mfOk').onclick = async () => {
    const name = $('#mf').value.trim();
    if (!name) return;
    let m = S.data.members.find(x => x.name === name);
    if (!m) m = await api('/api/members', { method: 'POST', body: { name } });
    await api('/api/memberships', { method: 'POST', body: {
      group_id: gid, member_id: m.id, role: $('#mrole').value.trim() || null,
      joined_on: $('#mjoin').value || null } });
    closeModal(); await refresh(); renderGroupDetail(gid);
  };
}

function groupForm(g) {
  const isEdit = !!g;
  const src = isEdit ? sourceFor(g.id) : null;
  openModal(`<h3>${isEdit ? '编辑团体' : '新建团体'}</h3>
    <div class="field"><label>名称</label><input id="gn" value="${esc(g?.name || '')}" placeholder="例：Starling 椋鸟镜辉"></div>
    <div class="grid2">
      <div class="field"><label>假名</label><input id="gk" value="${esc(g?.kana || '')}"></div>
      <div class="field"><label>结成日</label><input type="date" id="gf" value="${esc(g?.formed_on || '')}"></div>
    </div>
    <div class="field"><label>别名（逗号分隔）</label><input id="ga" value="${esc(isEdit ? JSON.parse(g.aliases || '[]').join(',') : '')}"></div>
    <div class="grid2">
      <div class="field"><label>颜色</label><input type="color" id="gc" value="${g?.color || '#EE6A89'}" style="height:38px;padding:3px"></div>
      <div class="field"><label>状态</label><select id="gs">
        <option value="active" ${g?.status === 'active' ? 'selected' : ''}>现役</option>
        <option value="hiatus" ${g?.status === 'hiatus' ? 'selected' : ''}>活动休止</option>
        <option value="disbanded" ${g?.status === 'disbanded' ? 'selected' : ''}>已解散</option>
      </select></div>
    </div>

    <div class="wbsrc">
      <div class="wbsrc-h"><span class="wbsrc-k">官博</span><span class="wbsrc-t">填了就能一键导入成员和行程，留空也行</span></div>
      <div class="field"><label>微博主页或 uid</label>
        <input id="gn-uid" value="${esc(src ? src.uid : '')}" placeholder="https://weibo.com/u/7882867883"></div>
      <div class="field"><label>导航博链接</label>
        <input id="gn-nav" value="${esc(src && src.nav_mblogid ? `https://weibo.com/${src.uid}/${src.nav_mblogid}` : '')}"
          placeholder="https://weibo.com/7882867883/QyCcH1Tk8"></div>
      <p class="hint">导航博 = 置顶那条带「成员名单 + 行程一览」的长文。${isEdit ? '' : '创建后会立刻抓一次给你确认。'}</p>
    </div>

    <div class="modal-actions"><button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="gOk">${isEdit ? '保存' : '创建'}</button></div>`);

  $('#gOk').onclick = async () => {
    const body = {
      name: $('#gn').value.trim(), kana: $('#gk').value.trim() || null,
      formed_on: $('#gf').value || null,
      aliases: JSON.stringify($('#ga').value.split(',').map(s => s.trim()).filter(Boolean)),
      color: $('#gc').value, status: $('#gs').value,
    };
    if (!body.name) return toast('名称必填');
    const gid = isEdit ? g.id : null;
    const saved = isEdit
      ? await api('/api/groups/' + gid, { method: 'PATCH', body }).then(() => ({ id: gid }))
      : await api('/api/groups', { method: 'POST', body });

    const rawUid = $('#gn-uid').value.trim();
    const uid = weiboUid(rawUid) || rawUid;
    const nav = weiboMblogid($('#gn-nav').value);
    if (uid || nav) {
      await api('/api/sources', {
        method: 'POST',
        body: { group_id: saved.id, uid, nav, screen_name: src?.screen_name || '' },
      });
    }

    closeModal();
    S.gid = saved.id;
    switchView('groups');
    await refresh();
    if (nav) pullSync(saved.id, null);
    else toast(isEdit ? '已保存' : '已创建');
  };
}

/* ---------------- 偶像 ---------------- */

// 预设应援色：名字用于展示（黑描边彩字），hex 用于填充
const MCOLORS = [
  ['红色', '#E23A3A'], ['粉色', '#F48FB1'], ['浅粉', '#FFD9E5'], ['橙色', '#F08C2E'], ['黄色', '#F5D327'],
  ['绿色', '#3BA776'], ['青色', '#8CD05F'], ['蓝色', '#2E6FD9'], ['水色', '#5BC2F0'],
  ['紫色', '#8B5FBF'], ['金色', '#D4AF37'], ['白色', '#FFFFFF'], ['银色', '#C0C4CC'],
  ['灰色', '#9E9AA6'], ['黑色', '#2E2431'],
];

// 找色名：先精确匹配 hex，没有就按 RGB 最近距离找一个（老数据随手选的色也能对上号）
function colorNameOf(hex) {
  const h = (hex || '').toLowerCase();
  if (!h) return null;
  const exact = MCOLORS.find(c => c[1].toLowerCase() === h);
  if (exact) return { name: exact[0], hex: exact[1] };
  const rgb = [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) || 0);
  let best = null, bd = Infinity;
  for (const [name, hx] of MCOLORS) {
    const d = [1, 3, 5].reduce((s, i) => {
      const v = parseInt(hx.slice(i, i + 2), 16) - rgb[[1, 3, 5].indexOf(i)];
      return s + v * v;
    }, 0);
    if (d < bd) { bd = d; best = { name, hex: hx }; }
  }
  return best;
}

// wiki 风格的应援色字：黑描边 + 应援色填充
function colorTag(hex) {
  const c = colorNameOf(hex);
  if (!c) return '';
  return ` (<span class="cname" style="color:${hex || c.hex}">${c.name}</span>)`;
}

// 成员在 bootstrap 里只有 membership 关系，先拼一份 group 概览给列表用
function memberShips(mid) {
  const gmap = new Map(S.data.groups.map(g => [g.id, g]));
  return S.data.memberships.filter(x => x.member_id === mid)
    .map(x => ({ ...x, group: gmap.get(x.group_id) })).filter(x => x.group);
}

function renderIdols() {
  const box = $('#idolList');
  const members = S.data.members;
  if (!members.length) {
    S.iid = null;
    box.innerHTML = '<div class="glist-title">偶像 · 0</div><p class="empty">还没有偶像</p>';
    $('#idolDetail').innerHTML = `<div class="gd-empty"><p>还没有偶像</p>
      <span>先在团体页添加成员，或直接新建偶像。</span></div>`;
    return;
  }
  // 喜欢程度降序：标了心的在前，心数多的更前；同档保持原有顺序
  const sorted = [...members].sort((a, b) => (Number(b.like_level) || 0) - (Number(a.like_level) || 0));
  const liked = sorted.filter(m => (Number(m.like_level) || 0) > 0);
  const list = S.ifav ? liked : sorted;
  if (!S.iid) S.iid = (list[0] || sorted[0]).id;
  // 切到「只看喜欢」后，原选中的人可能被筛掉，挪到第一个可见的；空列表保持原选中
  else if (list.length && !list.some(m => m.id === S.iid)) S.iid = list[0].id;
  const active = members.filter(m => m.status === 'active').length;
  box.innerHTML = `<div class="glist-head">
      <span class="glist-title">偶像 · ${list.length}</span>
      <button class="mini heart ${S.ifav ? 'on' : ''}" data-ifavonly
        title="${S.ifav ? '正在只显示标记了喜欢的偶像，点一下看全部' : '只显示标记了喜欢的偶像'}">${S.ifav ? '♥' : '♡'} 只看喜欢</button>
    </div>` +
    (list.map(m => {
      const ships = memberShips(m.id);
      const names = ships.map(x => x.group.name).join(' / ');
      const dot = ships[0]?.color || ships[0]?.group?.color || '#D8C6CE';
      const lv = Number(m.like_level) || 0;
      return `<button class="gitem ${S.iid === m.id ? 'on' : ''}" data-iid="${m.id}" style="--c:${dot}">
        <i class="gbar"></i>
        <span class="gcol">
          <span class="gname">${esc(m.name)}</span>
          <span class="gsub">${names ? esc(names) : '个人（无团体）'}${m.status !== 'active' ? ' · ' + esc(mstat(m.status)) : ''}</span>
        </span>
        ${lv ? `<i class="ilike" title="喜欢 ${lv} / 5">${'♥'.repeat(lv)}</i>` : ''}
      </button>`;
    }).join('') || `<p class="empty">还没有标记喜欢的偶像<br><span>打开某位偶像的详情，点右上角的心形</span></p>`) +
    `<div class="gfoot">${S.ifav ? `喜欢 ${list.length} 人 · ` : ''}共 ${members.length} 人 · ${active} 人在活动${
      S.ifav && members.length > list.length ? ` · 另有 ${members.length - list.length} 人未标喜欢` : ''}</div>`;
  renderIdolDetail(S.iid);
}

$('#idolList').addEventListener('click', e => {
  if (e.target.closest('[data-ifavonly]')) {
    S.ifav = !S.ifav;
    return renderIdols();
  }
  const b = e.target.closest('[data-iid]');
  if (!b) return;
  S.iid = Number(b.dataset.iid);
  renderIdols();
});

async function renderIdolDetail(mid) {
  const box = $('#idolDetail');
  const m = await api('/api/idols/' + mid);
  const activeShips = m.memberships.filter(x => !x.left_on);
  const shows = m.shows || [];
  const upcoming = shows.filter(e => e.date >= ymd(new Date())).reverse();
  const past = shows.filter(e => e.date < ymd(new Date()));

  const wb = m.weibo_uid
    ? `<span class="gsrc-name">${m.weibo_name ? '@' + esc(m.weibo_name) : 'uid ' + esc(m.weibo_uid)}</span>
       <span class="gsrc-t" title="${esc(m.weibo_desc || '')}">${m.weibo_desc ? esc(m.weibo_desc.slice(0, 40)) : '已绑定，简介待拉取'}</span>`
    : m.weibo_name
      ? `<span class="gsrc-name">@${esc(m.weibo_name)}</span>
         <span class="gsrc-t">记了昵称还没绑定，贴主页或点抓取直接绑</span>`
      : '<span class="gsrc-t">未绑定，绑定后可抓个人微博动态</span>';

  const lv = Number(m.like_level) || 0;
  box.innerHTML = `
    <div class="gd-head">
      <div>
        <h2 class="gtitle">${esc(m.name)}</h2>
        <p class="gmeta">${[m.kana, ...JSON.parse(m.aliases || '[]'), m.status !== 'active' ? mstat(m.status) : '']
          .filter(Boolean).map(x => `<span>${esc(x)}</span>`).join('')}</p>
      </div>
      <div class="likebox ${lv ? 'on' : ''}">
        <span class="like-k">喜欢</span>
        <span class="hearts">${[1, 2, 3, 4, 5].map(i =>
          `<button class="lstar ${i <= lv ? 'on' : ''}" data-star="${i}"
            title="${i} 颗心${lv === i ? ' · 再点一次取消' : ''}" aria-label="标记 ${i} 颗心">${i <= lv ? '♥' : '♡'}</button>`).join('')}</span>
        <span class="like-n">${lv ? lv + ' / 5' : '未标'}</span>
      </div>
    </div>

    <div class="gsrc ${m.weibo_uid ? '' : 'off'}">
      <span class="gsrc-k">微博</span>${wb}
      <span class="spacer"></span>
      <button class="mini" data-iwbpick="${m.id}">贴链接抓取</button>
      ${m.weibo_uid ? `<button class="mini" data-iwbrefresh="${m.id}">更新资料</button>
                       <button class="mini" data-iwbedit="${m.id}">改资料</button>
                       <button class="mini danger" data-iwbunbind="${m.id}">解绑</button>` : ''}
    </div>

    <div class="stats">
      <div class="stat rose"><b>${shows.length}</b><span>演出场次</span></div>
      <div class="stat mint"><b>${m.memberships.length}</b><span>所属团体</span></div>
      <div class="stat butter"><b>${activeShips.length}</b><span>现役团体</span></div>
      <div class="stat"><b>${(m.posts || []).length}</b><span>微博动态</span></div>
    </div>

    <div class="ggrid">
      <div class="gblock">
        <h4>团队生涯</h4>
        ${m.memberships.map(x => `<div class="line" style="--c:${x.group_color}">
          <i class="gbar" style="background:${x.group_color}"></i>
          <button class="linkish" data-goto="${x.group_id}">${esc(x.group_name)}</button>${colorTag(x.member_color)}
          <span class="spacer"></span>
          <button class="date edate" data-tenure="${x.id}" title="点此编辑加入 / 离团日期、角色与应援色">${x.role ? esc(x.role) + ' · ' : ''}${x.joined_on ? esc(x.joined_on) : ''}${x.left_on ? ' → ' + esc(x.left_on) : ' —'}</button>
        </div>`).join('') || '<p class="empty-hint">没有所属团体，以个人身份参演拼盘</p>'}
      </div>

      <div class="gblock">
        <h4>近期演出<span class="spacer"></span><button class="mini" data-igocal="${m.id}">查看全部</button></h4>
        ${upcoming.slice(0, 6).map(e => showLine(e)) || '<p class="empty-hint">暂无近期演出</p>'}
      </div>
    </div>

    ${past.length ? `<div class="gsec">
      <div class="gsec-h"><h4>已结束 · ${past.length} 场</h4></div>
      <div class="strip">${past.slice(0, 12).map(e => {
        const dt = new Date(e.date + 'T00:00:00');
        return `<button class="trip" data-open="${e.id}">
          <span class="trip-d"><b>${mmdd(e.date)}</b><i>${WEEK[dt.getDay()]}</i></span>
          <span class="trip-c"><span>${esc(e.title)}</span><em>${esc(e.venue || '会场待定')}</em></span>
        </button>`;
      }).join('')}</div>
    </div>` : ''}

    ${(m.posts || []).length ? `<div class="gsec">
      <div class="gsec-h"><h4>微博动态 · ${(m.posts || []).length}</h4><span class="spacer"></span>
        <a class="linkish" href="https://weibo.com/u/${esc(m.weibo_uid)}" target="_blank" rel="noreferrer">打开主页</a></div>
      ${(m.posts || []).map(p => `<div class="wbpost">
        <span class="wbpost-t">${esc((p.posted_at || '').slice(5, 16))}</span>
        <p>${esc(p.text_raw)}</p>
      </div>`).join('')}
    </div>` : ''}`;

  box.onclick = async e => {
    const t = e.target.closest('button, a[data-open], .linkish[data-goto]');
    if (!t) return;
    if (t.dataset.open) return openEvent(Number(t.dataset.open));
    if (t.dataset.star) {
      const n = Number(t.dataset.star);
      const next = (Number(m.like_level) || 0) === n ? 0 : n;   // 点已选中的那颗 = 取消
      await api('/api/members/' + m.id, { method: 'PATCH', body: { like_level: next } });
      m.like_level = next;
      await refresh();          // 左侧列表的星标跟着变
      return toast(next ? `已标 ${next} 星` : '已取消喜欢');
    }
    if (t.dataset.goto) { S.gid = Number(t.dataset.goto); return switchView('groups'); }
    if (t.dataset.tenure) {
      const ship = m.memberships.find(x => x.id === Number(t.dataset.tenure));
      if (ship) return tenureForm(ship, async () => { await refresh(); renderIdolDetail(m.id); });
    }
    if (t.dataset.igocal) { S.iid = Number(t.dataset.igocal); return showAllShows(m); }
    if (t.dataset.iwbpick) return idolWeiboForm(m);
    if (t.dataset.iwbrefresh) {
      toast('正在拉取主页资料，几秒钟…', 60000);
      try {
        const r = await api(`/api/idols/${m.id}/weibo`, { method: 'POST', body: { refresh: true } });
        hideToast();
        await refresh();
        await renderIdolDetail(m.id);
        toast(`已更新 @${r.profile.screen_name}`);
      } catch { hideToast(); }
      return;
    }
    if (t.dataset.iwbedit) return idolProfileForm(m);
    if (t.dataset.iwbunbind) {
      await api('/api/idols/' + m.id + '/weibo', { method: 'DELETE' });
      await refresh(); return renderIdolDetail(m.id);
    }
  };
}

function showLine(e) {
  const dt = new Date(e.date + 'T00:00:00');
  return `<div class="line">
    <span class="date" style="width:70px">${mmdd(e.date)} ${WEEK[dt.getDay()].slice(1)}</span>
    <button class="linkish" data-open="${e.id}">${esc(e.title)}</button>
    <span class="spacer"></span>
    <span class="date">${esc(e.group_name)}${e.start_time ? ' · ' + esc(e.start_time) : ''}</span>
  </div>`;
}

function showAllShows(m) {
  const shows = m.shows || [];
  openModal(`<h3>${esc(m.name)} 的演出 · ${shows.length} 场</h3>
    <div class="pick showlist">${shows.map(showLine).join('') || '<p class="hint">还没有场次</p>'}</div>
    <div class="modal-actions"><button class="btn ghost" data-close>关闭</button></div>`);
  $('#modal').addEventListener('click', e => {
    const b = e.target.closest('[data-open]');
    if (b) { closeModal(); openEvent(Number(b.dataset.open)); }
  });
}

function idolWeiboForm(m) {
  const pre = m.weibo_uid
    ? `https://weibo.com/u/${m.weibo_uid}`
    : (m.weibo_name ? '@' + m.weibo_name : '');
  openModal(`<h3>抓取微博</h3>
    <div class="field"><label>微博主页 / uid / 昵称 / 单条微博链接</label>
      <input id="iwb" value="${esc(pre)}" placeholder="https://weibo.com/u/1234567890"></div>
    <p class="hint">主页、uid 或昵称 = 绑定并拉取资料；单条微博链接 = 抓这一条的正文存进动态。个人时间线微博不让匿名读，动态要一条条贴。</p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="iwbOk">抓取</button>
    </div>`);
  $('#iwbOk').onclick = async () => {
    const v = $('#iwb').value.trim();
    if (!v) return;
    const btn = $('#iwbOk');
    btn.disabled = true;
    try {
      const r = await api(`/api/idols/${m.id}/weibo`, { method: 'POST', body: { input: v } });
      closeModal();
      await refresh();
      await renderIdolDetail(m.id);
      toast(r.bound ? `已绑定 @${r.profile.screen_name}` : '已存入动态');
    } finally { btn.disabled = false; }
  };
}

function idolProfileForm(m) {
  openModal(`<h3>编辑资料</h3>
    <div class="field"><label>微博昵称</label>
      <input id="ip-n" value="${esc(m.weibo_name || '')}" placeholder="@昵称"></div>
    <div class="field"><label>个人简介</label>
      <textarea id="ip-d" rows="4" placeholder="留空则下次更新资料时自动拉取">${esc(m.weibo_desc || '')}</textarea></div>
    <p class="hint">手工填的简介会被「更新资料」从微博拉回来的新值覆盖。应援色在团体页成员行的日期处（编辑任期）里改，跟着任期走。</p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="ipOk">保存</button>
    </div>`);
  $('#ipOk').onclick = async () => {
    await api('/api/members/' + m.id, { method: 'PATCH', body: {
      weibo_name: $('#ip-n').value.trim() || null,
      weibo_desc: $('#ip-d').value.trim() || null,
    } });
    closeModal();
    await refresh();
    renderIdolDetail(m.id);
    toast('已保存');
  };
}

$('#newIdolBtn').onclick = () => idolForm();

function idolForm() {
  openModal(`<h3>新建偶像</h3>
    <div class="field"><label>名字</label><input id="if-n" placeholder="例：麒麟"></div>
    <div class="grid2">
      <div class="field"><label>所属团体（可选）</label>
        <select id="if-g"><option value="">暂不加入</option>
          ${S.data.groups.map(g => `<option value="${g.id}">${esc(g.name)}</option>`).join('')}
        </select></div>
      <div class="field"><label>加入日期</label><input type="date" id="if-d"></div>
    </div>
    <div class="modal-actions"><button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="ifOk">创建</button></div>`);
  $('#ifOk').onclick = async () => {
    const name = $('#if-n').value.trim();
    if (!name) return toast('名字必填');
    const gid = Number($('#if-g').value) || null;
    await api('/api/idols', { method: 'POST', body: {
      name, group_id: gid, joined_on: $('#if-d').value || null } });
    closeModal();
    await refresh();
    const created = S.data.members.find(x => x.name === name);
    if (created) S.iid = created.id;
    switchView('idols');
    toast('已创建');
  };
}

/* ---------------- 官博同步 ---------------- */

function sourceFor(gid) {
  return (S.data.sources || []).find(s => s.group_id === gid) || null;
}

function weiboUid(input) {
  const s = String(input || '').trim();
  const m = s.match(/weibo\.com\/(?:u\/)?(\d{6,})/) || s.match(/^(\d{6,})$/);
  return m ? m[1] : '';
}

function weiboMblogid(input) {
  const s = String(input || '').trim();
  const m = s.match(/([A-Za-z0-9]{8,12})(?:\?|$)/);
  return m ? m[1] : '';
}

const SYNC = { drafts: [], last: null };

function closeSync() {
  $('#syncDrawer').hidden = true;
  $('#scrim').hidden = true;
}

function openSync(gid) {
  // 只看这个团队的待确认，别把别的团刚同步的成员混进来
  api(`/api/sync/pending${gid ? '?group_id=' + gid : ''}`).then(pend => {
    if (pend.length) renderSync({ drafts: pend, kind: 'pending' });
    else pullSync(gid, null);
  }).catch(() => { });
}

async function visionSync(eid) {
  // 读两张图要几十秒，提示必须一直挂着，否则界面看着像没响应
  toast('正在读官宣图并识别时间表，约 30–60 秒…', 180000);
  try {
    const r = await api(`/api/events/${eid}/vision`, { method: 'POST', body: {} });
    hideToast();
    renderSync(r);
  } catch { hideToast(); }
}

async function rosterSync(eid, url) {
  toast('正在抓官宣并用 AI 解析，首次会反查各团微博 uid，约 30–90 秒…', 180000);
  try {
    const r = await api(`/api/events/${eid}/roster`, { method: 'POST', body: { url } });
    // 官宣图是这次新存进库的，抽屉得重读一次才看得到
    if (S.detail && S.detail.id === eid) await openEvent(eid);
    renderSync(r);
  } catch { /* api() 已提示 */ }
}

async function pullSync(gid, input) {
  // 交给模型解析要几十秒，提示得一直挂着，不能两秒就没了
  toast('正在抓取并用 AI 解析微博，通常需要 30–90 秒…', 180000);
  try {
    const r = await api('/api/sync/pull', { method: 'POST', body: { group_id: gid, input: input || null } });
    hideToast();
    renderSync(r);
    refresh();   // 让官博行拿到账号名与待确认数
  } catch { hideToast(); }
}

function renderSync(r) {
  const drafts = r.drafts || [];
  SYNC.drafts = drafts;
  SYNC.last = r;
  const meta = drafts.filter(d => d.kind === 'event_patch' || d.kind === 'event_note');
  const members = drafts.filter(d => d.kind === 'member');
  const roster = drafts.filter(d => d.kind === 'appearance');
  const events = drafts.filter(d => !['member', 'appearance', 'event_patch', 'event_note'].includes(d.kind));
  const post = r.post || null;
  const warns = (r.warnings || []).map(w => `<p>${esc(w)}</p>`).join('');

  const row = d => {
    const p = d.payload || {};
    if (d.kind === 'event_patch') {
      const bits = [];
      if (p.start_time) bits.push(p.start_time + ' 开演');
      if (p.open_time) bits.push(p.open_time + ' 开场');
      if (p.venue_name) bits.push(p.venue_name);
      else if (p.venue_rename) bits.push(p.venue_rename.name);
      if (p.address) bits.push(p.address);
      if (p.tickets) bits.push(p.tickets.map(t => {
        const free = String(t.price).trim() === '0';
        if (free && /无料|無料|免费|免費|免票|free/i.test(String(t.label || ''))) return '无料';
        return `${t.label || '票价'} ${free ? '无料' : t.price}`;
      }).join(' / '));
      return `<label class="draft" title="${esc(d.note || '')}">
        <input type="checkbox" checked value="${d.id}">
        <span class="draft-main"><b>演出信息</b><em>${esc(bits.join(' · ') || '—')}</em></span>
        ${d.note ? '<span class="draft-flag">覆盖</span>' : ''}
        <span class="draft-tag">补全</span>
      </label>`;
    }
    if (d.kind === 'event_note') {
      return `<label class="draft" title="${esc(d.note || '')}">
        <input type="checkbox" checked value="${d.id}">
        <span class="draft-main"><b>备注</b><em>${esc(p.text || '')}</em></span>
        <span class="draft-tag">补全</span>
      </label>`;
    }
    const isM = d.kind === 'member';
    const isA = d.kind === 'appearance';
    // 库里对不上的名字：先人工核验（新团体 / 关联已有），核验前不许写库
    const needVerify = isA && !p.is_special && p.kind !== 'solo' && !p.group_id && !p.verified;
    const title = isM ? p.name
      : isA ? p.group_name
      : `${p.date || '—'} · ${p.title || '未命名演出'}`;
    const spn = String(p.sp_tags || '').split(/[,，\s]+/).filter(t => SP_TAG_NAME[t]).map(t => SP_TAG_NAME[t]).join(' / ');
    const sub = isM
      ? (p.weibo ? '@' + p.weibo : '没有微博账号')
      : isA ? (p.is_special ? '特别演出 · ' + (spn ? spn + ' · ' : '') + '不关联团体' + (p.slot_time ? ' · ' + p.slot_time : '')
             : p.kind === 'solo' ? (p.verified && p.member_id ? '关联个人「' + p.group_name + '」' : '个人演出') + ' · 第 ' + p.pos + ' 位' + (p.slot_time ? ' · ' + p.slot_time : '')
             : needVerify ? '库里没有 · 待核验 · 第 ' + p.pos + ' 位' + (p.slot_time ? ' · ' + p.slot_time : '')
             : p.verified ? (p.create ? '新团体（已核验）' : '关联「' + p.group_name + '」') + ' · 第 ' + p.pos + ' 位' + (p.slot_time ? ' · ' + p.slot_time : '')
             : (p.here ? '已在场 · 挪到第 ' + p.pos + ' 位'
                : p.group_id ? '加入本场 · 第 ' + p.pos + ' 位'
                : '库里没有 · 新建团体 · 第 ' + p.pos + ' 位')
               + (p.by_uid ? ' · uid 匹配' : '')
               + (p.weibo_name ? ' · 微博「' + p.weibo_name + '」' : '')
               + (p.ocr_name ? ' · 图上「' + p.ocr_name + '」' : ''))
      : [p.start_time ? p.start_time + ' 开演' : '',
         p.venue_name || p.venue || '',
         p.address || ''].filter(Boolean).join(' · ');
    const tag = isA ? (p.is_special ? '特别' : p.kind === 'solo' ? '个人'
        : needVerify ? '待核验' : p.verified && p.create ? '新团体'
        : p.here ? '调序' : p.group_id ? '参演' : '建团')
      : d.kind === 'event_fill' ? '补全'
      : isM ? '成员' : '新建';
    return `<label class="draft${needVerify ? ' warn' : ''}" title="${esc(d.note || '')}">
      <input type="checkbox" ${needVerify ? 'disabled' : 'checked'} value="${d.id}">
      <span class="draft-main"><b>${esc(title)}</b><em>${esc(sub || (isM ? '' : '时间和场地待补'))}</em>${needVerify ? `<span class="draft-acts">
          <button type="button" data-vnew="${d.id}">新建团体</button>
          <button type="button" data-vlink="${d.id}">关联已有团体</button>
          <button type="button" data-vmember="${d.id}">关联已有个人</button>
          <button type="button" data-vsp="${d.id}">新建SP环节</button></span>` : ''}</span>
      ${d.note ? '<span class="draft-flag">待补</span>' : ''}
      <span class="draft-tag">${tag}</span>
    </label>`;
  };

  $('#syncInner').innerHTML = `
    <div class="dhead">
      <div class="dhead-top">
        <span class="dpill">${r.vision ? 'AI 识图 · 待确认' : '官博同步 · 待确认'}</span>
        <button class="closebtn" data-s="close">×</button>
      </div>
      <h2 class="dtitle">${drafts.length ? `抓到 ${drafts.length} 条` : '没有新内容'}</h2>
      <p class="dsub">${r.vision
        ? `读了 ${r.vision.posters} 张官宣图 · 时间表 ${r.vision.slots} 档 · 票价 ${r.vision.tickets} 项 · ${esc(r.vision.model || '')}`
        : post
          ? `@${esc(post.screen_name || '官博')} · ${esc((post.posted_at || '').slice(0, 16))} · ${post.words || 0} 字 · ${r.engine === 'llm' ? 'AI 解析' : '规则解析'}`
          : '来自待确认队列'}</p>
    </div>
    <div class="dbody">
      ${warns ? `<div class="dnote"><div class="dnote-label">解析提醒</div>${warns}</div>` : ''}
      ${drafts.length ? `
        ${meta.length ? `<div class="dgroup"><h4>演出信息 · ${meta.length}</h4>${meta.map(row).join('')}</div>` : ''}
        ${members.length ? `<div class="dgroup"><h4>成员 · ${members.length}</h4>${members.map(row).join('')}</div>` : ''}
        ${roster.length ? `<div class="dgroup"><h4>参演 · ${roster.length}</h4>${roster.map(row).join('')}</div>` : ''}
        ${events.length ? `<div class="dgroup"><h4>演出 · ${events.length}</h4>${events.map(row).join('')}</div>` : ''}
        <div class="sync-actions">
          <button class="btn ghost" data-s="drop">忽略选中</button>
          <button class="btn solid" data-s="apply">写入选中</button>
        </div>`
        : (r.vision
            ? '<p class="empty">图和库里已经一致了：顺序、时段、票价都没变化。</p>'
            : '<p class="empty">这条博里的内容都已经在库里了。<br>新发的活动博，可以在团体页点「贴链接」单独同步。</p>')}
    </div>`;
  $('#syncDrawer').hidden = false;
  $('#scrim').hidden = false;
  $('#syncDrawer').scrollTop = 0;
}

/* 识图里库里对不上的名字：人工核验成新团体，或关联到已有团体（错字 / 别名） */
function syncDraftPayload(id) {
  const d = (SYNC.drafts || []).find(x => x.id === id);
  return d ? (d.payload || {}) : {};
}

async function verifyDraft(id, body) {
  const r = await api(`/api/sync/drafts/${id}/verify`, { method: 'POST', body });
  if (SYNC.last) renderSync({ ...SYNC.last, drafts: r.drafts });
  toast('已核验，可以勾选写入了');
}

function draftNewGroup(id) {
  const p = syncDraftPayload(id);
  openModal(`<h3>确认为新团体</h3>
    <p class="hint">图上写的是「${esc(p.group_name || '')}」。确认库里确实没有这个团体，才新建。</p>
    <div class="field"><label>团体名</label><input id="ngName" value="${esc(p.group_name || '')}"></div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="ngOk">新建</button>
    </div>`);
  $('#ngOk').onclick = async () => {
    const name = $('#ngName').value.trim();
    if (!name) return toast('填个团体名');
    closeModal();
    await verifyDraft(id, { name });
  };
}

function draftLinkGroup(id) {
  const p = syncDraftPayload(id);
  openModal(`<h3>关联到已有团体</h3>
    <p class="hint">图上写的是「${esc(p.group_name || '')}」。如果只是错字或别名，选库里对应的那个。</p>
    <div class="field"><input id="lgQ" placeholder="搜索团体名"></div>
    <div class="pick" id="lgList" style="max-height:300px;overflow:auto">
      ${(S.data.groups || []).map(g =>
        `<label data-n="${esc(String(g.name || '').toLowerCase())}"><input type="radio" name="lg" value="${g.id}">${esc(g.name)}</label>`).join('')}
    </div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="lgOk">关联</button>
    </div>`);
  $('#lgQ').oninput = e => {
    const q = e.target.value.trim().toLowerCase();
    $$('#lgList label').forEach(l => { l.hidden = !!q && !(l.dataset.n || '').includes(q); });
  };
  $('#lgOk').onclick = async () => {
    const sel = $('#lgList input:checked');
    if (!sel) return toast('先选一个团体');
    closeModal();
    await verifyDraft(id, { group_id: Number(sel.value) });
  };
}

/* 图上是个人，库里可能已经有这个人：选出来直接关联成 solo */
function draftLinkMember(id) {
  const p = syncDraftPayload(id);
  const gmap = new Map((S.data.groups || []).map(g => [g.id, g.name]));
  const gmems = new Map();
  (S.data.memberships || []).forEach(x => {
    const n = gmap.get(x.group_id);
    if (!n) return;
    if (!gmems.has(x.member_id)) gmems.set(x.member_id, []);
    gmems.get(x.member_id).push(n);
  });
  const list = (S.data.members || []).slice()
    .sort((a, b) => String(a.name).localeCompare(String(b.name), 'zh'));
  openModal(`<h3>关联到已有个人</h3>
    <p class="hint">图上写的是「${esc(p.group_name || '')}」。如果库里已经有这个人，选他，会记成本场个人演出。</p>
    <div class="field"><input id="lmQ" placeholder="搜索偶像名 / 团体名"></div>
    <div class="pick" id="lmList" style="max-height:300px;overflow:auto">
      ${list.map(m => {
        const gs = gmems.get(m.id) || [];
        const n = [m.name, gs.join(' ')].join(' ').toLowerCase();
        return `<label data-n="${esc(n)}"><input type="radio" name="lm" value="${m.id}">${esc(m.name)}${gs.length ? `<i style="font-style:normal;color:var(--ink-3);font-size:var(--fs-micro);margin-left:6px">${esc(gs.join(' / '))}</i>` : ''}</label>`;
      }).join('')}
    </div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="lmOk">关联</button>
    </div>`);
  $('#lmQ').oninput = e => {
    const q = e.target.value.trim().toLowerCase();
    $$('#lmList label').forEach(l => { l.hidden = !!q && !(l.dataset.n || '').includes(q); });
  };
  $('#lmOk').onclick = async () => {
    const sel = $('#lmList input:checked');
    if (!sel) return toast('先选一个人');
    closeModal();
    await verifyDraft(id, { member_id: Number(sel.value) });
  };
}

/* 图上那一段也可能是压根不属于团体的特别演出（生日 SP / 毕业 SP / 披露 SP）：
   不给它建团体，直接建成一条 SP 环节。 */
function draftNewSpecial(id) {
  const p = syncDraftPayload(id);
  openModal(`<h3>确认为特别演出环节</h3>
    <p class="hint">图上写的是「${esc(p.group_name || '')}」。它不是团体也不是某个人，就建成单独一段特别演出。</p>
    <div class="field"><label>环节名称</label><input id="nsName" value="${esc(p.group_name || '')}" placeholder="例：小A生日SP"></div>
    <div class="field"><label>细分（可多选）<span class="hint">留空就按名称猜</span></label>${spTagPicks([])}</div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="nsOk">建成 SP</button>
    </div>`);
  bindSpTagPicks($('#spTags'));
  $('#nsOk').onclick = async () => {
    const name = $('#nsName').value.trim();
    if (!name) return toast('填个名称');
    const tags = pickedSpTags($('#spTags'));
    closeModal();
    await verifyDraft(id, { special: true, name, sp_tags: tags });
  };
}

$('#syncInner').addEventListener('click', async e => {
  const vnew = e.target.closest('[data-vnew]');
  if (vnew) { e.preventDefault(); e.stopPropagation(); return draftNewGroup(Number(vnew.dataset.vnew)); }
  const vlink = e.target.closest('[data-vlink]');
  if (vlink) { e.preventDefault(); e.stopPropagation(); return draftLinkGroup(Number(vlink.dataset.vlink)); }
  const vmem = e.target.closest('[data-vmember]');
  if (vmem) { e.preventDefault(); e.stopPropagation(); return draftLinkMember(Number(vmem.dataset.vmember)); }
  const vsp = e.target.closest('[data-vsp]');
  if (vsp) { e.preventDefault(); e.stopPropagation(); return draftNewSpecial(Number(vsp.dataset.vsp)); }
  const el = e.target.closest('[data-s]');
  if (!el) return;
  const act = el.dataset.s;
  if (act === 'close') return closeSync();
  const ids = $$('#syncInner input[type=checkbox]:checked').map(x => Number(x.value));
  if (act === 'apply') {
    if (!ids.length) return toast('先勾选要写入的条目');
    el.disabled = true;
    try {
      const r = await api('/api/sync/apply', { method: 'POST', body: { ids } });
      await refresh();
      if (S.detail) openEvent(S.detail.id);   // 抽屉还开着就重画，看到新加的参演团体
      if (r.skipped) {
        // 还有没核验的：面板留着，只显示它们
        const left = (SYNC.drafts || []).filter(d =>
          ids.includes(d.id) && d.payload?.create && !d.payload?.verified);
        renderSync({ ...SYNC.last, drafts: left });
        toast(`已写入 ${r.applied} 条 · ${r.skipped} 条还没核验，没写入`);
        return;
      }
      closeSync();
      toast(`已写入 ${r.applied} 条`);
    } finally {
      el.disabled = false;
    }
  }
  if (act === 'drop') {
    if (!ids.length) return closeSync();
    await api('/api/sync/drop', { method: 'POST', body: { ids } });
    closeSync();
    await refresh();
    toast('已忽略');
  }
});

function bindSourceForm(gid) {
  const src = sourceFor(gid);
  openModal(`<h3>绑定官博</h3>
    <div class="field"><label>微博主页或 uid</label>
      <input id="wb-uid" value="${esc(src ? src.uid : '')}" placeholder="https://weibo.com/u/7882867883"></div>
    <div class="field"><label>导航博链接</label>
      <input id="wb-nav" value="${esc(src && src.nav_mblogid ? `https://weibo.com/${src.uid}/${src.nav_mblogid}` : '')}"
        placeholder="https://weibo.com/7882867883/QyCcH1Tk8"></div>
    <p class="hint">导航博 = 官博置顶那条带「成员名单 + 行程一览」的长文。绑定后点「同步」会重抓它。</p>
    <div class="modal-actions">
      ${src ? '<button class="btn ghost" id="wbUnbind">解绑</button>' : ''}
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="wbSave">保存</button>
    </div>`);
  $('#wbSave').onclick = async () => {
    const rawUid = $('#wb-uid').value.trim();
    const uid = weiboUid(rawUid) || rawUid;
    const nav = weiboMblogid($('#wb-nav').value);
    if (!uid && !nav) return toast('至少填一项');
    await api('/api/sources', { method: 'POST', body: { group_id: gid, uid, nav, screen_name: src?.screen_name || '' } });
    closeModal();
    await refresh();
    renderGroupDetail(gid);
    toast('已绑定');
  };
  if (src) $('#wbUnbind').onclick = async () => {
    await api('/api/sources/' + gid, { method: 'DELETE' });
    closeModal();
    await refresh();
    renderGroupDetail(gid);
    toast('已解绑');
  };
}

/* ---------------- 歌曲库 ---------------- */

/* 原唱名的显示口径：手填的 singer 优先（外来团），
   没填就退回 group_id 指向的本站团体名 */
const NO_ARTIST = '未标原唱';
function songArtist(s) {
  const own = (s.singer || '').trim();
  if (own) return own;
  if (s.group_id) {
    const g = (S.data.groups || []).find(x => x.id === s.group_id);
    if (g) return g.name;
  }
  return NO_ARTIST;
}

/* 卡片上一律优先显示中文译名，没有译名才用原名。
   原名不丢：hover 的 title 里照旧带着，曲库页也一直两个都显示。 */
function songName(s) {
  const cn = String(s.name_cn || '').trim();
  return cn || String(s.title || '');
}

function songMatches(s, kw) {
  if (!kw) return true;
  const hay = [s.title, s.romaji, s.name_cn, s.singer, s.singer_romaji, songArtist(s)];
  try { hay.push(...(JSON.parse(s.aliases || '[]'))); } catch { }
  return hay.some(v => String(v || '').toLowerCase().includes(kw));
}

function renderSongs() {
  const box = $('#songTable');
  const all = S.data.songs || [];
  const kw = (S.sq || '').trim().toLowerCase();

  // 原唱筛选条：只在筛选中出现，避免 180 多个名字铺满屏
  const fbar = $('#songFilter');
  if (S.sartist) {
    fbar.hidden = false;
    fbar.innerHTML = `<span class="songfilter-l">原唱</span>
      <button class="fchip on" data-artist="${esc(S.sartist)}">${esc(S.sartist)}<i class="x">×</i></button>`;
  } else { fbar.hidden = true; fbar.innerHTML = ''; }

  const list = all.filter(s =>
    (!S.sartist || songArtist(s) === S.sartist) && songMatches(s, kw));
  list.sort((a, b) => String(a.title).localeCompare(String(b.title), 'zh'));

  const artists = new Set(all.map(songArtist));
  const played = all.filter(s => Number(s.play_count) > 0).length;
  $('#songSub').textContent = all.length
    ? `${all.length} 首 · ${artists.size} 位原唱${played ? ` · ${played} 首演出过` : ''}`
    : '还没有收录歌曲';

  if (!all.length) {
    box.innerHTML = `<div class="gd-empty"><p>歌曲库还是空的</p>
      <span>点右上角「新建歌曲」，或者直接在某场环节里加曲目时顺手建。</span></div>`;
    return;
  }
  if (!list.length) {
    box.innerHTML = `<p class="empty">没找到匹配的歌<br><span>换个关键词，或者清掉原唱筛选</span></p>`;
    return;
  }

  box.innerHTML = `
    <div class="songrow head">
      <span class="sno">#</span>
      <span class="stitle">歌名</span>
      <span class="sartist">原唱</span>
      <span class="splay">唱过</span>
      <span class="sact"></span>
    </div>` +
    list.map((s, i) => {
      const sub = [s.name_cn, s.romaji].filter(Boolean).join(' · ');
      const n = Number(s.play_count) || 0;
      return `<div class="songrow" data-sid="${s.id}">
        <span class="sno">${String(i + 1).padStart(3, '0')}</span>
        <span class="stitle"><b>${esc(s.title)}</b>${sub ? `<i>${esc(sub)}</i>` : ''}</span>
        <button class="sartist" data-artist="${esc(songArtist(s))}" title="只看这个原唱">${esc(songArtist(s))}</button>
        <span class="splay ${n ? '' : 'zero'}">${n || '—'}</span>
        <span class="sact">
          <button class="iconbtn2" data-edit="${s.id}" title="编辑这首歌">${icon('wrench', 14)}</button>
          <button class="iconbtn2 danger" data-del="${s.id}" title="删除">${icon('trash', 14)}</button>
        </span>
      </div>`;
    }).join('');
}

$('#songSearch').addEventListener('input', e => {
  S.sq = e.target.value;
  renderSongs();
});

$('#newSongBtn').onclick = () => songForm(null);

$('#songFilter').addEventListener('click', e => {
  if (!e.target.closest('[data-artist]')) return;
  S.sartist = null;
  renderSongs();
});

$('#songTable').addEventListener('click', e => {
  const art = e.target.closest('.sartist[data-artist]');
  if (art) {
    const v = art.dataset.artist;
    S.sartist = S.sartist === v ? null : v;
    return renderSongs();
  }
  const ed = e.target.closest('[data-edit]');
  if (ed) return songForm(S.data.songs.find(x => x.id === Number(ed.dataset.edit)));
  const del = e.target.closest('[data-del]');
  if (del) return deleteSong(Number(del.dataset.del));
  const row = e.target.closest('.songrow[data-sid]');
  if (!row) return;
  songForm(S.data.songs.find(x => x.id === Number(row.dataset.sid)));
});

async function deleteSong(id) {
  const s = S.data.songs.find(x => x.id === id);
  if (!s) return;
  const n = Number(s.play_count) || 0;
  if (!confirm(`删除「${s.title}」？${n ? `\n它已经被 ${n} 场演出用到了，删掉后这些场次的曲目里也会消失。` : ''}`)) return;
  await api('/api/songs/' + id, { method: 'DELETE' });
  await refresh();
  renderSongs();
  toast('已删除');
}

/* 新建 / 编辑歌曲。原唱既可以从本站团体里挑（写上 group_id，团体页曲库也跟着有），
   也可以手填外团名字（AKB48 / わーすた 这类不在库里的）。 */
function songForm(s) {
  const editing = !!s;
  const cur = s || {};
  const groups = [...(S.data.groups || [])].sort((a, b) => String(a.name).localeCompare(String(b.name), 'zh'));
  const singers = [...new Set((S.data.songs || []).map(songArtist).filter(Boolean))].sort();
  const boundGid = cur.group_id ? String(cur.group_id) : '';
  openModal(`<h3>${editing ? '编辑歌曲' : '新建歌曲'}</h3>
    <div class="field"><label>歌名</label>
      <input id="sgTitle" value="${esc(cur.title || '')}" placeholder="例：#ラブコード"></div>
    <div class="grid2">
      <div class="field"><label>译名<span class="hint">中文</span></label>
        <input id="sgCn" value="${esc(cur.name_cn || '')}" placeholder="例：小星星"></div>
      <div class="field"><label>罗马音<span class="hint">歌名读音</span></label>
        <input id="sgRomaji" value="${esc(cur.romaji || '')}" placeholder="例：hoshi wo kazoete"></div>
    </div>
    <div class="grid2">
      <div class="field"><label>原唱</label>
        <input id="sgSinger" list="sgSingerList" value="${esc(cur.singer || '')}" placeholder="例：iLiFE! / AKB48">
        <datalist id="sgSingerList">${singers.map(x => `<option value="${esc(x)}">`).join('')}</datalist></div>
      <div class="field"><label>原唱罗马音</label>
        <input id="sgSingerRomaji" value="${esc(cur.singer_romaji || '')}" placeholder="例：wa-suta"></div>
    </div>
    <div class="field"><label>归属团体<span class="hint">选填，本站团体才有</span></label>
      <select id="sgGroup">
        <option value="">不关联</option>
        ${groups.map(g => `<option value="${g.id}" ${boundGid === String(g.id) ? 'selected' : ''}>${esc(g.name)}</option>`).join('')}
      </select></div>
    <p class="hint">原唱只记「谁是原唱」，不限制谁来唱——任何环节都能选这首歌。</p>
    <div class="modal-actions">
      ${editing ? `<button class="btn ghost danger" id="sgDel">删除</button>` : ''}
      <span class="spacer"></span>
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="sgSave">${editing ? '保存' : '创建'}</button>
    </div>`);
  setTimeout(() => $('#sgTitle')?.focus(), 40);

  const payload = () => {
    const singer = $('#sgSinger').value.trim();
    const gid = $('#sgGroup').value ? Number($('#sgGroup').value) : null;
    return {
      title: $('#sgTitle').value.trim(),
      name_cn: $('#sgCn').value.trim() || null,
      romaji: $('#sgRomaji').value.trim() || null,
      singer: singer || null,
      singer_romaji: $('#sgSingerRomaji').value.trim() || null,
      group_id: gid,
    };
  };

  $('#sgSave').onclick = async () => {
    const body = payload();
    if (!body.title) return toast('歌名必填');
    if (editing) await api('/api/songs/' + cur.id, { method: 'PATCH', body });
    else await api('/api/songs', { method: 'POST', body });
    closeModal();
    await refresh();
    renderSongs();
    toast(editing ? '已保存' : `已收录：${body.title}`);
  };
  if (editing) $('#sgDel').onclick = () => { closeModal(); deleteSong(cur.id); };
}

/* ---------------- 设置 · 微博账号池 ---------------- */

const ACC_STATUS = { ok: '可用', fail: '失败', unknown: '未验证' };
// 上次体检结果留在内存：切走再回来不必重打一遍微博（一次体检 4 个请求，限速 3 秒/次）
S.probe = S.probe || null;

function firstBad(p) {
  const bad = (p?.checks || []).find(c => !c.ok);
  return bad ? `${bad.label}：${bad.detail}` : '检测没通过';
}

function accSummaryText(s) {
  if (!s || !s.total) {
    return '还没配账号 · 现在走匿名 visitor，只能读单条博文，翻不了时间线和搜索';
  }
  const head = `${s.total} 个账号 · ${s.ok} 个可用${s.fail ? ` · ${s.fail} 个失败` : ''}`;
  return s.next ? `${head} · 下一个用「${s.next.name}」` : `${head} · 没有能用的，实际会退回匿名 visitor`;
}

function accRow(a) {
  const st = ACC_STATUS[a.status] || a.status;
  const meta = [];
  if (a.ok_count) meta.push(`成功 ${a.ok_count} 次`);
  if (a.fail_count) meta.push(`失败 ${a.fail_count} 次`);
  if (a.last_used_at) meta.push(`最近 ${a.last_used_at.slice(5, 16)}`);
  meta.push(`SUB …${a.cookie.tail || '????'} · ${a.cookie.len} 字节`);
  return `<div class="accrow ${a.enabled ? '' : 'off'}" data-id="${a.id}">
    <span class="adot ${a.status}"></span>
    <div class="amain">
      <div class="aname">${esc(a.name)}<i class="atag ${a.status}">${st}</i>${a.enabled ? '' : '<i class="atag off">已停用</i>'}</div>
      <div class="ameta">${esc(meta.join(' · '))}</div>
      ${a.status === 'fail' && a.reason ? `<div class="afail">${esc(a.reason)}</div>` : ''}
    </div>
    <div class="aacts">
      <button class="alnk" data-a="test">测试</button>
      <button class="alnk" data-a="edit">编辑</button>
      <button class="alnk" data-a="toggle">${a.enabled ? '停用' : '启用'}</button>
      <button class="alnk danger" data-a="del">删除</button>
    </div>
  </div>`;
}

function accCard(s) {
  const list = (S.accs || []).map(accRow).join('');
  return `<div class="setcard">
    <div class="setcard-h">
      <div>
        <h3>微博账号池</h3>
        <p class="sethint">抓取时按「可用 → 未验证 → 失败」轮着用，谁 403 就记一次失败并换下一个，全池都不行才退回匿名。Cookie 只存服务端，这里只看得到字段名和末四位。</p>
      </div>
      <span class="setmeta">${s.total ? `${s.ok || 0}/${s.enabled || 0} 可用` : '未配置'}</span>
    </div>
    ${list || `<div class="setempty">还没有账号<br><span style="color:var(--ink-4)">不放登录 Cookie 时只能读单条博文；想要自动翻主办方博文、用关键词搜索，得放一个。</span></div>`}
    <div class="setfoot">
      ${s.manual_file ? '<span class="badge warn">data/weibo_cookie.txt 也在，排在账号池之后使用</span>' : ''}
      <span class="badge">匿名 visitor 缓存 ${s.visitor_age_h === null || s.visitor_age_h === undefined ? '无' : s.visitor_age_h + ' 小时'} / ${s.visitor_ttl_h} 小时</span>
    </div>
  </div>`;
}

/* 体检没通过时给一句能动手的结论，而不是让用户自己看 ok=-100 */
function probeAdvice(res) {
  if (!res || res.login) return '';
  const by = k => (res.checks || []).find(c => c.key === k) || {};
  const prof = by('profile'), tl = by('timeline');
  if (!prof.ok && /-100|-101|返回空|403/.test(`${prof.detail}`)) {
    return '这个 Cookie 已经无效或过期（微博返回 ok=-100），重新登录后复制一份新的。';
  }
  if (prof.ok && !tl.ok) {
    return '这个 Cookie 是访客态：能读单条博文，但读不了别人的时间线。把浏览器里登录后的整串 Cookie 复制过来才有用。';
  }
  if (/403|风控/.test(`${tl.detail}`)) {
    return '账号被风控了（时间线 403）。隔一会儿再试，或者先登录微博刷两条正常内容。';
  }
  return '没通过：先确认 Cookie 是登录态、没过期，再试一次。';
}

/* 主办方账号（抓取源）：拼盘活动的官宣只由主办方发，阶段 B 按这张表翻博文 */
function srcCard(items) {
  const list = (items || []).map(s => `<div class="accrow ${s.enabled ? '' : 'off'}" data-sid="${s.id}">
    <span class="adot ${s.enabled ? 'ok' : 'unknown'}"></span>
    <div class="amain">
      <div class="aname">${esc(s.name)}${s.screen_name && s.screen_name !== s.name ? `<i class="atag unknown">@${esc(s.screen_name)}</i>` : ''}</div>
      <div class="ameta">uid ${esc(s.uid)}${s.series ? ' · ' + esc(s.series) : ''}${s.note ? ' · ' + esc(s.note) : ''}</div>
    </div>
    <div class="aacts">
      <button class="alnk" data-sa="toggle">${s.enabled ? '停用' : '启用'}</button>
      <button class="alnk danger" data-sa="del">删除</button>
    </div>
  </div>`).join('');
  return `<div class="setcard">
    <div class="setcard-h">
      <div><h3>主办方账号</h3>
        <p class="sethint">拼盘/系列活动的官宣只由主办方发。按这几个号翻博文找官宣，比逐场搜关键词可靠得多；一个号可以管多个系列。</p></div>
      <span class="setmeta">${(items || []).length || '未配置'}</span>
    </div>
    ${list || `<div class="setempty">还没配主办方<br><span style="color:var(--ink-4)">没有主办号时，只能一场一场贴官宣链接。</span></div>`}
  </div>`;
}

function probeCard(res) {
  const perAcc = (res?.accounts || []).length
    ? `<div class="pcheck">${res.accounts.map(a => `<div class="pcrow ${a.login ? 'ok' : 'no'}">
        <span class="pcmark">${a.login ? '✓' : '×'}</span>
        <span class="pclabel">${esc(a.name)}</span>
        <span class="pcdetail" title="${esc(a.detail || '')}">${esc(a.detail || '')}</span>
      </div>`).join('')}</div>
      <p class="sethint">能翻时间线的账号：${res.can_crawl || 0} / ${res.accounts.length} 个（翻博文、搜索必须能翻时间线）</p>`
    : '';
  const body = res
    ? `<div class="pcheck">${(res.checks || []).map(c => `<div class="pcrow ${c.ok ? 'ok' : 'no'}">
        <span class="pcmark">${c.ok ? '✓' : '×'}</span>
        <span class="pclabel">${esc(c.label)}</span>
        <span class="pcdetail" title="${esc(c.detail || '')}">${esc(c.detail || '')}</span>
      </div>`).join('')}</div>
      <p class="sethint">本次身份：${esc(res.source || '—')} · ${esc(res.at || '')} · ${res.login ? '登录态，能翻博文和搜索' : '非登录态，只能读单条博文'}</p>
      ${res.login ? '' : `<p class="sethint warn">${esc(probeAdvice(res))}</p>`}
      ${perAcc}`
    : `<div class="setempty">还没检测<br><span style="color:var(--ink-4)">点「体检」会真的打一次微博，看当前身份能做什么。</span></div>`;
  return `<div class="setcard">
    <div class="setcard-h">
      <div><h3>抓取能力体检</h3>
        <p class="sethint">匿名也能读单条博文和用户资料，但读不了别人的时间线、也过不了搜索 —— 那两项才说明 Cookie 是登录态。</p></div>
      <button class="btn ghost sm" id="probeBtn">体检</button>
    </div>
    ${body}
  </div>`;
}

async function renderSettings() {
  const [d, src] = await Promise.all([api('/api/weibo/accounts'), api('/api/weibo/sources')]);
  S.accs = d.items || [];
  S.srcs = src.items || [];
  const s = d.summary || {};
  $('#setSub').textContent = accSummaryText(s);
  $('#settingsBody').innerHTML = accCard(s) + probeCard(S.probe) + srcCard(S.srcs);
  $('#settingsBody').onclick = async e => {
    const btn = e.target.closest('.accrow [data-a]');
    if (btn) {
      e.preventDefault();
      return accAction(Number(btn.closest('.accrow').dataset.id), btn.dataset.a, btn);
    }
    const sbtn = e.target.closest('.accrow [data-sa]');
    if (sbtn) {
      e.preventDefault();
      return srcAction(Number(sbtn.closest('.accrow').dataset.sid), sbtn.dataset.sa);
    }
    if (e.target.closest('#probeBtn')) return runProbe();
  };
}

async function srcAction(id, act) {
  const item = (S.srcs || []).find(x => x.id === id);
  if (!item) return;
  if (act === 'toggle') {
    await api(`/api/weibo/sources/${id}`, { method: 'PATCH', body: { enabled: !item.enabled } });
    await renderSettings();
    return toast(item.enabled ? `已停用「${item.name}」` : `已启用「${item.name}」`);
  }
  if (act === 'del') {
    if (!confirm(`从抓取源里删掉「${item.name}」？\n（只是不再翻它的博文，已经入库的活动不受影响）`)) return;
    await api(`/api/weibo/sources/${id}`, { method: 'DELETE' });
    await renderSettings();
    return toast('已删除');
  }
}

async function accAction(id, act, btn) {
  const acc = (S.accs || []).find(a => a.id === id);
  if (!acc) return;
  if (act === 'edit') return accForm(acc);
  if (act === 'del') return accDelete(acc);
  if (act === 'toggle') {
    await api(`/api/weibo/accounts/${id}`, { method: 'PATCH', body: { enabled: !acc.enabled } });
    await renderSettings();
    return toast(acc.enabled ? `已停用「${acc.name}」` : `已启用「${acc.name}」`);
  }
  if (act === 'test') {
    const old = btn.textContent;
    btn.textContent = '检测中…'; btn.disabled = true;
    try {
      const r = await api(`/api/weibo/accounts/${id}/test`, { method: 'POST' });
      await renderSettings();
      toast(r.probe?.login ? `「${acc.name}」登录态可用` : `「${acc.name}」${firstBad(r.probe || {})}`, 3200);
    } finally {
      btn.disabled = false; btn.textContent = old;
    }
  }
}

async function runProbe() {
  const btn = $('#probeBtn');
  if (!btn) return;
  btn.textContent = '检测中…'; btn.disabled = true;
  try {
    S.probe = await api('/api/weibo/health/probe', { method: 'POST' });
    await renderSettings();
    toast(S.probe?.login ? '登录态可用，能翻博文和搜索' : firstBad(S.probe || {}), 3200);
  } finally {
    const b2 = $('#probeBtn');
    if (b2) { b2.disabled = false; b2.textContent = '体检'; }
  }
}

function accForm(acc) {
  const editing = !!acc;
  openModal(`<h3>${editing ? '编辑账号 · ' + esc(acc.name) : '添加微博账号'}</h3>
    <div class="field"><label>备注名<span class="hint">自己认得就行，比如「主号」「备用」</span></label>
      <input id="accName" value="${esc(acc?.name || '')}" placeholder="例：主号"></div>
    <div class="field"><label>Cookie${editing ? '<span class="hint">留空 = 不改动</span>' : ''}</label>
      <textarea id="accCookie" rows="4" placeholder="浏览器 F12 → Network → 随便点一个 weibo.com 的请求 → 复制请求头里 Cookie 的整串（要含 SUB=…）"></textarea>
      <p class="hint">带不带 "Cookie:" 前缀都认得；换行会自动收掉。存进服务端后这里再也看不到原文，只显示字段名和末四位。</p>
      <details class="howto"><summary>怎么拿这个 Cookie</summary>
        <ol>
          <li>浏览器登录 weibo.com（要真的登录，不是访客）</li>
          <li>F12 → Network → 刷新页面 → 点任意一个 weibo.com 的请求</li>
          <li>Request Headers 里 <code>Cookie:</code> 后面那一整串复制过来</li>
        </ol>
        <p class="hint">微信 / QQ 里粘过来的换行、缩进都没关系，会自动整理。多账号就多建几条，抓取时轮着用。</p>
      </details></div>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn solid" id="accOk">${editing ? '保存并检测' : '添加并检测'}</button>
    </div>`);
  $('#accOk').onclick = async () => {
    const name = $('#accName').value.trim();
    const cookie = $('#accCookie').value.trim();
    if (!editing && !cookie) return toast('先粘贴 Cookie');
    const btn = $('#accOk');
    btn.disabled = true; btn.textContent = '检测中…';
    try {
      if (editing) {
        const body = { name };
        if (cookie) body.cookie = cookie;
        const r = await api('/api/weibo/accounts/' + acc.id, { method: 'PATCH', body });
        closeModal();
        await renderSettings();
        toast(r.probe ? (r.probe.login ? '已保存 · 登录态可用' : '已保存 · ' + firstBad(r.probe)) : '已保存', 3200);
      } else {
        const r = await api('/api/weibo/accounts', { method: 'POST', body: { name, cookie } });
        closeModal();
        await renderSettings();
        toast(r.probe?.login ? '已添加 · 登录态可用' : '已添加 · ' + firstBad(r.probe || {}), 3200);
      }
    } finally {
      const b2 = $('#accOk');
      if (b2) { b2.disabled = false; b2.textContent = editing ? '保存并检测' : '添加并检测'; }
    }
  };
}

function accDelete(acc) {
  openModal(`<h3>删除账号</h3>
    <p class="delname">${esc(acc.name)}</p>
    <p class="hint">删掉后它的 Cookie 立即从池里移除。只是暂时不想用，点「停用」就行。</p>
    <div class="modal-actions">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn danger" id="accDel">删除</button>
    </div>`);
  $('#accDel').onclick = async () => {
    await api('/api/weibo/accounts/' + acc.id, { method: 'DELETE' });
    closeModal();
    await renderSettings();
    toast(`已删除「${acc.name}」`);
  };
}

$('#addAccBtn').onclick = () => accForm(null);

/* ---------------- 杂项 ---------------- */

function lightbox(src) {
  const el = document.createElement('div');
  el.className = 'lightbox';
  el.innerHTML = `<img src="${src}">`;
  el.onclick = () => el.remove();
  document.body.appendChild(el);
}

$('#newGroupBtn').onclick = () => groupForm(null);

// 深链：?view=idols&iid=1 / ?view=groups&gid=5
const q = new URLSearchParams(location.search);
if (q.get('gid')) S.gid = Number(q.get('gid'));
if (q.get('iid')) S.iid = Number(q.get('iid'));
refresh().then(() => {
  // 深链 #/e/12 优先：刷新 / 分享进来直接落在那场活动上
  if (openFromHash()) return;
  if (q.get('view') && q.get('view') !== 'calendar') switchView(q.get('view'));
});

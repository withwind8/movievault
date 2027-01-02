"""前端模板 JS 冒烟测试：用 Node + 极简 DOM stub 运行真实模板脚本，
覆盖播放器打开/字幕切换/进度记忆/错误兜底/卡片播放按钮/AUTH_ENABLED 等交互。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent.parent
TEMPLATE = PROJECT / "app" / "templates" / "index.html"

MOVIES = [
    {
        "subject_id": "42", "title": "测试影片", "original_title": "", "year": 2020,
        "rating": 8.1, "rating_count": 100, "genres": ["剧情"], "countries": ["中国"],
        "languages": ["中文"], "directors": ["导演"], "actors": ["主演甲", "主演乙"], "duration": "100分钟",
        "summary": "", "cover": "/posters/42.webp", "url": "https://movie.douban.com/subject/42/",
        "query_cn": "测试影片", "query_en": "", "local": True, "watched": True,
        "my_rating": 4, "my_date": "2024-01-02", "comment": "", "files": ["movie.mp4"],
        "folder": "", "folders": [""], "file_mtime": 1700000000, "file_size": 2000, "playable": True,
        "subtitles": [
            {"index": 0, "label": "中文", "lang": "zh"},
            {"index": 1, "label": "English", "lang": "en"},
        ],
    },
    {
        "subject_id": "43", "title": "仅记录影片", "original_title": "", "year": 2019,
        "rating": None, "rating_count": None, "genres": [], "countries": ["日本"], "languages": [],
        "directors": [], "actors": [], "duration": "", "summary": "", "cover": "",
        "url": "https://movie.douban.com/subject/43/", "query_cn": "", "query_en": "",
        "local": False, "watched": True, "my_rating": None, "my_date": "", "comment": "",
        "files": [], "folder": "", "folders": [], "file_mtime": 0, "playable": False,
        "subtitles": [],
    },
]

PRELUDE = r"""
// ---- 极简 DOM / localStorage stub ----
const __store = {};
globalThis.__store = __store;
globalThis.localStorage = {
  getItem: k => (Object.prototype.hasOwnProperty.call(__store, k) ? __store[k] : null),
  setItem: (k, v) => { __store[k] = String(v); },
  removeItem: k => { delete __store[k]; },
};
class ClassList {
  constructor(){ this._s = new Set(); }
  add(x){ this._s.add(x); }
  remove(x){ this._s.delete(x); }
  toggle(x, force){
    if(force === undefined){ if(this._s.has(x)){ this._s.delete(x); return false; } this._s.add(x); return true; }
    if(force) this._s.add(x); else this._s.delete(x);
    return !!force;
  }
  contains(x){ return this._s.has(x); }
}
class El {
  constructor(tag='div', id=''){
    this.tagName = String(tag).toUpperCase(); this.id = id;
    this.classList = new ClassList();
    this.children = []; this._attrs = {}; this._listeners = {}; this._sub = {};
    this.style = { setProperty(k, v){ this[k] = String(v); }, removeProperty(k){ delete this[k]; } };
    this.dataset = {}; this._innerHTML = ''; this.textContent = '';
    this.value = ''; this.hidden = false; this.disabled = false; this.textTracks = [];
  }
  set innerHTML(v){ this._innerHTML = String(v); }
  get innerHTML(){ return this._innerHTML; }
  appendChild(c){
    this.children.push(c);
    if(c.tagName === 'TRACK' && this.tagName === 'VIDEO'){
      this.textTracks.push({ mode: 'disabled', label: c._attrs.label, language: c._attrs.srclang, _el: c });
    }
    return c;
  }
  removeChild(c){
    const i = this.children.indexOf(c);
    if(i >= 0) this.children.splice(i, 1);
    if(c.tagName === 'TRACK') this.textTracks = this.textTracks.filter(t => t._el !== c);
    return c;
  }
  get firstChild(){ return this.children[0] || null; }
  addEventListener(type, fn){ (this._listeners[type] || (this._listeners[type] = [])).push(fn); }
  _emit(type, evt){
    const e = Object.assign({ target: this, preventDefault(){}, stopPropagation(){} }, evt || {});
    for(const fn of (this._listeners[type] || [])) fn(e);
  }
  setAttribute(k, v){ this._attrs[k] = String(v); }
  getAttribute(k){ return (k in this._attrs) ? this._attrs[k] : null; }
  removeAttribute(k){ delete this._attrs[k]; }
  set src(v){ this._attrs.src = String(v); }
  get src(){ return this._attrs.src || ''; }
  querySelector(sel){ return this._sub[sel] || (this._sub[sel] = new El('div')); }
  querySelectorAll(){ return []; }
  closest(){ return null; }
  focus(){}
  select(){}
  getBoundingClientRect(){ return this._rect || { top: 0, bottom: 0 }; }
  load(){ this.loaded = true; }
  play(){ this.playing = true; return Promise.resolve(); }
  pause(){ this.playing = false; }
}
globalThis.__El = El;
const __els = {};
globalThis.__els = __els;
const __TAGS = { '#playerVideo': 'video', '#playerSub': 'select', '#playerDownload': 'a' };
function __byId(sel){
  if(__els[sel]) return __els[sel];
  const e = new El(__TAGS[sel] || 'div', sel.replace(/^#/, ''));
  if(sel === '#logoutBtn' || sel === '#syncWrap') e.hidden = true;  // 模板中初始带 hidden 属性
  return (__els[sel] = e);
}
const __sortBtns = ['rating','mine','year','title','watched','wish','mtime'].map(s => {
  const e = new El('button'); e.dataset.sort = s; e.textContent = s; return e;
});
globalThis.__sortBtns = __sortBtns;
const __doc = {
  _listeners: {},
  body: new El('body'),
  activeElement: null,
  querySelector(sel){ return __byId(sel); },
  querySelectorAll(sel){ return sel === '.sort-btn' ? __sortBtns : []; },
  createElement(tag){ return new El(tag); },
  addEventListener(type, fn){ (this._listeners[type] || (this._listeners[type] = [])).push(fn); },
  removeEventListener(type, fn){ this._listeners[type] = (this._listeners[type] || []).filter(f => f !== fn); },
  _emit(type, evt){ for(const fn of (this._listeners[type] || [])) fn(evt); },
};
globalThis.document = __doc;
globalThis.window = { scrollY: 0, innerWidth: 1200, innerHeight: 800, ontouchstart: null,
  _listeners: {},
  addEventListener(type, fn){ (this._listeners[type] || (this._listeners[type] = [])).push(fn); },
  _emit(type, evt){ for(const fn of (this._listeners[type] || [])) fn(evt || {}); },
  scrollTo(o){ this._scrollTo = o; if(typeof o.top === 'number') this.scrollY = o.top; } };
globalThis.requestAnimationFrame = f => { f(); return 0; };
globalThis.getComputedStyle = () => ({ columnGap: '16px', rowGap: '16px', top: '59px' });
globalThis.IntersectionObserver = class { constructor(cb){ this.cb = cb; } observe(){} disconnect(){} };
globalThis.__fetchCalls = [];
globalThis.__versionState = { etag: '"etag-v1"', movies: null };
globalThis.fetch = (url, opts) => {
  __fetchCalls.push({url, opts});
  if(url === '/api/data-version') return Promise.resolve({ ok: true, status: 200,
    json: () => Promise.resolve({ etag: __versionState.etag, count: (__versionState.movies || MOVIES).length }) });
  if(url === '/api/movies') return Promise.resolve({ ok: true, status: 200,
    json: () => Promise.resolve(__versionState.movies || MOVIES) });
  return Promise.resolve({ ok: true, status: 200,
    json: () => Promise.resolve({ local_added: ['a.mp4'], posters_downloaded: 1, errors: [] }) });
};
globalThis.location = { href: '/', search: '', replace(u){ this.href = u; }, reload(){} };
"""

POSTLUDE = r"""
function assert(cond, msg){ if(!cond){ console.error('ASSERT FAILED:', msg); process.exit(1); } }

const gridEl = __els['#grid'];
assert(gridEl.innerHTML.includes('data-play="42"'), 'play button for playable movie');
assert(!gridEl.innerHTML.includes('data-play="43"'), 'no play button for non-local movie');
assert(__els['#logoutBtn'].hidden === false, 'logout button visible when AUTH_ENABLED=1');
assert(__els['#resultInfo'].innerHTML.includes('2'), 'result count rendered');

// 海报按需加载：不使用原生 lazy 与内联 onload/onerror，避免预取过远和 Chrome 干预告警
const sampleCard = cardHTML(MOVIES[0]);
assert(sampleCard.includes('data-src="/posters/42.webp"'), 'poster uses data-src');
assert(!sampleCard.includes('loading="lazy"') && !sampleCard.includes('onload=') && !sampleCard.includes('onerror='), 'no lazy/onload/onerror');
assert(sampleCard.includes('movie.douban.com/subject/42/'), 'douban link derived from sid');
const fakeCards = Array.from({length: 27}, () => { const c = new El('a'); c.offsetWidth = 200; c.offsetHeight = 400; return c; });
const origQA = gridEl.querySelectorAll;
gridEl.querySelectorAll = sel => (sel === '.card' ? fakeCards : []);
gridEl.clientWidth = 9 * 200 + 8 * 16;
gridEl.getBoundingClientRect = () => ({ top: 200 });
assert(visiblePosterRange().end === 27, 'visible 2 rows + 1 buffered row = 3 rows');
window.innerHeight = 600;
assert(visiblePosterRange().end === 18, 'visible 1 row + 1 buffered row = 2 rows');
window.innerHeight = 800;
gridEl.querySelectorAll = origQA;

// 打开播放器
openPlayer('42');
const video = __els['#playerVideo'];
assert(__els['#playerModal'].classList.contains('open'), 'modal opened');
assert(video.children.length === 2, 'two subtitle tracks');
assert(__els['#playerSub'].value === '0', 'default zh subtitle selected');
assert(video.getAttribute('src') === '/media/42', 'video src set');
assert(__els['#playerDownload'].href === '/media/42?download=1', 'download link');
assert(video.textTracks[0].mode === 'showing' && video.textTracks[1].mode === 'disabled', 'zh track shown');
assert(document.body.classList.contains('modal-open'), 'body scroll locked');

// 切换字幕并记住偏好
__els['#playerSub'].value = '1';
__els['#playerSub']._emit('change');
assert(video.textTracks[0].mode === 'disabled' && video.textTracks[1].mode === 'showing', 'en track shown');
assert(JSON.parse(__store['movievault_player_pref_v1']).sub === 'en', 'subtitle pref saved');

// 进度保存 -> 关闭 -> 重开恢复
video.currentTime = 120;
video._emit('timeupdate');
assert(JSON.parse(__store['movievault_progress_v1'])['42'] === 120, 'progress saved');
closePlayer();
assert(!__els['#playerModal'].classList.contains('open'), 'modal closed');
assert(video.getAttribute('src') === null, 'video src cleared');
openPlayer('42');
video.duration = 1000;
video._emit('loadedmetadata');
assert(video.currentTime === 120, 'progress restored');
assert(__els['#playerToast'].textContent.includes('2:00'), 'resume toast shown');

// 播放失败提示（浏览器不支持的格式等）
video._emit('error');
assert(__els['#playerError'].hidden === false, 'error overlay shown');
assert(__els['#playerError'].innerHTML.includes('/media/42?download=1'), 'error has download link');

// 关闭按钮
__els['#playerClose']._emit('click');
assert(!__els['#playerModal'].classList.contains('open'), 'closed by button');

// 卡片播放按钮事件委托：阻止卡片跳转并打开播放器
let prevented = false, stopped = false;
const fakeBtn = { getAttribute: k => (k === 'data-play' ? '42' : null) };
gridEl._emit('click', {
  target: { closest: sel => (sel === '[data-play]' ? fakeBtn : null) },
  preventDefault(){ prevented = true; },
  stopPropagation(){ stopped = true; },
});
assert(prevented && stopped, 'card default navigation prevented');
assert(__els['#playerModal'].classList.contains('open'), 'player opened from card click');
closePlayer();

// ESC 关闭
openPlayer('42');
document._emit('keydown', { key: 'Escape' });
assert(!__els['#playerModal'].classList.contains('open'), 'closed by Escape');

// 排序按钮点击写入 UI 状态，并将卡片流拉回首张卡片
__sortBtns[0]._emit('click');
assert(typeof __store['movievault_ui_state_v1'] === 'string', 'ui state saved');
__els['#toolbar'].classList.add('toolbar-hidden');
__els['#toolbar'].offsetHeight = 110;
const origGridRect = __els['#grid'].getBoundingClientRect;
__els['#grid'].getBoundingClientRect = () => ({ top: 900 });
window.scrollY = 800;
__sortBtns[1]._emit('click');
assert(!__els['#toolbar'].classList.contains('toolbar-hidden'), 'sort click restores toolbar');
assert(window._scrollTo.behavior === 'smooth' && window._scrollTo.top === 800 + 900 - (59 + 110),
       'sort click scrolls back to first card below toolbar');
__els['#grid'].getBoundingClientRect = origGridRect;
window.scrollY = 0;

// 筛选：观看状态 / 片源 / 评分为单选（含「全部」不限态），评分含 6 分以下
const fdefs = Object.fromEntries(FILTERS.map(d => [d.key, d]));
assert(!fdefs.watch.multi && !fdefs.local.multi && !fdefs.rating.multi, 'watch/local/rating are single-select');
assert(fdefs.rating.opts.some(o => o.value === 'lt6'), 'rating has <6 option');
assert(optionMatch({rating:5.5}, 'rating', 'lt6') && !optionMatch({rating:6.0}, 'rating', 'lt6'), 'lt6 matches only <6');
assert(fdefs.watch.menu.innerHTML.includes('data-value=""'), 'single has all option');
assert(state.watch === '' && !filterActive(fdefs.watch), 'single defaults to all');

// 多选默认清空（表现仍为全部），工具条含清空与全选
const countryDef = fdefs.country;
assert(state.country.length === 0, 'multi defaults to empty (all)');
assert(countryDef.menu.innerHTML.includes('data-act="all"'), 'multi has select-all');
assert(countryDef.menu.innerHTML.includes('data-act="clear"'), 'multi has clear');
assert(__els['#resultInfo'].innerHTML.includes('2'), 'all shown by default');

state.watch = 'yes'; render();
assert(state.watch === 'yes' && __els['#resultInfo'].innerHTML.includes('2'), 'single watch selected');
state.watch = ''; render();

// 想看：观看状态单选新增「想看」，卡片显示想看标记与日期，排序「最近想看」排在想看组前
assert(fdefs.watch.opts.map(o => String(o.value)).join(',') === 'yes,wish,no', 'watch filter includes wish');
assert(optionMatch({watched:false, wish:true}, 'watch', 'wish'), 'wish matches unwatched wish item');
assert(!optionMatch({watched:true, wish:true}, 'watch', 'wish'), 'watched item is not treated as wish-only');
assert(optionMatch({watched:false, wish:false}, 'watch', 'no'), 'unwatched and not wish matches no');
assert(!optionMatch({watched:false, wish:true}, 'watch', 'no'), 'wish item is not in unwatched group');
const wishCard = cardHTML({subject_id:'77', title:'想看卡片', wish:true, wish_date:'2024-03-05', rating:7.2});
assert(wishCard.includes('♡ 想看') && wishCard.includes('2024-03-05'), 'wish card shows badge and date');
const watchedWishCard = cardHTML({subject_id:'78', title:'既看又想', watched:true, wish:true, wish_date:'2024-03-05', my_date:'2024-04-01'});
assert(!watchedWishCard.includes('♡ 想看'), 'watched card takes precedence over wish badge');
state.watch = 'wish'; render();
assert(__els['#resultInfo'].innerHTML.includes('0'), 'wish filter applies against fixture list');
state.watch = ''; render();
const wishSortSample = [
  {title:'A', wish:false, rating:8},
  {title:'B', wish:true, wish_date:'2024-01-01 08:00:00', rating:7},
  {title:'C', wish:true, wish_date:'2024-03-01 09:00:00', rating:6},
];
state.sort = 'wish'; state.sortDir = 'desc';
assert(sortList(wishSortSample.slice()).map(x=>x.title).join(',') === 'C,B,A', 'wish desc puts latest wish first');
state.sortDir = 'asc';
assert(sortList(wishSortSample.slice()).map(x=>x.title).join(',') === 'B,C,A', 'wish asc reverses wish group');
state.sort = 'rating'; state.sortDir = 'desc';

// 年份排序精确到上映日期：同一年按 release_date 排，没有日期的回退年份
const yearSortSample = [
  {title:'晚', year:2020, release_date:'2020-08-01', rating:8},
  {title:'早', year:2020, release_date:'2020-02-01', rating:7},
  {title:'旧', year:2019, release_date:'2019-12-01', rating:6},
  {title:'仅年', year:2020, release_date:'', rating:5},
];
state.sort = 'year'; state.sortDir = 'asc';
assert(sortList(yearSortSample.slice()).map(x=>x.title).join(',') === '旧,仅年,早,晚', 'year asc sorts by release date with fallback');
state.sortDir = 'desc';
assert(sortList(yearSortSample.slice()).map(x=>x.title).join(',') === '晚,早,仅年,旧', 'year desc sorts by release date with fallback');
state.sort = 'rating'; state.sortDir = 'desc';

// 精确时间排序：同一天内按具体时分秒排序，界面仍只显示到天
const timeSortSample = [
  {title:'早', watched:true, my_date:'2024-05-01 08:15:30', rating:8},
  {title:'晚', watched:true, my_date:'2024-05-01 23:40:05', rating:7},
  {title:'中', watched:true, my_date:'2024-05-01 12:00:00', rating:6},
];
state.sort = 'watched'; state.sortDir = 'desc';
assert(sortList(timeSortSample.slice()).map(x=>x.title).join(',') === '晚,中,早', 'watched sorts by exact timestamp desc');
state.sortDir = 'asc';
assert(sortList(timeSortSample.slice()).map(x=>x.title).join(',') === '早,中,晚', 'watched sorts by exact timestamp asc');
state.sort = 'rating'; state.sortDir = 'desc';
const dayCard = cardHTML({subject_id:'79', title:'精确时间', watched:true, my_date:'2024-05-01 23:40:05', wish_date:'2024-05-02 01:02:03', wish:true});
assert(dayCard.includes('2024-05-01') && !dayCard.includes('23:40:05'), 'watched date displays day precision only');
const wishDayCard = cardHTML({subject_id:'80', title:'想看时间', wish:true, wish_date:'2024-05-02 01:02:03'});
assert(wishDayCard.includes('2024-05-02') && !wishDayCard.includes('01:02:03'), 'wish date displays day precision only');
state.rating = 'lt6'; render();
assert(__els['#resultInfo'].innerHTML.includes('0'), 'lt6 filters out both movies');
state.rating = ''; render();

countryDef.menu._emit('click', { target: { getAttribute: k => (k === 'data-act' ? 'clear' : null), closest: () => null } });
assert(state.country.length === 0 && __els['#resultInfo'].innerHTML.includes('2'), 'clear shows all');
countryDef.menu._emit('click', { target: { getAttribute: k => (k === 'data-act' ? 'all' : null), closest: () => null } });
assert(state.country.length === countryDef.allValues.length && __els['#resultInfo'].innerHTML.includes('2'), 'select-all shows all');

// 播放器标题栏实用信息（含主演），单行不换行
openPlayer('42');
const meta = __els['#playerMeta'].innerHTML;
assert(meta.includes('8.1') && meta.includes('导演') && meta.includes('主演') && meta.includes('100分钟') && meta.includes('已看'), 'player meta info');

// 「我的评价」筛选（多选：5~1 星及无评价）位于豆瓣评分之后
const myDef = fdefs.my_rating;
assert(myDef && myDef.multi, 'my rating is multi-select');
assert(FILTERS.findIndex(d => d.key === 'my_rating') === FILTERS.findIndex(d => d.key === 'rating') + 1,
       'my rating filter sits right after douban rating');
assert(myDef.opts.map(o => String(o.value)).join(',') === '5,4,3,2,1,0', 'my rating options cover 5..1 and none');
assert(optionMatch({my_rating:5}, 'my_rating', '5') && !optionMatch({my_rating:4}, 'my_rating', '5'), 'exact star matches');
assert(optionMatch({my_rating:null}, 'my_rating', '0') && !optionMatch({my_rating:1}, 'my_rating', '0'), 'no rating matches only null');
assert(!optionMatch({}, 'my_rating', '1'), 'missing my_rating treated as no rating');
assert(state.my_rating.length === 0, 'my rating defaults to empty (all)');
state.my_rating = ['5', '0']; render();
assert(__els['#resultInfo'].innerHTML.includes('1'), 'multi my rating OR filter');
state.my_rating = ['4']; render();
assert(__els['#resultInfo'].innerHTML.includes('1'), 'my rating 4 matches one');
state.my_rating = myDef.allValues.slice(); render();
assert(__els['#resultInfo'].innerHTML.includes('2'), 'selecting all my ratings equals unlimited');
state.my_rating = []; render();

// 「我的评价」排序：紧跟在评分之后，5 星优先、无评价置后，正倒序可切换
assert(__sortBtns.map(b => b.dataset.sort).join(',') === 'rating,mine,year,title,watched,wish,mtime',
       'my rating sort sits right after douban rating');
const mineSample = [
  {title:'A', my_rating:null, rating:9},
  {title:'B', my_rating:5, rating:7},
  {title:'C', my_rating:3, rating:8},
  {title:'D', my_rating:null, rating:6},
];
state.sort = 'mine'; state.sortDir = 'desc';
assert(sortList(mineSample.slice()).map(x => x.title).join(',') === 'B,C,A,D', 'mine desc sorts by my rating with unrated last');
state.sortDir = 'asc';
assert(sortList(mineSample.slice()).map(x => x.title).join(',') === 'D,A,C,B', 'mine asc reverses groups');
state.sort = 'rating'; state.sortDir = 'desc';

// 电影/剧集单选筛选与卡片剧集标识
const typeDef = fdefs.type;
assert(typeDef && !typeDef.multi, 'type filter is single-select');
assert(typeDef.opts.map(o => String(o.value)).join(',') === 'movie,tv', 'type filter offers movie and tv');
assert(optionMatch({media_type:'tv'}, 'type', 'tv') && !optionMatch({media_type:'movie'}, 'type', 'tv'), 'type tv only matches tv');
assert(optionMatch({media_type:'movie'}, 'type', 'movie') && !optionMatch({}, 'type', 'movie'), 'unknown type is not movie');
assert(state.type === '' && !filterActive(typeDef), 'type defaults to all');
const tvCard = cardHTML({subject_id:'81', title:'某剧', media_type:'tv', rating:8.8});
assert(tvCard.includes('剧集') && tvCard.includes('badge tv'), 'tv card shows series badge');
const movieCard = cardHTML({subject_id:'82', title:'某电影', media_type:'movie', rating:8.8});
assert(!movieCard.includes('badge tv'), 'movie card has no series badge');
state.type = 'tv'; render();
assert(__els['#resultInfo'].innerHTML.includes('0'), 'type filter applies against fixture list');
state.type = ''; render();

// 全字段模糊搜索：片名、导演、演员、题材、国家、语言、年份、简介、短评、想看备注、文件夹等
state.q = '主演甲'; assert(match(MOVIES[0]) && !match(MOVIES[1]), 'search hits actors');
state.q = '导演 剧情'; assert(match(MOVIES[0]) && !match(MOVIES[1]), 'multiple keywords must all match');
state.q = '主演乙 中文'; assert(match(MOVIES[0]), 'keywords may match different fields');
state.q = '日本'; assert(!match(MOVIES[0]) && match(MOVIES[1]), 'search hits country');
state.q = '2019'; assert(match(MOVIES[1]), 'search hits year');
state.q = '哈利波特'; assert(match({title:'哈利·波特与魔法石'}), 'search ignores common punctuation');
state.q = '诺兰 科幻';
assert(match({title:'星际穿越', directors:['克里斯托弗·诺兰'], genres:['科幻']}), 'director + genre cross-field search');
assert(!match({title:'星际穿越', directors:['克里斯托弗·诺兰'], genres:['剧情']}), 'all keywords are required');
const searchable = {title:'某片', summary:'记忆碎片', comment:'很喜欢', wish_comment:'想看备注', folders:['经典/收藏'],
  duration:'120分钟', release_date:'2020-02-01', year:2020, media_type:'tv', actors:['张三'], languages:['日语']};
for(const q of ['记忆碎片','很喜欢','想看备注','经典','120分钟','2020-02-01','剧集','张三','日语']){
  state.q = q;
  assert(match(searchable), 'search hits stored field: ' + q);
}
state.q = '查无此片'; assert(!match(searchable), 'unmatched query filters out');
state.q = '';

// 滚动收起工具栏：卡片流未越过视口上沿时不收起，越过上沿后恢复原有收起/展开
const scrollGrid = __els['#grid'];
const origScrollRect = scrollGrid.getBoundingClientRect;
__els['#toolbar'].classList.remove('toolbar-hidden');
scrollGrid.getBoundingClientRect = () => ({top: 300});
window.scrollY = 150;
window._emit('scroll');
assert(!__els['#toolbar'].classList.contains('toolbar-hidden'), 'toolbar stays open before grid crosses top');
scrollGrid.getBoundingClientRect = () => ({top: -5});
window.scrollY = 700;
window._emit('scroll');
assert(__els['#toolbar'].classList.contains('toolbar-hidden'), 'toolbar hides after grid crosses top');
window.scrollY = 680;
window._emit('scroll');
assert(!__els['#toolbar'].classList.contains('toolbar-hidden'), 'toolbar shows again on upward scroll');
// 移动端筛选面板打开后因工具栏增高触发滚动锚定，不应把面板/工具栏误收起
scrollGrid.getBoundingClientRect = () => ({top: -300});
window.scrollY = 700;
window._emit('scroll');
__els['#filterToggle']._emit('click');
assert(__els['#filterPanel'].classList.contains('open'), 'filter panel opens');
assert(!__els['#toolbar'].classList.contains('toolbar-hidden'), 'opening filter panel keeps toolbar visible');
window.scrollY = 922;
window._emit('scroll');
assert(__els['#filterPanel'].classList.contains('open'), 'open filter panel survives layout scroll');
assert(!__els['#toolbar'].classList.contains('toolbar-hidden'), 'toolbar stays visible while filter panel open');
__els['#filterToggle']._emit('click');
assert(!__els['#filterPanel'].classList.contains('open'), 'filter panel closes on toggle');
scrollGrid.getBoundingClientRect = origScrollRect;
window.scrollY = 0;
window._emit('scroll');

// 排序分组：最近看过已看优先、本地时间有本地文件优先，正倒序只影响组内
const sample = [
  {title:'A', watched:false, local:false, my_date:'', file_mtime:100, rating:8},
  {title:'B', watched:true, local:true, my_date:'2024-01-01', file_mtime:200, rating:7},
  {title:'C', watched:true, local:true, my_date:'2023-01-01', file_mtime:300, rating:6},
];
state.sort = 'watched'; state.sortDir = 'asc';
assert(sortList(sample.slice()).map(x=>x.title).join(',') === 'C,B,A', 'watched asc puts watched first');
state.sortDir = 'desc';
assert(sortList(sample.slice()).map(x=>x.title).join(',') === 'B,C,A', 'watched desc puts watched first');
state.sort = 'mtime'; state.sortDir = 'asc';
assert(sortList(sample.slice()).map(x=>x.title).join(',') === 'B,C,A', 'mtime asc puts local first');
state.sortDir = 'desc';
assert(sortList(sample.slice()).map(x=>x.title).join(',') === 'C,B,A', 'mtime desc puts local first');
state.sort = 'rating'; state.sortDir = 'desc';

// 点击遮罩空白处不关闭播放器
__byId('#playerBackdrop')._emit('click');
assert(__els['#playerModal'].classList.contains('open'), 'backdrop click does not close');

// 尺寸切换（占满 / 缩小）与拖拽调整、记忆
const panel = __els['#playerPanel'];
assert(panel.style.width === '', 'default fills screen');
__els['#playerFit']._emit('click');
assert(!!panel.style.width, 'fit toggles to smaller size');
__els['#playerFit']._emit('click');
assert(panel.style.width === '', 'fit restores full size');
__els['#playerResize']._emit('pointerdown', { clientX: 1000, clientY: 800, preventDefault(){} });
document._emit('pointermove', { clientX: 900, clientY: 700 });
document._emit('pointerup', {});
assert(panel.style.width === '1052px' && panel.style.height === '652px', 'resize updates size');
assert(Array.isArray(JSON.parse(__store['movievault_player_pref_v1']).size), 'size persisted');
closePlayer();
openPlayer('42');
assert(panel.style.width === '1052px', 'size restored on reopen');
closePlayer();

// 同步按钮：仅登录态显示，下拉支持分模式触发 /api/sync
assert(__els['#syncWrap'].hidden === false, 'sync button visible when auth enabled');
__els['#syncBtn']._emit('click');
assert(__els['#syncWrap'].classList.contains('open'), 'sync menu opens');
(async () => {
  __els['#syncMenu']._emit('click', { target: {
    closest: sel => (sel === 'button[data-mode]' ? { getAttribute: k => (k === 'data-mode' ? 'local' : null) } : null)
  }});
  await new Promise(r => setTimeout(r, 20));
  assert(__fetchCalls[0].url === '/api/sync', 'sync api called');
  assert(JSON.parse(__fetchCalls[0].opts.body).mode === 'local', 'sync mode sent');
  assert(__fetchCalls.some(c => c.url === '/api/data-version'), 'sync refreshes data in place');
  assert(__els['#pageToast'].textContent.includes('本地新增1'), 'sync summary toast');

  // 构建版本显示在退出登录下方（CI 注入）
  assert(__els['#appVersion'].textContent === 'v0.0.0+29-54f5eae', 'build version shown');
  assert(__els['#appVersion'].title.includes('v0.0.0+29-54f5eae'), 'build version tooltip');

  // 手动刷新：版本未变时只请求轻量摘要
  __fetchCalls.length = 0;
  __els['#refreshBtn']._emit('click');
  await new Promise(r => setTimeout(r, 10));
  assert(__fetchCalls.length === 1 && __fetchCalls[0].url === '/api/data-version', 'unchanged refresh only polls version');
  assert(__els['#pageToast'].textContent.includes('数据已是最新'), 'unchanged toast');

  // 后端数据变更：手动/自动刷新原地更新列表，保留筛选与状态，不重载页面
  const beforeReload = location.reload;
  let reloaded = false;
  location.reload = () => { reloaded = true; };
  const newMovies = MOVIES.concat([{
    subject_id: '99', title: '新增影片', original_title: '', year: 2025,
    rating: 9.2, genres: ['科幻'], countries: ['中国'], languages: ['中文'],
    directors: [], actors: [], duration: '', cover: '', query_cn: '', query_en: '',
    local: false, watched: false, folders: [], subtitles: [],
  }]);
  __versionState.etag = '"etag-v2"';
  __versionState.movies = newMovies;
  state.watch = 'yes'; render();
  __fetchCalls.length = 0;
  __els['#refreshBtn']._emit('click');
  await new Promise(r => setTimeout(r, 10));
  assert(MOVIES.length === 3 && dataVersion === '"etag-v2"', 'movies updated in place');
  assert(__fetchCalls.map(c => c.url).join(',') === '/api/data-version,/api/movies', 'full data fetched only on change');
  assert(!reloaded, 'no page reload');
  assert(state.watch === 'yes' && __els['#statTotal'].textContent === 3, 'filter state preserved and stats updated');
  assert(fdefs.rating.opts.some(o => o.value === '9'), 'filter options rebuilt');
  assert(__els['#pageToast'].textContent.includes('已更新数据'), 'update toast');
  state.watch = ''; render();

  // 移动端下拉刷新：整个内容层跟随下拉（整页位移），释放后平滑回弹并刷新
  __fetchCalls.length = 0;
  __versionState.etag = '"etag-v3"';
  __versionState.movies = newMovies;
  document._emit('touchstart', { touches: [{ clientY: 10 }], target: { closest: () => null } });
  document._emit('touchmove', { touches: [{ clientY: 100 }], cancelable: true, preventDefault(){} });
  assert(__els['#ptrText'].textContent === '释放刷新' && parseInt(__els['#ptr'].style.height) > 0, 'pull indicator shown');
  assert(document.body.classList.contains('ptr-pulling'), 'whole page follows finger down');
  assert(document.body.style['--ptr-y'] === __els['#ptr'].style.height, 'content offset matches pull height');
  document._emit('touchend', {});
  assert(document.body.classList.contains('ptr-settling') && !document.body.classList.contains('ptr-pulling'), 'release settles smoothly');
  assert(String(document.body.style['--ptr-y']).startsWith('calc('), 'hold offset respects safe area');
  await new Promise(r => setTimeout(r, 10));
  assert(__fetchCalls.some(c => c.url === '/api/data-version'), 'pull to refresh triggered');
  assert(dataVersion === '"etag-v3"', 'pull to refresh updated version');
  assert(document.body.style['--ptr-y'] === '0px', 'page returns to rest after refresh');
  location.reload = beforeReload;

  // 播放器内核可选：默认原生，不记住偏好，可切换内置解码器再切回
  assert(__els['#playerEngine'].textContent === '原生', 'default native engine');
  window.customElements = { get: tag => (tag === 'movi-player' ? function(){} : null) };
  closePlayer();
  openPlayer('42');
  __els['#playerEngine']._emit('click');
  assert(JSON.parse(__store['movievault_player_pref_v1']).engine === undefined, 'engine pref not persisted');
  assert(__els['#playerEngine'].textContent === '内置解码', 'engine button shows builtin');
  openPlayer('42');
  await new Promise(r => setTimeout(r, 10));
  assert(__els['#playerEngine'].textContent === '原生', 'reopen resets to native');
  __els['#playerEngine']._emit('click');
  await new Promise(r => setTimeout(r, 10));
  assert(__els['#playerBuiltin'].children.length === 1, 'builtin player mounted');
  const mv = __els['#playerBuiltin'].children[0];
  assert(mv.getAttribute('src') === '/media/42', 'builtin src set');
  assert(mv.getAttribute('wasmurl') === '/static/movi-player/0.4.1/movi.wasm', 'builtin wasm url set');
  assert(mv.getAttribute('buffersize') === '2', 'minimal buffer window');
  assert(mv.getAttribute('probesize') === '512kb', 'small probe window');
  assert(mv.getAttribute('filesize') === '2000', 'known file size avoids HEAD probe');
  assert(video.getAttribute('src') === null, 'native video connection released before builtin mount');
  assert(mv.getAttribute('startat') === '120', 'resume position passed via startat');
  const tracks = mv.children.filter(c => c.tagName === 'TRACK');
  assert(tracks.length === 2, 'external subtitles passed to builtin player');
  assert(tracks[0].getAttribute('srclang') === 'ext-0' && tracks[0].getAttribute('label').includes('外置'), 'external subtitle labelled');
  assert(tracks[0].getAttribute('src') === '/subtitles/42/0.vtt', 'external subtitle url');
  assert(__els['#playerVideo'].hidden === true && __els['#playerSub'].disabled === true, 'native hidden in builtin mode');

  // JASSUB 已移除：字幕全部交给播放器内置渲染，不加载外部 WASM 渲染器
  assert(typeof createAssRenderer === 'undefined' && typeof loadJassub === 'undefined', 'no JASSUB renderer');

  __els['#playerEngine']._emit('click');
  assert(__els['#playerBuiltin'].children.length === 0, 'builtin unmounted when switched back');
  assert(__els['#playerVideo'].hidden === false && __els['#playerVideo'].getAttribute('src') === '/media/42', 'native restored');
  closePlayer();
  console.log('FRONTEND_JS_OK');
  process.exit(0);
})();
"""


def test_frontend_player_flow():
    node = shutil.which("node")
    if not node:
        pytest.skip("未安装 node，跳过前端 JS 冒烟测试")
    tpl = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(MOVIES, ensure_ascii=False).replace("</", "<\\/")
    html = (tpl.replace("__MOVIES_JSON__", payload)
               .replace("__PAGE_TITLE__", "测试片库")
               .replace("__PAGE_SUBTITLE__", "副标题")
               .replace("__AUTH_ENABLED__", "1")
               .replace("__APP_VERSION__", '"v0.0.0+29-54f5eae"')
               .replace("__DATA_VERSION__", '"\\"etag-v1\\""'))
    js = html.split("<script>", 1)[1].split("</script>", 1)[0]
    script = PRELUDE + "\n" + js + "\n" + POSTLUDE
    fd, path = tempfile.mkstemp(suffix=".js")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(script)
        r = subprocess.run([node, path], capture_output=True, text=True, timeout=60)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    assert r.returncode == 0, (r.stdout[-800:] + "\n" + r.stderr[-2000:])
    assert "FRONTEND_JS_OK" in r.stdout


def test_frontend_auth_disabled_hides_logout():
    node = shutil.which("node")
    if not node:
        pytest.skip("未安装 node，跳过前端 JS 冒烟测试")
    tpl = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(MOVIES, ensure_ascii=False).replace("</", "<\\/")
    html = (tpl.replace("__MOVIES_JSON__", payload)
               .replace("__PAGE_TITLE__", "测试片库")
               .replace("__PAGE_SUBTITLE__", "副标题")
               .replace("__AUTH_ENABLED__", "0")
               .replace("__APP_VERSION__", '"unreleased"')
               .replace("__DATA_VERSION__", '"\\"etag-v1\\""'))
    js = html.split("<script>", 1)[1].split("</script>", 1)[0]
    tail = "function assert(c,m){ if(!c){ console.error('ASSERT FAILED:', m); process.exit(1); } }\n" \
           "assert(__els['#logoutBtn'].hidden === true, 'logout hidden when auth disabled');\n" \
           "assert(__els['#syncWrap'].hidden === true, 'sync hidden when auth disabled');\n" \
           "console.log('FRONTEND_JS_OK');\n" \
           "process.exit(0);\n"
    fd, path = tempfile.mkstemp(suffix=".js")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(PRELUDE + "\n" + js + "\n" + tail)
        r = subprocess.run([node, path], capture_output=True, text=True, timeout=60)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    assert r.returncode == 0, (r.stdout[-800:] + "\n" + r.stderr[-2000:])
    assert "FRONTEND_JS_OK" in r.stdout

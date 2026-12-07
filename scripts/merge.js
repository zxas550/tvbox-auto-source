'use strict';

/**
 * TVBox 源合并脚本（v3 · 合并版）
 *
 * 目标：一条订阅地址里同时包含「之前校验过的源」和「现有聚合的源」，一个都不丢。
 *
 * 合并优先级（高 → 低）：
 *   1. tvbox_full.json / tvbox_senior.json（Python 链产出，做过四级校验，最高优先，同 key 覆盖其它）
 *   2. source-list.json 里各上游（后拉取的覆盖前面的）
 *   3. 上一轮 merged.json（承接历史，换源清单也不会丢老站）
 *
 * 策略：不删除任何源、不做内容过滤、原始字段全部保留；
 *       拉取失败跳过不中断；合并后测速，写 _speedMs 并按耗时升序排列（只排顺序不剔除）。
 * 输出：merged.json（唯一产物）+ backup/merged_<时间戳>.json（保留 14 天）
 */

const fs = require('fs');
const path = require('path');
const https = require('https');
const http = require('http');

const ROOT = path.resolve(__dirname, '..');
const SOURCE_LISTS = [
  path.join(ROOT, 'source-list.json'),   // 公共上游
  path.join(ROOT, 'backup-sources.json'),// 从 App 备份里筛出来的自家可用源（可选）
];
const OUTPUT = path.join(ROOT, 'merged.json');
const BACKUP_DIR = path.join(ROOT, 'backup');

// 优先级顺序：先读低优先，后读高优先（后读覆盖先读）
const BASE_FILES = [
  OUTPUT,                                        // 上一轮合并结果（承接）
  path.join(ROOT, 'tvbox_full.json'),            // Python 链：四级校验产物
  path.join(ROOT, 'tvbox_senior.json'),          // Python 链：同上（同内容别名）
];

const KEEP_DAYS = Number(process.env.BACKUP_KEEP_DAYS || 14);
const FETCH_TIMEOUT = Number(process.env.FETCH_TIMEOUT_MS || 15000);
const SPEED_TIMEOUT = Number(process.env.SPEED_TIMEOUT_MS || 4000);
const CONCURRENCY = Number(process.env.SPEED_CONCURRENCY || 16);
const MAX_REDIRECT = 5;
const USE_BASE = String(process.env.USE_BASE || '1') !== '0';
// 手动开关：1 = 只保留 api 是 http(s) 直连接口的站点（体积小、点开能用）；0 = 全保留（默认）
const ONLY_HTTP = String(process.env.ONLY_HTTP || '0') === '1';

if (!fs.existsSync(BACKUP_DIR)) fs.mkdirSync(BACKUP_DIR, { recursive: true });

/* ------------------------------- 工具 ------------------------------- */

function buildMirrors(url) {
  const list = [url];
  const m = /^https:\/\/raw\.githubusercontent\.com\/([^/]+)\/([^/]+)\/([^/]+)\/(.+)$/.exec(url);
  if (m) {
    const [, user, repo, branch, file] = m;
    list.push(`https://ghproxy.net/${url}`);
    list.push(`https://cdn.jsdelivr.net/gh/${user}/${repo}@${branch}/${file}`);
    list.push(`https://gh-proxy.com/${url}`);
  }
  return list;
}

function getOnce(url, timeout, redirectLeft) {
  return new Promise((resolve, reject) => {
    const mod = url.startsWith('https:') ? https : http;
    const req = mod.get(url, { timeout, headers: { 'User-Agent': 'tvbox-merge/3.0' } }, (res) => {
      const code = res.statusCode || 0;
      if (code >= 300 && code < 400 && res.headers.location && redirectLeft > 0) {
        res.resume();
        const next = new URL(res.headers.location, url).toString();
        return getOnce(next, timeout, redirectLeft - 1).then(resolve, reject);
      }
      if (code !== 200) { res.resume(); return reject(new Error(`HTTP ${code}`)); }
      let buf = '';
      res.setEncoding('utf8');
      res.on('data', (c) => { buf += c; });
      res.on('end', () => resolve(buf));
    });
    req.on('timeout', () => { req.destroy(); reject(new Error('timeout')); });
    req.on('error', reject);
  });
}

/* 宽容解析：不少 TVBox 配置带 BOM、// 注释、尾逗号、非法转义，App 能读，JSON.parse 会报错 */
function stripComments(t) {
  let out = '';
  let i = 0;
  let instr = false;
  let esc = false;
  while (i < t.length) {
    const c = t[i];
    if (instr) {
      out += c;
      if (esc) esc = false;
      else if (c === '\\') esc = true;
      else if (c === '"') instr = false;
      i++;
      continue;
    }
    if (c === '"') { instr = true; out += c; i++; continue; }
    if (c === '/' && t[i + 1] === '/') { while (i < t.length && t[i] !== '\n' && t[i] !== '\r') i++; continue; }
    if (c === '/' && t[i + 1] === '*') { const j = t.indexOf('*/', i + 2); i = j === -1 ? t.length : j + 2; continue; }
    out += c; i++;
  }
  return out;
}

function parseConfig(text) {
  const clean = text.replace(/^\uFEFF/, '').trim();
  const candidates = [
    clean,
    stripComments(clean).replace(/,\s*([}\]])/g, '$1'),
    stripComments(clean).replace(/(?<!\\)\\(?!["\\/bfnrtu])/g, '\\\\').replace(/,\s*([}\]])/g, '$1'),
  ];
  for (const c of candidates) {
    try { const d = JSON.parse(c); if (d && typeof d === 'object') return d; } catch (e) { /* 下一个 */ }
  }
  return null;
}

async function fetchJson(url) {
  for (const target of buildMirrors(url)) {
    try {
      const text = await getOnce(target, FETCH_TIMEOUT, MAX_REDIRECT);
      const data = parseConfig(text);
      if (!data) {
        console.warn(`    [跳过] 无法解析（可能是加密配置）：${target}`);
        return null;
      }
      if (target !== url) console.log(`    [镜像] ${target}`);
      return data;
    } catch (e) {
      console.warn(`    [失败] ${target} -> ${e.message}`);
    }
  }
  return null;
}

function testUrlSpeed(url) {
  if (!url || typeof url !== 'string' || !/^http(s)?:\/\//i.test(url)) return Promise.resolve(9999);
  return new Promise((resolve) => {
    const start = Date.now();
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    try {
      const mod = url.startsWith('https:') ? https : http;
      const req = mod.get(url, { timeout: SPEED_TIMEOUT, headers: { 'User-Agent': 'tvbox-merge/3.0' } }, (res) => {
        const code = res.statusCode || 0;
        res.destroy();
        done(code > 0 && code < 500 ? Date.now() - start : 9999);
      });
      req.on('timeout', () => { req.destroy(); done(9999); });
      req.on('error', () => done(9999));
    } catch (e) { done(9999); }
  });
}

async function pool(items, worker, size) {
  const out = new Array(items.length);
  let cursor = 0;
  await Promise.all(new Array(Math.min(size, items.length || 1)).fill(0).map(async () => {
    while (cursor < items.length) { const i = cursor++; out[i] = await worker(items[i]); }
  }));
  return out;
}

/* ------------------------------- 合并 ------------------------------- */

const RESERVED = new Set(['sites', 'parses', 'lives', 'update_time']);
const maps = { sites: new Map(), parses: new Map(), lives: new Map() };

function ingest(cfg, tag) {
  if (!cfg || typeof cfg !== 'object') return 0;
  let n = 0;
  ['sites', 'parses', 'lives'].forEach((kind) => {
    const list = cfg[kind];
    if (!Array.isArray(list)) return;
    list.forEach((item, idx) => {
      if (!item || typeof item !== 'object') return;
      const key = item.key || item.name || `${kind}__${tag}_${idx}`;
      maps[kind].set(key, item); // 后写入的覆盖同 key
      n++;
    });
  });
  return n;
}

function sortBySpeed(list) {
  const timed = list.filter((x) => x._speedMs !== 9999).sort((a, b) => a._speedMs - b._speedMs);
  const unknown = list.filter((x) => x._speedMs === 9999);
  return timed.concat(unknown); // 慢源、测不到的源全部保留，只是排后面
}

async function main() {
  const result = { sites: [], parses: [], lives: [] };
  const log = [];

  /* 1) 先吃本地已有成品（低优先） */
  if (USE_BASE) {
    for (const file of BASE_FILES) {
      if (!fs.existsSync(file)) continue;
      try {
        const prev = JSON.parse(fs.readFileSync(file, 'utf8'));
        const n = ingest(prev, 'base');
        Object.keys(prev).forEach((k) => {
          if (RESERVED.has(k)) return;
          if (prev[k] === undefined || prev[k] === null || prev[k] === '') return;
          if (result[k] === undefined) result[k] = prev[k];
        });
        log.push({ name: path.basename(file), status: 'OK', n });
        console.log(`[合并] 本地 ${path.basename(file)}：sites ${(prev.sites || []).length}, parses ${(prev.parses || []).length}, lives ${(prev.lives || []).length}`);
      } catch (e) {
        console.warn(`[合并] ${file} 读取失败：${e.message}`);
      }
    }
  }

  /* 2) 再拉上游（高优先，覆盖同 key） */
  const sources = [];
  for (const file of SOURCE_LISTS) {
    if (!fs.existsSync(file)) continue;
    try {
      JSON.parse(fs.readFileSync(file, 'utf8'))
        .map((x) => (typeof x === 'string' ? x : x && x.url)).filter(Boolean)
        .forEach((u) => { if (!sources.includes(u)) sources.push(u); });
      console.log(`[清单] ${path.basename(file)}：${sources.length} 条累计`);
    } catch (e) {
      console.warn(`[清单] ${file} 读取失败：${e.message}`);
    }
  }

  for (let i = 0; i < sources.length; i++) {
    const url = sources[i];
    console.log(`[${i + 1}/${sources.length}] ${url}`);
    const cfg = await fetchJson(url);
    if (!cfg) {
      log.push({ name: url, status: 'FAILED', n: 0 });
      console.warn('    [跳过] 本条失败，不影响其它源');
      continue;
    }
    const n = ingest(cfg, `s${i}`);
    Object.keys(cfg).forEach((k) => {
      if (RESERVED.has(k)) return;
      const v = cfg[k];
      const empty = v === undefined || v === null || v === '' || (Array.isArray(v) && v.length === 0);
      if (!empty || result[k] === undefined) result[k] = v;
    });
    log.push({ name: url, status: 'OK', n });
    console.log(`    [OK] sites ${(cfg.sites || []).length}, parses ${(cfg.parses || []).length}, lives ${(cfg.lives || []).length}`);
  }

  console.log(`\n合并后去重：sites ${maps.sites.size}, parses ${maps.parses.size}, lives ${maps.lives.size}`);

  /* 3) Python 链产物最后覆盖（最高优先：这批是四级校验过的） */
  if (USE_BASE) {
    for (const name of ['tvbox_full.json', 'tvbox_senior.json']) {
      const file = path.join(ROOT, name);
      if (!fs.existsSync(file)) continue;
      try {
        const prev = JSON.parse(fs.readFileSync(file, 'utf8'));
        ingest(prev, 'verified');
        console.log(`[校验优先] ${name} 的条目已置顶覆盖同 key`);
      } catch (e) { /* 忽略 */ }
    }
  }

  /* 4) 测速 + 排序 */
  console.log(`开始测速（并发 ${CONCURRENCY}，单条 ${SPEED_TIMEOUT}ms 超时）...`);
  const score = (item) => testUrlSpeed(item.api || item.url || '').then((ms) => Object.assign({}, item, { _speedMs: ms }));

  let siteValues = Array.from(maps.sites.values());
  if (ONLY_HTTP) {
    const before = siteValues.length;
    siteValues = siteValues.filter((s) => /^https?:\/\//i.test(String(s.api || s.url || '')));
    console.log(`[开关] ONLY_HTTP=1：站点 ${before} → ${siteValues.length}（只留直连接口）`);
  }
  result.sites = sortBySpeed(await pool(siteValues, score, CONCURRENCY));
  result.parses = sortBySpeed(await pool(Array.from(maps.parses.values()), score, CONCURRENCY));
  result.lives = sortBySpeed(await pool(Array.from(maps.lives.values()), score, CONCURRENCY));
  result.update_time = new Date().toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' });

  /* 5) 写出 + 备份 */
  fs.writeFileSync(OUTPUT, JSON.stringify(result, null, 2), 'utf8');

  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const backupName = path.join(BACKUP_DIR, `merged_${stamp}.json`);
  fs.copyFileSync(OUTPUT, backupName);

  const cutoff = Date.now() - KEEP_DAYS * 24 * 60 * 60 * 1000;
  fs.readdirSync(BACKUP_DIR).filter((f) => f.endsWith('.json')).forEach((f) => {
    const p = path.join(BACKUP_DIR, f);
    if (fs.statSync(p).mtimeMs < cutoff) { fs.unlinkSync(p); console.log(`[清理] 过期备份 ${f}`); }
  });

  const ok = result.sites.filter((s) => s._speedMs !== 9999).length;
  console.log(`\n✅ 完成：sites ${result.sites.length}（测速连通 ${ok}）, parses ${result.parses.length}, lives ${result.lives.length}`);
  console.log(`📄 输出：merged.json`);
  console.log(`🗂  备份：${path.relative(ROOT, backupName)}`);
  const failed = log.filter((x) => x.status !== 'OK');
  if (failed.length) console.log(`⚠️ ${failed.length} 条源拉取失败（已跳过）`);
}

main().catch((e) => { console.error('[FATAL]', e); process.exit(1); });

'use strict';

/**
 * 多仓索引生成器（sources-index.json）
 *
 * 为什么需要它：
 *   每个上游配置都自带自己的 spider（比如雷蒙认 ./N3RD/J/xbpg.jar、宝盒认另一个 jar）。
 *   把几十份配置压成一个单仓文件时，spider 只能留一个，其余 csp 站点全部点不开。
 *   多仓（App 里的 type=1）不解压这些配置，只在索引里列地址，App 打开某个仓时按该仓
 *   自己的 spider 去加载 —— 所以每个仓都能正常播。
 *
 * 本脚本做的事：
 *   1. 读 source-list.json + backup-sources.json
 *   2. 逐个实测：HTTP 200 且能解析（自动处理 BOM / 注释 / 尾逗号 / 非法转义）
 *   3. 只把「确实有内容」的写进索引，失败的剔除并在日志里报出来
 *   4. 输出 sources-index.json：{ "urls": [ { "name", "url" }, ... ] }
 *
 * 可选环境变量：
 *   INDEX_MIRROR=1   同时把每个仓的配置镜像到本地 packs/ 目录，并把索引指向镜像
 *                    （镜像时会把相对 spider 改成绝对地址，否则 App 会去我们仓库找 jar，必然 404）
 */

const fs = require('fs');
const path = require('path');
const https = require('https');
const http = require('http');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const LISTS = [path.join(ROOT, 'source-list.json'), path.join(ROOT, 'backup-sources.json')];
const OUTPUT = path.join(ROOT, 'sources-index.json');
const PACK_DIR = path.join(ROOT, 'packs');
const MIRROR = String(process.env.INDEX_MIRROR || '0') === '1';
const TIMEOUT = Number(process.env.FETCH_TIMEOUT_MS || 20000);
// 镜像后指向的公开前缀（Pages 优先，raw 兜底）
const PAGES_BASE = process.env.PAGES_BASE || 'https://zxas550.github.io/tvbox-auto-source';

if (MIRROR && !fs.existsSync(PACK_DIR)) fs.mkdirSync(PACK_DIR, { recursive: true });

/* --------------------------- 抓取与宽容解析 --------------------------- */

function get(url, redirectLeft = 5) {
  return new Promise((resolve, reject) => {
    const mod = url.startsWith('https:') ? https : http;
    const req = mod.get(url, { timeout: TIMEOUT, headers: { 'User-Agent': 'okhttp/3.15' } }, (res) => {
      const code = res.statusCode || 0;
      if (code >= 300 && code < 400 && res.headers.location && redirectLeft > 0) {
        res.resume();
        const next = new URL(res.headers.location, url).toString();
        return get(next, redirectLeft - 1).then(resolve, reject);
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

function stripComments(t) {
  let out = ''; let i = 0; let instr = false; let esc = false;
  while (i < t.length) {
    const c = t[i];
    if (instr) {
      out += c;
      if (esc) esc = false;
      else if (c === '\\') esc = true;
      else if (c === '"') instr = false;
      i++; continue;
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
  const cands = [
    clean,
    stripComments(clean).replace(/,\s*[}\]]/g, (m) => m.replace(',', '')),
    stripComments(clean).replace(/(?<!\\)\\(?!["\\/bfnrtu])/g, '\\\\').replace(/,\s*[}\]]/g, (m) => m.replace(',', '')),
  ];
  for (const c of cands) {
    try { const d = JSON.parse(c); if (d && typeof d === 'object') return d; } catch (e) { /* next */ }
  }
  return null;
}

/* ------------------------------ 镜像 ------------------------------ */

function absolutize(v, originUrl) {
  if (typeof v !== 'string' || !v) return v;
  if (/^https?:\/\//i.test(v)) return v;                    // 已是绝对地址
  // 相对路径（./x.jar、../jar/x.jar、/x.jar）或明显是文件后缀的，按原配置地址解析成绝对地址
  const looksLikePath = /^\.{1,2}\//.test(v) || /^\//.test(v) ||
    /\.(jar|js|py|png|jpe?g|gif|m3u8|txt|json)(\?|$)/i.test(v);
  if (!looksLikePath) return v;                              // 像 csp_ 类名的原样保留
  try { return new URL(v, originUrl).toString(); } catch (e) { return v; }
}

function fixRelativePaths(cfg, originUrl) {
  const clone = JSON.parse(JSON.stringify(cfg));
  if (typeof clone.spider === 'string') {
    const parts = clone.spider.split(';');
    parts[0] = absolutize(parts[0], originUrl);
    clone.spider = parts.join(';');
  }
  ['wallpaper', 'logo'].forEach((k) => {
    if (typeof clone[k] === 'string') clone[k] = absolutize(clone[k], originUrl);
  });
  (clone.lives || []).forEach((l) => {
    if (l && typeof l.url === 'string') l.url = absolutize(l.url, originUrl);
    if (l && typeof l.api === 'string') l.api = absolutize(l.api, originUrl);
  });
  (clone.sites || []).forEach((s) => {
    if (s && typeof s.ext === 'string') s.ext = absolutize(s.ext, originUrl);
    if (s && typeof s.jar === 'string') s.jar = absolutize(s.jar, originUrl);
  });
  return clone;
}

function slug(name, url) {
  const base = (name || new URL(url).hostname).replace(/[^\w\u4e00-\u9fa5-]+/g, '_').slice(0, 24);
  const h = crypto.createHash('md5').update(url).digest('hex').slice(0, 6);
  return `${base}_${h}`;
}

/* ------------------------------ 主流程 ------------------------------ */

async function main() {
  const entries = [];
  for (const file of LISTS) {
    if (!fs.existsSync(file)) continue;
    const arr = JSON.parse(fs.readFileSync(file, 'utf8'));
    arr.forEach((x) => {
      const o = typeof x === 'string' ? { name: '', url: x } : x;
      if (o && o.url && !entries.find((e) => e.url === o.url)) {
        entries.push({ name: o.name || '', url: o.url, source: o.source || path.basename(file) });
      }
    });
  }

  const good = [];
  for (let i = 0; i < entries.length; i++) {
    const e = entries[i];
    const label = `${i + 1}/${entries.length} ${e.name || e.url}`;
    let text;
    try {
      text = await get(e.url);
    } catch (err) {
      console.warn(`❌ ${label} — ${err.message}`);
      continue;
    }
    const cfg = parseConfig(text);
    if (!cfg) { console.warn(`❌ ${label} — 无法解析（可能加密或非配置）`); continue; }

    const sites = Array.isArray(cfg.sites) ? cfg.sites.length : 0;
    const urls = Array.isArray(cfg.urls) ? cfg.urls.length : 0;
    const lives = Array.isArray(cfg.lives) ? cfg.lives.length : 0;
    if (sites === 0 && urls === 0) { console.warn(`❌ ${label} — 无站点无子仓，跳过`); continue; }

    let target = e.url;
    if (MIRROR) {
      const fixed = fixRelativePaths(cfg, e.url);
      const file = path.join(PACK_DIR, `${slug(e.name, e.url)}.json`);
      fs.writeFileSync(file, JSON.stringify(fixed, null, 1), 'utf8');
      target = `${PAGES_BASE}/packs/${path.basename(file)}`;
    }

    good.push({
      name: e.name || new URL(e.url).hostname,
      url: target,
      type: urls > 0 ? '多仓' : '单仓',
      sites,
      urls,
      lives,
      source: e.source,
      origin: e.url,
    });
    console.log(`✅ ${label} — ${urls > 0 ? `多仓 ${urls} 个子仓` : `单仓 ${sites} 站 / ${lives} 直播`}`);
  }

  const index = { urls: good.map((g) => ({ name: g.name, url: g.url })) };
  fs.writeFileSync(OUTPUT, JSON.stringify(index, null, 1), 'utf8');
  fs.writeFileSync(path.join(ROOT, 'sources-index-report.json'), JSON.stringify({
    更新时间: new Date().toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' }),
    镜像: MIRROR,
    可用仓: good.length,
    剔除: entries.length - good.length,
    明细: good,
  }, null, 1), 'utf8');

  console.log(`\n✅ 多仓索引已写出：${good.length} 个仓（共 ${entries.length} 条候选，剔除 ${entries.length - good.length} 条）`);
  good.forEach((g, i) => console.log(`  ${String(i + 1).padStart(2)}. ${g.name} — ${g.type}（${g.sites} 站 / ${g.lives} 直播）`));
}

main().catch((e) => { console.error('[FATAL]', e); process.exit(1); });

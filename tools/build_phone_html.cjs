const fs = require('fs');
const path = require('path');
const MarkdownIt = require('D:/interview-loop/frontend/node_modules/markdown-it/dist/markdown-it.cjs.js');

const SRC = 'C:/Users/wjb/Desktop/InterviewLoop-代码导读-分层版';
const OUT = 'C:/Users/wjb/Desktop/InterviewLoop-代码导读-手机版.html';
const TPL = 'D:/interview-loop/tools/phone-template.html';

const md = new MarkdownIt({ html: true, linkify: true });
const strip = function (s) { return s.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim(); };

const groups = fs.readdirSync(SRC).filter(function (d) {
  return fs.statSync(path.join(SRC, d)).isDirectory();
}).sort();

const data = groups.map(function (g) {
  const files = fs.readdirSync(path.join(SRC, g)).filter(function (f) { return f.endsWith('.md'); })
    .sort(function (a, b) { return parseInt(a, 10) - parseInt(b, 10); });
  const notes = files.map(function (f) {
    const raw = fs.readFileSync(path.join(SRC, g, f), 'utf8');
    const html = md.render(raw);
    const m = raw.match(/^#\s+(.+)$/m);
    const title = m ? m[1].trim() : f.replace(/\.md$/, '');
    const body = strip(html);
    return { t: title, f: f.replace(/\.md$/, ''), h: html, x: body.length > 120 ? body : '' };
  });
  return { g: g, notes: notes };
});

const total = data.reduce(function (n, d) { return n + d.notes.length; }, 0);
const safe = JSON.stringify(data).replace(/</g, '\\u003c')
  .replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');

const tpl = fs.readFileSync(TPL, 'utf8');
const out = tpl.replace('__DATA__', safe).replace('__TOTAL__', String(total)).replace('__GROUPS__', String(data.length));
fs.writeFileSync(OUT, out, 'utf8');
console.log('groups', data.length, 'notes', total, 'kb', Math.round(Buffer.byteLength(out) / 1024));

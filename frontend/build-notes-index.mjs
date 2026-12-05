import { readFileSync, writeFileSync, readdirSync } from 'node:fs'
import MarkdownIt from 'markdown-it'

const dir = 'C:/Users/wjb/Desktop/InterviewLoop-代码导读'
const md = new MarkdownIt({ html: false, linkify: true, breaks: false })
const files = readdirSync(dir).filter((f) => f.endsWith('.md') && !f.includes('合集')).sort()

const sections = files.map((f) => {
  const raw = readFileSync(`${dir}/${f}`, 'utf8')
  const title = f.replace(/^\d+-/, '').replace(/\.md$/, '')
  return { f, title, html: md.render(raw), raw }
})

const nav = sections.map((s, i) => `<a href="#s${i}">${s.f.slice(0, 2)} · ${s.title}</a>`).join('')
const body = sections.map((s, i) => `<section id="s${i}"><h2>${s.f}</h2>${s.html}</section>`).join('<hr>')

const html = `<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>InterviewLoop 代码导读</title>
<style>
:root{--bg:#fff;--fg:#1f2328;--mut:#656d76;--line:#d8dee4;--code:#f6f8fa;--accent:#0969da}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--mut:#8b949e;--line:#30363d;--code:#161b22;--accent:#58a6ff}}
*{box-sizing:border-box}
body{margin:0;padding:16px 14px 80px;background:var(--bg);color:var(--fg);
 font:16px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
 -webkit-text-size-adjust:100%}
h1{font-size:22px;margin:8px 0 12px}
h2{font-size:18px;margin:28px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
h3{font-size:16px;margin:20px 0 8px}
p,li{overflow-wrap:break-word}
code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:13px;
 font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
pre{background:var(--code);padding:12px;border-radius:8px;overflow-x:auto;border:1px solid var(--line)}
pre code{background:none;padding:0;font-size:12.5px;line-height:1.6;white-space:pre}
blockquote{margin:10px 0;padding:6px 12px;border-left:3px solid var(--accent);color:var(--mut)}
ul,ol{padding-left:22px}
hr{border:0;border-top:1px solid var(--line);margin:28px 0}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 4px}
nav a{font-size:13px;padding:6px 10px;border:1px solid var(--line);border-radius:999px;
 color:var(--accent);text-decoration:none}
.copy{position:fixed;right:14px;bottom:14px;padding:10px 14px;border-radius:999px;border:0;
 background:var(--accent);color:#fff;font-size:13px}
</style></head><body>
<h1>InterviewLoop（言阶）· 代码导读</h1>
<p style="color:#8b949e;font-size:13px">共 ${sections.length} 个模块 · 手机上可直接阅读；点右下角「复制本页」可粘贴到任意便签</p>
<nav>${nav}</nav>
${body}
<button class="copy" onclick="navigator.clipboard.writeText(document.getElementById('all').innerText).then(()=>this.textContent='已复制').catch(()=>this.textContent='复制失败')">复制本页</button>
<div id="all" hidden>${sections.map((s) => s.raw).join('\n\n')}</div>
</body></html>`

writeFileSync(`${dir}/index.html`, html, 'utf8')
console.log('index.html', html.length, 'bytes,', sections.length, 'sections')

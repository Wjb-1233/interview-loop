import { mkdirSync, readFileSync, readdirSync, writeFileSync, rmSync, existsSync } from 'node:fs'

const src = 'C:/Users/wjb/Desktop/InterviewLoop-代码导读'
const out = 'C:/Users/wjb/Desktop/InterviewLoop-代码导读-分层版'
if (existsSync(out)) rmSync(out, { recursive: true, force: true })
mkdirSync(out, { recursive: true })

const files = readdirSync(src).filter((f) => f.endsWith('.md') && !f.includes('合集')).sort()
let total = 0
for (const f of files) {
  const raw = readFileSync(`${src}/${f}`, 'utf8')
  const folderName = f.replace(/\.md$/, '')
  mkdirSync(`${out}/${folderName}`, { recursive: true })

  // 按 "## " 二级标题切成独立笔记；首个二级标题之前的内容（标题+摘要）作为 0 号笔记
  const parts = raw.split(/\n(?=## )/)
  const head = parts.shift() ?? ''
  const headLines = head.trim().split('\n')
  const noteTitle = (headLines[0] || folderName).replace(/^#\s*/, '').replace(/·/g, '·')
  const intro = headLines.slice(1).join('\n').trim()

  writeFileSync(`${out}/${folderName}/0 · 概览.md`, `# ${noteTitle}\n\n${intro || '_模块概览_'}\n`, 'utf8')
  total++
  parts.forEach((part, i) => {
    const title = (part.split('\n')[0] || '').replace(/^##\s*/, '').trim()
    const safe = title.replace(/[\\/:*?"<>|]/g, '·').slice(0, 40)
    writeFileSync(`${out}/${folderName}/${i + 1} · ${safe}.md`, `# ${noteTitle} · ${title}\n\n${part.split('\n').slice(1).join('\n').trim()}\n`, 'utf8')
    total++
  })
}
console.log('folders', files.length, 'notes', total)

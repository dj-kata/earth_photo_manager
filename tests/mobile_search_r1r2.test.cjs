// Actual served mobile.html with HTTPServer/SQLite and controlled network delays.
const {test:run}=require('node:test')
const test=(name,fn)=>run(name,{timeout:30000},fn)
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const readline=require('node:readline')
const path=require('node:path')
const fixture=String.raw`
import sys
from ipaddress import IPv4Interface
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtGui import QImage
from src.mobile_server import Gallery, MobileServer
from src.tag_store import TagStore
with TemporaryDirectory() as tmp:
    base=Path(tmp).resolve()
    root=base/"写真置き場"; b=root/"A"/"B"; b.mkdir(parents=True)
    other=base/"別の写真置き場"; other.mkdir()
    store=TagStore(base/"tags.db")
    category1=store.create_category("分類甲")
    category2=store.create_category("分類乙")
    tag1=store.create_tag("同名","#196b9f",category1.id,{})
    tag2=store.create_tag("同名","#c23c5b",category2.id,{})
    travel=store.create_tag("旅行","#196b9f",None,{})
    img=QImage(180,120,QImage.Format.Format_RGB32); img.fill(0xff334455)
    for name,tags in [("photo1.jpg",[tag1.id,travel.id]),("photo2.jpg",[tag2.id]),("photo3.jpg",[travel.id])]:
        f=b/name; img.save(str(f)); store.set_image_tag_ids(f,tags); store.set_image_favorite(f,True)
    img.save(str(other/"other.jpg"))
    enabled=sys.argv[1]=="on"
    gallery=Gallery([root,other],base/"cache",1280,tag_database=store.database_path if enabled else None,status_database=store.database_path if enabled else None)
    server=MobileServer(IPv4Interface("127.0.0.1/8"),0,gallery)
    try:
        print(server.url,flush=True); sys.stdin.readline()
    finally:
        for work in server.stop():
            try: work.result(timeout=5)
            except Exception: pass
        store.close()
`
async function setup(t,enabled=true) {
  const child=spawn(process.env.PYTHON||'python',['-c',fixture,enabled?'on':'off'],{
    cwd:path.join(__dirname,'..'),env:{...process.env,QT_QPA_PLATFORM:'offscreen',PYTHONPATH:path.join(__dirname,'..')},stdio:['pipe','pipe','inherit']
  })
  t.after(async()=>{child.stdin.end();await new Promise(resolve=>{if(child.exitCode!==null)return resolve();child.once('exit',resolve)})})
  const lines=readline.createInterface({input:child.stdout})
  const url=await new Promise((resolve,reject)=>{lines.once('line',resolve);child.once('exit',code=>reject(Error('fixture '+code)))})
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM})
  t.after(()=>browser.close())
  const page=await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:390,height:844}})
  page.setDefaultTimeout(5000)
  await page.goto(url)
  await page.tap('#folders button:text("写真置き場")')
  await page.tap('#folders button:text("A")')
  await page.waitForSelector('#folders button:text("B")')
  return page
}
function deferred(){let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve}}
async function holdNext(page,pattern) {
  const held=deferred()
  await page.route(pattern,async route=>{
    const response=await route.fetch()
    const json=await response.json()
    held.resolve({route,response,json})
  },{times:1})
  return held
}
async function openPanel(page){await page.tap('#filter');await page.waitForSelector('#filter-apply:enabled')}
async function fetchCatalog(page){await page.tap('#filter-catalog');await page.waitForFunction(()=>document.querySelector('#filter-progress').textContent.includes('候補取得完了'))}
const rows=page=>page.locator('#filter-tags article div')
function tagRow(page,category,name){return page.locator('#filter-tags article').filter({has:page.locator('strong',{hasText:category})}).locator('div').filter({hasText:name})}
async function applyCount(page,count) {
  await page.tap('#filter-apply')
  await page.waitForFunction(count=>document.querySelector('#search-summary').textContent.includes(count+'件'),count)
}

// R1: capability response must not be invalidated by several catalog scope changes.
test('R1 delayed sharing settings survive multiple scope changes and preserve input',async t=>{
  const page=await setup(t)
  const held=await holdNext(page,'**/search/capabilities')
  await page.tap('#filter')
  const {route,response}=await held.promise
  await page.selectOption('#filter-scope','all')
  await page.fill('#filter-name','photo')
  await page.selectOption('#filter-scope','descendants')
  await page.selectOption('#filter-scope','all')
  await route.fulfill({response})
  await page.waitForSelector('#filter-apply:enabled',{timeout:2000})
  assert.equal(await page.inputValue('#filter-name'),'photo')
  assert.equal(await page.inputValue('#filter-scope'),'all')
  await page.selectOption('#filter-favorite','yes')
  await applyCount(page,3)
})

// R1: even opening a new panel cannot let a closed panel's older permission response apply.
test('R1 closing and reopening ignores old permission response',async t=>{
  const page=await setup(t,false)
  const held=await holdNext(page,'**/search/capabilities')
  await page.tap('#filter')
  const {route,response}=await held.promise
  await page.tap('#filter-close')
  await page.waitForSelector('#filter-panel',{state:'hidden'})
  await openPanel(page)
  assert.equal(await page.isVisible('#filter-tag-options'),false)
  assert.equal(await page.isVisible('#filter-statuses'),false)
  // Simulate a late stale positive permission response; the actual current session is off.
  const late=page.waitForResponse(r=>r.url().endsWith('/search/capabilities'))
  await route.fulfill({response,json:{tags:true,statuses:true}});await late
  await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))
  assert.equal(await page.isVisible('#filter-tag-options'),false)
  assert.equal(await page.isVisible('#filter-statuses'),false)
  assert.equal(await page.isEnabled('#filter-apply'),true)
})

// R1: do not guess permission on error; retry preserves draft data.
test('R1 permission failure can be retried in the same panel',async t=>{
  const page=await setup(t)
  await page.route('**/search/capabilities',route=>route.abort(),{times:1})
  await page.tap('#filter')
  await page.waitForFunction(()=>document.querySelector('#filter-progress').textContent.includes('共有設定を取得できません'))
  await page.selectOption('#filter-scope','descendants')
  await page.fill('#filter-name','photo1')
  assert.equal(await page.isEnabled('#filter-apply'),false)
  assert.equal(await page.isVisible('#filter-tag-options'),false)
  assert.equal(await page.isVisible('#filter-statuses'),false)
  await page.tap('#filter-capabilities-retry',{timeout:2000})
  await page.waitForSelector('#filter-apply:enabled')
  assert.equal(await page.inputValue('#filter-name'),'photo1')
  assert.equal(await page.inputValue('#filter-scope'),'descendants')
  await applyCount(page,1)
})
test('R1 real tag/status sharing off still allows filename-only search',async t=>{
  const page=await setup(t,false)
  await openPanel(page)
  assert.equal(await page.isVisible('#filter-tag-options'),false)
  assert.equal(await page.isVisible('#filter-statuses'),false)
  await page.selectOption('#filter-scope','descendants')
  await page.fill('#filter-name','photo2')
  await applyCount(page,1)
})

test('R2 changing scope removes all unselected candidates immediately and does not scan',async t=>{
  const page=await setup(t)
  let starts=0
  page.on('request',r=>{if(r.url().endsWith('/search/start')) starts++})
  await openPanel(page);await page.selectOption('#filter-scope','all');await fetchCatalog(page)
  assert.equal(await rows(page).count(),3)
  await page.selectOption('#filter-scope','current')
  assert.equal(await rows(page).count(),0)
  assert.equal(starts,1)
  await fetchCatalog(page)
  assert.equal(await rows(page).count(),0)
  assert.equal(starts,2)
})
test('R2 selected same-name tags in separate categories survive scope changes only as removable conditions',async t=>{
  const page=await setup(t)
  await openPanel(page);await page.selectOption('#filter-scope','all');await fetchCatalog(page)
  const a=tagRow(page,'分類甲','同名'),b=tagRow(page,'分類乙','同名')
  await a.locator('input').first().check()
  await b.locator('input').last().check()
  const priorIds=await page.evaluate(()=>({include:[...panelDraft.conditions.include],exclude:[...panelDraft.conditions.exclude]}))
  assert.notEqual(priorIds.include[0],priorIds.exclude[0])
  await page.selectOption('#filter-scope','current')
  assert.equal(await rows(page).count(),2)
  assert.deepEqual(await page.evaluate(()=>({include:[...panelDraft.conditions.include],exclude:[...panelDraft.conditions.exclude]})),priorIds)
  assert.equal(await page.locator('#filter-tags input:checked').count(),2)
  assert.equal(await page.locator('#filter-tags input:disabled').count(),2)
  // All selected rows are now removal-only; once removed they cannot reappear as candidates.
  await page.locator('#filter-tags input:checked').first().tap()
  assert.equal(await rows(page).count(),1)
  await fetchCatalog(page)
  assert.equal(await rows(page).count(),1)
  await page.locator('#filter-tags input:checked').first().tap()
  assert.equal(await rows(page).count(),0)
  // The existing candidate response is restored only by an explicit request in the appropriate scope.
  await page.selectOption('#filter-scope','descendants');await fetchCatalog(page)
  assert.equal(await rows(page).count(),3)
  await tagRow(page,'分類乙','同名').locator('input').first().check()
  await applyCount(page,1)
})

test('R2 late old-scope catalog response cannot restore candidates',async t=>{
  const page=await setup(t)
  await openPanel(page);await page.selectOption('#filter-scope','all')
  let held=deferred()
  // Hold the completed status (queued/running status still flows normally).
  await page.route('**/search/*/status',async route=>{
    const response=await route.fetch(),json=await response.json()
    if(json.status==='complete') held.resolve({route,response})
    else await route.fulfill({response})
  })
  await page.tap('#filter-catalog')
  const {route,response}=await held.promise
  await page.selectOption('#filter-scope','current')
  assert.equal(await rows(page).count(),0)
  const late=page.waitForResponse(r=>r.url().endsWith('/status'))
  await route.fulfill({response});await late
  await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))
  await page.unroute('**/search/*/status')
  assert.equal(await rows(page).count(),0)
  await fetchCatalog(page);assert.equal(await rows(page).count(),0)
})

test('R2 catalog failure and cancel leave only removable selections after scope change',async t=>{
  const page=await setup(t)
  await openPanel(page);await page.selectOption('#filter-scope','all');await fetchCatalog(page)
  await tagRow(page,'分類甲','同名').locator('input').first().check()
  await page.selectOption('#filter-scope','current')
  assert.equal(await rows(page).count(),1)
  await page.route('**/search/start',route=>route.abort(),{times:1})
  await page.tap('#filter-catalog')
  await page.waitForFunction(()=>document.querySelector('#filter-progress').textContent.includes('候補取得に失敗'))
  assert.equal(await rows(page).count(),1)
  const held=await holdNext(page,'**/search/start')
  await page.tap('#filter-catalog')
  const {route,response,json}=await held.promise
  await page.tap('#filter-catalog-cancel')
  const cancelled=page.waitForRequest(r=>r.url().endsWith('/search/'+json.job+'/cancel'))
  await route.fulfill({response});await cancelled
  assert.equal(await rows(page).count(),1)
  await page.locator('#filter-tags input:checked').first().tap()
  assert.equal(await rows(page).count(),0)
})

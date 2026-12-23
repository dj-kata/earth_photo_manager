// R5 uses the real server and synthetic JPEGs; fixture ages only a chosen job.
const {test:run}=require('node:test')
const test=(name,fn)=>run(name,{timeout:40000},fn)
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const readline=require('node:readline')
const path=require('node:path')

async function setup(t) {
  const child=spawn(process.env.PYTHON || 'python',['tests/mobile_search_r5_fixture.py'],{
    cwd:path.join(__dirname,'..'),env:{...process.env,QT_QPA_PLATFORM:'offscreen',PYTHONPATH:path.join(__dirname,'..')},stdio:['pipe','pipe','inherit']})
  const lines=readline.createInterface({input:child.stdout})
  const read=()=>new Promise((resolve,reject)=>{lines.once('line',resolve);child.once('exit',code=>reject(Error('fixture '+code)))})
  const url=await read()
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM})
  t.after(async()=>{await browser.close();child.stdin.end();await new Promise(resolve=>{if(child.exitCode!==null)return resolve();child.once('exit',resolve)})})
  const page=await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:390,height:844}})
  page.setDefaultTimeout(7000)
  await page.addInitScript(()=>{window.IntersectionObserver=class {constructor(cb){window.intersect=()=>cb([{isIntersecting:true}])}observe(){}}})
  await page.goto(url)
  await page.tap('#folders button:text("写真置き場")')
  await page.tap('#folders button:text("A")')
  await page.tap('#folders button:text("B")')
  await page.waitForSelector('#grid button:nth-child(60)')
  await page.tap('#filter')
  await page.waitForSelector('#filter-apply:enabled')
  await page.tap('#filter-apply')
  await page.waitForFunction(()=>document.querySelector('#search-summary').textContent.includes('65件'))
  await page.waitForSelector('#grid button:nth-child(60)')
  const command=async cmd=>{const p=read();child.stdin.write(cmd+'\n');assert.equal(await p,'ok')}
  const expire=async()=>command('expire '+await page.evaluate(()=>level.job))
  return {page,command,expire,url}
}
async function open60(page) {
  await page.tap('#grid button:nth-child(60)')
  await page.waitForSelector('#photo[data-quality=high]')
  assert.equal(await page.textContent('#caption'),'photo059.jpg')
}
async function retryExpired(page) {
  await page.tap('#next')
  await page.waitForSelector('#failure')
  await page.tap('#retry')
}
test('expired viewer page resumes exactly once at photo061',async t=>{
  const {page,expire}=await setup(t)
  await open60(page)
  await expire()
  await retryExpired(page)
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo060.jpg')
  await page.waitForSelector('#photo[data-quality=high]')
  assert.equal(await page.textContent('#caption'),'photo060.jpg')
})

test('relocated anchor follows changed ordering, previous page works',async t=>{
  const {page,command,expire}=await setup(t)
  await open60(page)
  await command('add')
  await command('rescan')
  await expire()
  await retryExpired(page)
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo060.jpg')
  for (const name of ['photo059.jpg','photo058.jpg','photo057.jpg']) {
    await page.tap('#prev')
    await page.waitForFunction(name=>document.querySelector('#caption').textContent===name,name)
  }
})

test('missing anchor shows explicit first-result notice after deletion',async t=>{
  const {page,command,expire}=await setup(t)
  await open60(page)
  await command('delete photo059.jpg')
  await command('rescan')
  await expire()
  await retryExpired(page)
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo000.jpg')
  assert.match(await page.textContent('#resume-notice'),/元の写真は見つかりません/)
  assert.match(await page.textContent('#search-summary'),/64件/)
})

test('zero new results close viewer and explain missing anchor',async t=>{
  const {page,command,expire}=await setup(t)
  await open60(page)
  await command('clear')
  await command('rescan')
  await expire()
  await retryExpired(page)
  await page.waitForSelector('dialog:first-of-type',{state:'hidden'})
  assert.match(await page.textContent('#search-summary'),/0件.*元の写真は見つかりません/)
})

test('transient page failure retries unchanged cursor and generation',async t=>{
  const {page}=await setup(t)
  await open60(page)
  const before=await page.evaluate(()=>level.job)
  await page.route('**/search/*/page/*',route=>route.abort(),{times:1})
  await page.tap('#next')
  await page.waitForSelector('#failure')
  assert.match(await page.textContent('#failure-message'),/読み込みに失敗/)
  await page.tap('#retry')
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo060.jpg')
  assert.equal(await page.evaluate(()=>level.job),before)
})

test('expired list resumes on the continuation in a new generation',async t=>{
  const {page,expire}=await setup(t)
  const before=await page.evaluate(()=>level.job)
  await expire()
  await page.tap('#more')
  await page.waitForFunction(()=>document.querySelector('#search-summary').textContent.includes('有効期限'))
  await page.tap('#search-retry')
  await page.waitForSelector('#grid button:nth-child(65)')
  assert.notEqual(await page.evaluate(()=>level.job),before)
  assert.equal(await page.locator('#grid button').count(),65)
})

test('cancel while start response is delayed; late job is released and no duplicate retry',async t=>{
  const {page,expire}=await setup(t)
  await open60(page)
  await expire()
  await page.tap('#next')
  await page.waitForSelector('#failure')
  let held
  await page.route('**/search/start',r=>{held=r},{times:1})
  await page.tap('#retry')
  await page.waitForFunction(()=>document.querySelector('#retry').disabled)
  assert.equal(await page.isDisabled('#next'),true)
  while(!held)await new Promise(r=>setTimeout(r,10))
  await page.tap('#recover-cancel')
  const released=page.waitForRequest(r=>r.url().endsWith('/cancel'))
  await held.continue()
  await released
  assert.equal(await page.textContent('#caption'),'photo059.jpg')
  await page.tap('#retry')
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo060.jpg')
})

test('browser back during recovery cannot resurrect the viewer',async t=>{
  const {page,expire}=await setup(t)
  await open60(page)
  await expire()
  await page.tap('#next')
  await page.waitForSelector('#failure')
  let held
  await page.route('**/search/start',r=>{held=r},{times:1})
  await page.tap('#retry')
  while(!held)await new Promise(r=>setTimeout(r,10))
  await page.goBack()
  await page.waitForSelector('dialog:first-of-type',{state:'hidden'})
  const released=page.waitForRequest(r=>r.url().endsWith('/cancel'))
  await held.continue()
  await released
  assert.equal(await page.isVisible('dialog:first-of-type'),false)
  assert.match(await page.textContent('#search-summary'),/有効期限/)
})

test('stopped share is not mistaken for expiration and not restarted',async t=>{
  const {page,command}=await setup(t)
  await open60(page)
  let starts=0
  page.on('request',r=>{if(r.url().endsWith('/search/start'))starts++})
  await command('stop')
  await page.tap('#next')
  await page.waitForSelector('#failure')
  assert.match(await page.textContent('#failure-message'),/読み込みに失敗/)
  await page.tap('#retry')
  await page.waitForSelector('#failure')
  assert.equal(starts,0)
})

test('new filter during list recovery cancels the old job and ignores late response',async t=>{
  const {page,expire}=await setup(t)
  await expire()
  await page.tap('#more')
  await page.waitForFunction(()=>document.querySelector('#search-summary').textContent.includes('有効期限'))
  let held
  await page.route('**/search/start',r=>{held=r},{times:1})
  await page.tap('#search-retry')
  while(!held)await new Promise(r=>setTimeout(r,10))
  await page.tap('#filter')
  await page.waitForSelector('#filter-apply:enabled')
  await page.fill('#filter-name','photo000')
  await page.tap('#filter-apply')
  await page.waitForFunction(()=>document.querySelector('#search-summary').textContent.includes('1件'))
  const released=page.waitForRequest(r=>r.url().endsWith('/cancel'))
  await held.continue()
  await released
  assert.equal(await page.locator('#grid button').count(),1)
  assert.match(await page.locator('#grid button').first().textContent(),/photo000/)
})

test('active viewing renews only its own generation at bounded intervals',async t=>{
  const {page}=await setup(t)
  await page.tap('#grid button:first-child')
  await page.waitForSelector('#photo[data-quality=high]')
  const id=await page.evaluate(()=>level.job)
  await page.evaluate(()=>{level.lastTouch=performance.now()-61000})
  let touched=0
  page.on('request',r=>{if(r.url().endsWith('/touch'))touched++})
  const request=page.waitForRequest(r=>r.url().endsWith('/search/'+id+'/touch'))
  await page.tap('#next')
  await request
  await page.tap('#next')
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo002.jpg')
  assert.equal(touched,1)
})

// R6: recovery can leave only the second page in memory. Hold the real
// previous-page HTTP response while the user moves within that page.
async function recoverWithPrevious(t) {
  const {page,command,expire}=await setup(t)
  await open60(page)
  await command('add')
  await command('rescan')
  await expire()
  await retryExpired(page)
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='photo060.jpg')
  for (const name of ['photo059.jpg','photo058.jpg']) {
    await page.tap('#prev')
    await page.waitForFunction(name=>document.querySelector('#caption').textContent===name,name)
  }
  assert.deepEqual(await page.evaluate(()=>({index,previous:!!level.previous,count:level.photos.length})),
    {index:0,previous:true,count:7})
  await page.waitForSelector('#photo[data-quality=high]')
  return page
}
async function holdPrevious(page) {
  let release, received, fail
  const gate=new Promise(resolve=>{release=resolve})
  const ready=new Promise((resolve,reject)=>{received=resolve;fail=reject})
  const cursor=await page.evaluate(()=>level.previous)
  const url=await page.evaluate(cursor=>new URL('search/'+level.job+'/page/'+cursor,location.href).href,cursor)
  await page.route(url,async route=>{
    try {
      const response=await route.fetch()
      assert.equal(response.status(),200)
      received()
      await gate
      await route.fulfill({response})
    } catch(error) {fail(error);throw error}
  },{times:1})
  await page.tap('#prev')
  await ready
  assert.equal(await page.evaluate(()=>!!level.pending),true)
  return async()=>{
    release()
    await page.waitForFunction(()=>!level.pending && level.photos.length===67)
  }
}
async function assertSelected(page,name,tags,expectedIndex) {
  await page.waitForFunction(name=>document.querySelector('#photo[data-quality=high]')?.alt===name,name)
  const state=await page.evaluate(()=>({
    caption:document.querySelector('#caption').textContent,
    photo:document.querySelector('#photo').alt,
    stage:document.querySelector('#stage').dataset.item,
    id:level.photos[index]?.id,
    indexed:level.photos[index]?.name,
    last:level.last,index,
    tags:Array.from(document.querySelectorAll('#tags span'),e=>e.textContent).sort(),
    indexedTags:(level.photos[index]?.tags||[]).map(t=>t.name).sort()
  }))
  assert.equal(state.caption,name)
  assert.equal(state.photo,name)
  assert.equal(state.indexed,name)
  assert.equal(state.stage,state.id)
  assert.equal(state.index,expectedIndex)
  assert.equal(state.last,expectedIndex)
  assert.deepEqual(state.tags,[...tags].sort())
  assert.deepEqual(state.indexedTags,[...tags].sort())
}

test('R6 delayed previous page preserves latest photo, index and tags; next is not repeated',async t=>{
  const page=await recoverWithPrevious(t)
  const finish=await holdPrevious(page)
  await page.tap('#next')
  await assertSelected(page,'photo059.jpg',['旅行'],1)
  await page.tap('#next')
  await assertSelected(page,'photo060.jpg',['旅行','人物A'],2)
  await finish()
  await assertSelected(page,'photo060.jpg',['旅行','人物A'],62)
  await page.tap('#next')
  await assertSelected(page,'photo061.jpg',['旅行','人物A'],63)
})

test('R6 close during previous page request does not reopen viewer; forward restores same photo',async t=>{
  const page=await recoverWithPrevious(t)
  const finish=await holdPrevious(page)
  await page.tap('#close')
  await page.waitForSelector('dialog:first-of-type',{state:'hidden'})
  await finish()
  assert.equal(await page.isVisible('dialog:first-of-type'),false)
  assert.equal(await page.locator('#stage img').count(),0)
  assert.deepEqual(await page.evaluate(()=>({index,last:level.last,name:level.photos[index]?.name})),
    {index:60,last:60,name:'photo058.jpg'})
  await page.goForward()
  await assertSelected(page,'photo058.jpg',['旅行'],60)
})

test('R6 reopen another photo during previous page request preserves the new selection',async t=>{
  const page=await recoverWithPrevious(t)
  const finish=await holdPrevious(page)
  await page.tap('#close')
  await page.waitForSelector('dialog:first-of-type',{state:'hidden'})
  await page.tap('#grid button:nth-child(3)')
  await assertSelected(page,'photo060.jpg',['旅行','人物A'],2)
  await finish()
  await assertSelected(page,'photo060.jpg',['旅行','人物A'],62)
  await page.tap('#next')
  await assertSelected(page,'photo061.jpg',['旅行','人物A'],63)
})

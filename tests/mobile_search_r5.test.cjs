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

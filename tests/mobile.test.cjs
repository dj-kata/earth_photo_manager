// node --test tests/mobile.test.cjs (Playwright and Chromium)
const {test:run} = require('node:test')
const test = (name, fn) => run(name, {timeout:20000}, fn)
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const html = require('node:fs').readFileSync(__dirname+'/../resources/mobile.html','utf8')

async function setup(t, auto=false) {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM})
  t.after(()=>browser.close())
  const page = await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:390,height:844}})
  page.setDefaultTimeout(5000)
  await page.addInitScript(() => {
    window.IntersectionObserver = class {
      constructor(cb) { window.intersect = () => cb([{isIntersecting:true}]) }
      observe() {}
    }
  })
  const items = Array.from({length:62},(_,i)=>({id:String(i+1),name:String(i+1)}))
  let signal
  const nextRequest = () => new Promise(resolve=>{ signal = resolve })
  let waiting = nextRequest()
  let requests = 0
  await page.route('http://gallery/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/') return route.fulfill({contentType:'text/html',body:html})
    if (path === '/list/roots/0') return route.fulfill({json:{items:items.slice(0,60),more:true,next:"boundary-60"}})
    if (path === '/list/roots/boundary-60') {
      requests++
      signal(route)
      return
    }
    return route.fulfill({status:204})
  })
  await page.goto('http://gallery/')
  await page.waitForSelector('#grid button:nth-child(60)')
  if (auto) await page.evaluate(()=>window.intersect())
  await page.locator('#grid button').last().tap()
  async function reply(ok=true) {
    const route = await waiting
    waiting = nextRequest()
    await route.fulfill(ok ? {json:{items:items.slice(60),more:false}} : {status:503})
    if (ok) await page.waitForSelector('#grid button:nth-child(62)',{state:'attached'})
  }
  async function check(i) {
    await page.waitForFunction(n=>document.querySelector('#caption').textContent===String(n),i)
    assert.equal(await page.getAttribute('#stage','data-item'),String(i))
    assert.equal(await page.isDisabled('#prev'),i===1)
    assert.equal(await page.isDisabled('#next'),i===62)
    assert.equal(await page.locator('#grid button').count(),62)
  }
  return {page,reply,check,requests:()=>requests}
}

for (const action of ['prev','reopen']) test('late response after '+action, async t=>{
  const {page,reply,check,requests} = await setup(t)
  await page.tap('#next')
  if (action==='prev') await page.tap('#prev')
  else {
    await page.tap('#close')
    await page.tap('#grid button:nth-child(59)')
  }
  await reply()
  await check(59)
  await page.tap('#next')
  await page.tap('#next')
  await check(61)
  assert.equal(requests(),1)
})

for (const auto of [true,false]) test('retry '+(auto?'automatic':'explicit'),async t=>{
  const {page,reply,check,requests} = await setup(t,auto)
  if (!auto) await page.tap('#next')
  await reply(false)
  await page.waitForSelector('dialog #retry')
  assert.equal(await page.textContent('#caption'),'60')
  await page.evaluate(()=>window.intersect())
  await page.tap('#retry')
  await reply()
  await check(auto?60:61)
  if (auto) await page.tap('#next')
  await page.tap('#next')
  await check(62)
  assert.equal(requests(),2)
})

test('overlapping requests advance once',async t=>{
  const {page,reply,check,requests} = await setup(t,true)
  await page.evaluate(()=>{
    window.intersect()
    document.querySelector('#next').click()
    const photo = document.querySelector('#stage')
    photo.ontouchstart({touches:[{clientX:220,clientY:300}]})
    photo.ontouchend({changedTouches:[{clientX:40,clientY:300}]})
  })
  await reply()
  await check(61)
  assert.equal(requests(),1)
})

test('missing preview keeps its own caption and navigation', async t=>{
  const {page, reply, check} = await setup(t,true)
  await page.route('**/preview/61', route=>route.fulfill({status:404}))
  await reply()
  await check(60)
  await page.tap('#next')
  await check(61)
  await page.waitForSelector('#again')
  assert.equal(await page.locator('#photo').count(),0)
  await page.tap('#next')
  await check(62)
})

const jpeg = (width=320) => ({
  contentType:'image/svg+xml',
  body:'<svg xmlns="http://www.w3.org/2000/svg" width="'+width+'" height="240"><rect width="100%" height="100%" fill="green"/></svg>'
})

async function gallery(t, intercept=()=>false) {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM})
  t.after(()=>browser.close())
  const page = await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:390,height:844}})
  page.setDefaultTimeout(5000)
  const tags = ['同名ひとつ','同名ふたつ','<script>&長い名前'.repeat(4),'タグ4','タグ5','タグ6','タグ7','タグ8']
    .map((name,i)=>({name,color:i%2?'#ffffff':'#000000'}))
  const items = Array.from({length:62},(_,i)=>({id:String(i+1),name:(i+1)+'.jpg',
    tags:i===0?tags:[{name:'写真'+(i+1),color:'#227766'}]}))
  await page.route('http://gallery/**',async route=>{
    const path = new URL(route.request().url()).pathname
    if (await intercept(path,route)) return
    if (path==='/before') return route.fulfill({contentType:'text/html',body:'<a href="/session/">open</a>'})
    if (path==='/session/') return route.fulfill({contentType:'text/html',body:html})
    if (path.includes('/list/roots/')) return route.fulfill({json:{items:[{folder:true,id:'a',name:'A'}]}})
    if (path.includes('/list/a/')) return route.fulfill({json:{items:[{folder:true,id:'b',name:'B'}]}})
    if (path.includes('/list/b/')) return route.fulfill({json:path.endsWith('/0')
      ? {items:items.slice(0,60),more:true,next:'after60'}:{items:items.slice(60),more:false}})
    return route.fulfill(jpeg(path.includes('/preview/')?1920:320))
  })
  await page.goto('http://gallery/before')
  await page.tap('a')
  await page.waitForSelector('#folders button')
  return page
}

async function child(page) {
  await page.tap('#folders button:text("A")')
  await page.tap('#folders button:text("B")')
  await page.waitForSelector('#grid button')
}

test('thumbnail, safe badges, failure and high-quality retry',async t=>{
  let resolve, attempt=0
  const stalled = new Promise(r=>resolve=r)
  const page=await gallery(t,(path,route)=>{
    if(path.endsWith('/preview/1') && !attempt++) {resolve(route);return true}
  })
  await child(page)
  await page.waitForFunction(()=>document.querySelector('#grid img').naturalWidth===320)
  await page.selectOption('#size','100px')
  await page.waitForSelector('.badges span')
  const labels = await page.locator('#grid button').first().locator('.badges span').allTextContents()
  assert.deepEqual(labels.slice(0,2),['同名','同名'])
  assert.match(labels.at(-1),/^\+\d+$/)
  await page.selectOption('#size','240px')
  await page.waitForFunction(()=>document.querySelectorAll('#grid button:first-child .badges span').length===8)
  await page.selectOption('#size','150px')
  await page.locator('#grid button').first().tap()
  await page.waitForSelector('#photo[data-quality=thumb]')
  assert.match(await page.textContent('#quality'),/読み込み中/)
  assert.match(await page.textContent('#tags'),/<script>&/)
  assert.equal(await page.locator('#tags script').count(),0)
  assert.deepEqual(await page.locator('#tags span').evaluateAll(nodes=>nodes.slice(0,2).map(n=>getComputedStyle(n).color)),['rgb(255, 255, 255)','rgb(17, 24, 39)'])
  await (await stalled).fulfill({status:404})
  await page.waitForSelector('#again')
  assert.match(await page.textContent('#quality'),/低解像度/)
  await page.tap('#again')
  await page.waitForSelector('#photo[data-quality=high]')
  assert.equal(await page.textContent('#quality'),'')
})

test('late thumbnail cannot replace decoded preview',async t=>{
  let resolve
  const waiting=new Promise(r=>resolve=r)
  const page=await gallery(t,(path,route)=>{
    if(path.endsWith('/thumb/1')) {resolve(route);return true}
  })
  await child(page)
  await page.locator('#grid button').first().tap()
  await page.waitForSelector('#photo[data-quality=high]')
  await (await waiting).fulfill(jpeg())
  await page.waitForFunction(()=>document.querySelector('#grid img').complete)
  assert.equal(await page.locator('#photo').evaluate(img=>img.naturalWidth),1920)
})

test('one in-flight neighbor, stale image never changes current photo or tags',async t=>{
  let resolve,count=0
  const waiting=new Promise(r=>resolve=r)
  const page=await gallery(t,(path,route)=>{
    if(path.endsWith('/preview/2')) {count++;resolve(route);return true}
  })
  await child(page)
  await page.locator('#grid button').first().tap()
  const held=await waiting
  assert.equal(held.request().headers()['x-prefetch'],'1')
  await page.tap('#next')
  await page.tap('#next')
  await page.waitForSelector('#photo[data-quality=high]')
  await held.fulfill({status:500}).catch(()=>{})
  assert.equal(count,1)
  assert.equal(await page.textContent('#caption'),'3.jpg')
  assert.equal(await page.textContent('#tags'),'写真3')
  assert.equal(await page.isVisible('#again'),false)
})

test('browser back, forward, breadcrumbs, scroll and single top guard',async t=>{
  const page=await gallery(t)
  const depth=async n=>page.waitForFunction(n=>document.querySelectorAll('nav button').length===n,n)
  await child(page)
  await page.selectOption('#size','100px')
  await page.tap('#grid button:nth-child(60)')
  await page.tap('#next')
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='61.jpg')
  await page.tap('#next')
  const length=await page.evaluate(()=>history.length)
  await page.goBack()
  await page.waitForSelector('dialog',{state:'hidden'})
  assert.equal(await page.locator('#grid button').count(),62)
  assert.equal(await page.locator('#grid button').last().evaluate(b=>b.getBoundingClientRect().bottom<=innerHeight+1),true)
  await page.goBack()
  await depth(2)
  await page.goForward()
  await depth(3)
  assert.equal(await page.inputValue('#size'),'100px')
  assert.equal(await page.locator('#grid button').count(),62)
  await page.goForward()
  await page.waitForSelector('dialog')
  assert.equal(await page.textContent('#caption'),'62.jpg')
  await page.tap('#close')
  await page.waitForSelector('dialog',{state:'hidden'})
  await page.goBack()
  await depth(2)
  await page.goBack()
  await depth(1)
  await child(page)
  await page.locator('nav button').first().tap()
  await depth(1)
  assert.ok(await page.evaluate(()=>history.length)<=length)
  await page.goBack()
  assert.equal(page.url(),'http://gallery/session/')
  await page.goBack()
  assert.equal(page.url(),'http://gallery/before')
})

test('back while loading, reopen, cancel and reload',async t=>{
  let resolve
  const pending=new Promise(r=>resolve=r)
  const page=await gallery(t,(path,route)=>{
    if(path.endsWith('/preview/1')) {resolve(route);return true}
  })
  await child(page)
  await page.tap('#grid button:first-child')
  const old=await pending
  await page.goBack()
  await page.tap('#grid button:nth-child(2)')
  await old.fulfill({status:404}).catch(()=>{})
  await page.waitForSelector('#photo[data-quality=high]')
  assert.equal(await page.textContent('#tags'),'写真2')
  await page.keyboard.press('Escape')
  await page.waitForSelector('dialog',{state:'hidden'})
  assert.equal(await page.locator('nav button').count(),3)
  await page.reload()
  await page.waitForSelector('#folders button')
  assert.equal(await page.locator('nav button').count(),1)
})

test('no guard before interaction and no reopening after back at page boundary',async t=>{
  const page=await gallery(t)
  await page.goBack()
  assert.equal(page.url(),'http://gallery/before')
  await page.tap('a')
  await child(page)
  await page.tap('#grid button:first-child')
  await page.waitForSelector('#photo[data-quality=high]')
  assert.deepEqual(await page.evaluate(()=>history.state),{depth:2,view:true})
  await page.goBack()
  await page.waitForSelector('dialog',{state:'hidden'})

  const pending=await setup(t)
  await pending.page.tap('#next')
  await pending.page.goBack()
  await pending.reply()
  assert.equal(await pending.page.isVisible('dialog'),false)
})

// Returning to the top must not permanently consume its one-entry guard.
test('top guard re-arms on each visit without growing history', async t=>{
  const page = await gallery(t)
  let maxLength
  const depth = async n => page.waitForFunction(n=>document.querySelectorAll('nav button').length===n,n)
  for (let i=0; i<4; i++) {
    await child(page)
    // Alternate browser history and breadcrumb navigation to the top.
    if (i%2) {
      await page.locator('nav button').first().tap()
    } else {
      await page.goBack()
      await depth(2)
      await page.goBack()
    }
    await depth(1)
    assert.deepEqual(await page.evaluate(()=>history.state),{depth:0,guarded:true})
    const length = await page.evaluate(()=>history.length)
    if (i===0) maxLength = length
    assert.equal(length,maxLength)
    await page.goBack()
    assert.equal(page.url(),'http://gallery/session/')
    await depth(1)
    assert.deepEqual(await page.evaluate(()=>history.state),{depth:-1})
    assert.equal(await page.evaluate(()=>history.length),maxLength)
  }
  // A second consecutive back without a new interaction still leaves.
  await page.goBack()
  assert.equal(page.url(),'http://gallery/before')
})

test('viewer history stays intact after re-arming the top guard', async t=>{
  const page = await gallery(t)
  await child(page)
  await page.locator('nav button').first().tap()
  await page.waitForFunction(()=>document.querySelectorAll('nav button').length===1)
  await page.goBack()
  assert.deepEqual(await page.evaluate(()=>history.state),{depth:-1})
  await child(page)
  await page.tap('#grid button:first-child')
  await page.tap('#next')
  await page.waitForFunction(()=>document.querySelector('#caption').textContent==='2.jpg')
  const length = await page.evaluate(()=>history.length)
  assert.deepEqual(await page.evaluate(()=>history.state),{depth:2,view:true})
  await page.goBack()
  await page.waitForSelector('dialog',{state:'hidden'})
  await page.goForward()
  await page.waitForSelector('dialog')
  assert.equal(await page.textContent('#caption'),'2.jpg')
  await page.tap('#close')
  await page.waitForSelector('dialog',{state:'hidden'})
  assert.deepEqual(await page.evaluate(()=>history.state),{depth:2})
  assert.equal(await page.evaluate(()=>history.length),length)
  await page.goBack()
  await page.waitForFunction(()=>document.querySelectorAll('nav button').length===2)
  await page.goBack()
  await page.waitForFunction(()=>document.querySelectorAll('nav button').length===1)
  await page.goBack()
  assert.equal(page.url(),'http://gallery/session/')
  await page.goBack()
  assert.equal(page.url(),'http://gallery/before')
})

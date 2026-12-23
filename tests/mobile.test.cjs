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
    assert.equal(await page.getAttribute('#photo','src'),'preview/'+i)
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
    const photo = document.querySelector('#photo')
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
  await page.waitForFunction(()=>document.querySelector('#photo').complete)
  assert.equal(await page.locator('#photo').evaluate(img=>img.naturalWidth),0)
  await page.tap('#next')
  await check(62)
})

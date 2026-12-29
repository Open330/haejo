// Exercise the actual local page handlers without launching Safari or an AX client.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const html = fs.readFileSync(__dirname + '/safari.html', 'utf8')
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n')
function trial(id, count, clone=false) {
  const nodes = {page:{value:'1'},choice:{value:'none'},events:{textContent:0},last:{textContent:'none'}}
  for(const key of ['next','top','bottom']) {
    assert.ok(html.includes('<button id="'+key+'">'))
    nodes[key]={id:key,textContent:key[0].toUpperCase()+key.slice(1),matches:t=>t==='button'}
  }
  nodes.fields = {value:'initial/empty'}
  nodes['[aria-label="Note"]'] = {value:'initial'}
  nodes['[aria-label="Details"]'] = {value:''}
  let click, sample
  const document={
    querySelector:selector=>nodes[selector] || nodes[selector.slice(1)],
    querySelectorAll:()=>[],
    addEventListener:(name,handler)=>{if(name==='click')click=handler}
  }
  vm.runInNewContext(script,{document,setInterval:fn=>{sample=fn},location:{hash:'#complex'}})
  nodes['[aria-label="Details"]'].value='A B'
  sample()
  assert.equal(nodes.fields.value,'initial/other')
  nodes['[aria-label="Details"]'].value='A  B'
  sample()
  assert.equal(nodes.fields.value,'initial/exact')
  nodes['[aria-label="Details"]'].value=''
  sample()
  assert.equal(nodes.fields.value,'initial/empty')
  const target = clone ? {...nodes[id],onclick:null} : nodes[id]
  for(let i=0;i<count;i++){target.onclick?.();click({target})}
  return [nodes.events.textContent,nodes.last.textContent,nodes.page.value,nodes.choice.value]
}
assert.deepEqual(trial('next',1),[1,'Next','2','none'])
assert.deepEqual(trial('next',1,true),[1,'Next','1','none'])
assert.deepEqual(trial('next',2),[2,'Next','3','none'])
assert.deepEqual(trial('top',1),[1,'Top','1','top'])
assert.deepEqual(trial('bottom',1),[1,'Bottom','1','bottom'])
console.log('Synthetic page state checks passed')

const disclosure = fs.readFileSync(__dirname + '/disclosure.html', 'utf8')
const attrs = {'aria-expanded': disclosure.match(/<button aria-expanded="(\w+)"/)[1]}
const button = {
  getAttribute: key => attrs[key],
  setAttribute: (key, value) => { attrs[key] = value }
}
vm.runInNewContext(disclosure.match(/<script>([\s\S]*?)<\/script>/)[1], {
  document: {querySelector: () => button}
})
assert.equal(attrs['aria-expanded'], 'false')
button.onclick()
assert.equal(attrs['aria-expanded'], 'true')
button.onclick()
assert.equal(attrs['aria-expanded'], 'false')
console.log('Disclosure state checks passed')

const resultPage = fs.readFileSync(__dirname + '/result.html', 'utf8')
function checkPage(hash, clicks) {
  const next = {}, copies = [], tasks = []
  const page = {
    textContent: '1페이지', after: copy => copies.push(copy.textContent),
    cloneNode: () => ({textContent: page.textContent})
  }
  vm.runInNewContext(resultPage.match(/<script>([\s\S]*?)<\/script>/)[1], {
    document: {querySelector: selector => selector === 'button' ? next : page},
    location: {hash}, setTimeout: fn => tasks.push(fn)
  })
  for(let i = 0; i < clicks; i++) next.onclick()
  const immediate = page.textContent
  tasks.forEach(fn => fn())
  return [immediate, page.textContent, ...copies]
}
assert.deepEqual(checkPage('', 1), ['2페이지', '2페이지'])
assert.deepEqual(checkPage('', 2), ['3페이지', '3페이지'])
assert.deepEqual(checkPage('#noop', 1), ['1페이지', '1페이지'])
assert.deepEqual(checkPage('#rollback', 1), ['2페이지', '1페이지'])
assert.deepEqual(checkPage('#duplicate', 1), ['2페이지', '2페이지', '2페이지'])
console.log('Requested text fixture checks passed')

const installCover = require('./cover')
for (const changeText of [false, true]) {
  const status = {}, shields = [], timers = []
  const section = {scrollTop:0, addEventListener(name, handler) {
    assert.equal(name, 'scroll')
    this.scroll = handler
  }}
  const nodes = {section, header:{append() {}}, '#bottom': {
    getBoundingClientRect: () => ({left:4, top:8, width:80, height:30})
  }}
  installCover({
    querySelector: key => nodes[key],
    createElement: tag => tag === 'output' ? status : {style:{}},
    body: {append: shield => shields.push(shield)}
  }, (fn, ms) => { assert.equal(ms, 3000); timers.push(fn) }, changeText)
  section.scroll()
  assert.equal(timers.length, 0)
  section.scrollTop = 600
  section.scroll()
  section.scroll()
  assert.equal(status.value, changeText ? 'cover' : 'ready')
  assert.equal(timers.length, 1)
  assert.equal(shields.length, 0)
  timers[0]()
  assert.equal(status.value, 'blocked')
  assert.equal(shields.length, 1)
  assert.equal(shields[0].style.top, '8px')
  assert.equal(shields[0].style.width, '80px')
}
console.log('Cover-only and visible-change controls passed')

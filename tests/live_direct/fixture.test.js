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

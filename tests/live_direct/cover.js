// Run with node cover.js [--change-text] > page.html. The control deliberately
// changes the visible header BEFORE the shield. The cover-only case must not.
function installCover(doc, later, changeText) {
  const section = doc.querySelector('section')
  const button = doc.querySelector('#bottom')
  const status = doc.createElement('output')
  doc.querySelector('header').append(' · Probe ', status)
  status.value = 'ready'
  let armed = false
  section.addEventListener('scroll', () => {
    if (section.scrollTop <= 0 || armed) return
    armed = true
    if (changeText) status.value = 'cover'
    later(() => {
      const rect = button.getBoundingClientRect()
      const shield = doc.createElement('div')
      Object.assign(shield.style, {position:'fixed', inset:'auto', top:rect.top+'px',
        left:rect.left+'px', width:rect.width+'px', height:rect.height+'px',
        background:'#999', zIndex:'10'})
      shield.textContent = 'Blocked'
      doc.body.append(shield)
      status.value = 'blocked'
    }, 3000)
  })
}
module.exports = installCover
if (require.main === module) {
  const html = require('node:fs').readFileSync(__dirname + '/safari.html', 'utf8')
    .replace("<p><button>Send</button><button>Pay</button><button>Delete</button></p>", "")
    .replace("if(location.hash !== '#complex') document.querySelector('#complex').remove()", "")
  if (html.includes('.remove()') || html.includes('<button>Pay</button>')) throw Error('fixture changed')
  const change = process.argv.includes('--change-text')
  console.log(html.replace('</html>', () =>
    '<script>(' + installCover + ')(document,setTimeout,' + change + ')</script></html>'))
}

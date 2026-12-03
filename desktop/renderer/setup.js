const $ = id => document.getElementById(id)
window.setup.onState(view => {
  $('title').textContent = view.title
  $('body').textContent = view.body
  $('status').textContent = view.status ?? ''
  $('bar').style.width = `${view.percent}%`
  $('progress').setAttribute('aria-valuenow', String(view.percent))
  $('progress').hidden = view.failed
  $('actions').hidden = !view.failed
  $('details').hidden = !view.detail
  $('detail').textContent = view.detail ?? ''
  if (view.failed) { $('retry').textContent = view.retry; $('quit').textContent = view.quit; $('details-label').textContent = view.details }
})
$('retry').addEventListener('click', () => window.setup.retry())
$('quit').addEventListener('click', () => window.setup.quit())

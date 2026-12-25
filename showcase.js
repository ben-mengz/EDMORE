// Showcase: theme switch, reveal on scroll, counters, hero video zoom, video tabs, lightbox.
const root = document.documentElement
document.querySelectorAll('.theme').forEach(b => b.addEventListener('click', () => {
  root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark'
  localStorage.setItem('theme', root.dataset.theme)
}))
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', e => { if (!localStorage.getItem('theme')) root.dataset.theme = e.matches ? 'dark' : 'light' })

const still = matchMedia('(prefers-reduced-motion: reduce)').matches
const seen = new IntersectionObserver(entries => entries.forEach(e => {
  if (!e.isIntersecting) return
  e.target.classList.add('in'); seen.unobserve(e.target)
}), { threshold: .12 })
document.querySelectorAll('.reveal').forEach((el, i) => { el.style.setProperty('--d', `${(i % 3) * 90}ms`); seen.observe(el) })

const counted = new IntersectionObserver(entries => entries.forEach(e => {
  if (!e.isIntersecting) return
  counted.unobserve(e.target)
  const end = +e.target.dataset.count, t0 = performance.now(), ms = still ? 0 : 1400
  const step = t => { const k = ms ? Math.min(1, (t - t0) / ms) : 1; e.target.textContent = Math.round(end * (1 - (1 - k) ** 3)); if (k < 1) requestAnimationFrame(step) }
  requestAnimationFrame(step)
}))
document.querySelectorAll('[data-count]').forEach(el => counted.observe(el))

// the hero video grows to full size as it scrolls into view
const grow = document.querySelectorAll('.grow')
const onScroll = () => grow.forEach(el => {
  const r = el.getBoundingClientRect(), k = Math.min(1, Math.max(0, (innerHeight - r.top) / (innerHeight * .9)))
  el.style.setProperty('--s', still ? 1 : (.9 + .1 * k).toFixed(3))
})
addEventListener('scroll', onScroll, { passive: true }); onScroll()

document.querySelectorAll('.player').forEach(box => {
  const video = box.querySelector('video'), cap = box.querySelector('.cap'), say = box.querySelector('.say')
  const tabs = box.querySelectorAll('.seg button')
  tabs.forEach(b => b.addEventListener('click', () => {
    tabs.forEach(o => o.setAttribute('aria-selected', String(o === b)))
    video.poster = b.dataset.poster; video.src = b.dataset.src; video.play().catch(() => {})
    cap.textContent = b.dataset.cap
    if (say) say.textContent = b.dataset.say
  }))
})

// clips with speech start muted; one button gives the sound, for one clip at a time
document.querySelectorAll('.sound').forEach(button => {
  const video = document.getElementById(button.dataset.for)
  button.addEventListener('click', () => {
    if (video.muted) {
      document.querySelectorAll('.sound').forEach(o => { document.getElementById(o.dataset.for).muted = true })
      video.currentTime = 0
    }
    video.muted = !video.muted
    video.play().catch(() => {})
  })
  video.addEventListener('volumechange', () => {
    button.setAttribute('aria-pressed', String(!video.muted))
    button.textContent = video.muted ? 'Sound on' : 'Sound off'
  })
})

// one script, two imports: AutoScript or OpenScript
const swap = document.getElementById('swap')
swap?.querySelectorAll('.seg button').forEach(b => b.addEventListener('click', () => {
  swap.dataset.lib = b.dataset.lib
  swap.querySelectorAll('.seg button').forEach(o => o.setAttribute('aria-pressed', String(o === b)))
}))

const box = document.getElementById('lightbox')
if (box) {
  document.querySelectorAll('.gallery img, .layouts img, .tile.pic img, .samples img').forEach(img => img.addEventListener('click', () => {
    box.querySelector('img').src = img.src
    box.querySelector('p').textContent = img.alt
    box.showModal()
  }))
  box.addEventListener('click', () => box.close())
}

// videos that only play while on screen
const onScreen = new IntersectionObserver(entries => entries.forEach(e => {
  if (e.isIntersecting) e.target.play().catch(() => {}); else e.target.pause()
}), { threshold: .4 })
document.querySelectorAll('video[data-onscreen]').forEach(v => onScreen.observe(v))

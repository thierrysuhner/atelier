// The recorder (step 27), added by the gateway to every page of a run. It records what the
// developer does while trying the software: page loads, clicks, inputs, form submits,
// JavaScript errors, and failed requests. Events go back to the gateway, which logs them;
// nothing leaves this computer. Passwords and fields that look like secrets are masked.
;(function () {
  if (window.__seEnvRecorder) return
  window.__seEnvRecorder = true
  // The same words as SECRET_WORDS in gateway_proxy.py (a test keeps them equal).
  var SECRET = /pass|pwd|pw(?![a-z])|pin(?![a-z])|otp(?![a-z])|secret|token|key|auth|cookie|credit|card|iban|cvc|cvv/i
  var MASK = '•••'
  var queue = []
  var timer = null

  function short(text, size) {
    text = String(text == null ? '' : text).replace(/\s+/g, ' ').trim()
    return text.length > size ? text.slice(0, size - 1) + '…' : text
  }

  // "the button "Register parcel"", "the field "E-mail" (#email)": readable for a person
  // and for the agent that reads the bug report.
  function text(el) {
    return el ? el.innerText || el.textContent || '' : ''
  }

  function describe(el) {
    if (!el || !el.tagName) return ''
    var tag = el.tagName.toLowerCase()
    var role = el.getAttribute('role') || ''
    var label =
      el.getAttribute('aria-label') ||
      (el.labels && text(el.labels[0])) ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      el.getAttribute('alt') ||
      (tag === 'input' ? '' : text(el)) ||
      el.getAttribute('value') ||
      el.getAttribute('name') ||
      ''
    var where = el.id ? '#' + el.id : el.getAttribute('name') ? '[name=' + el.getAttribute('name') + ']' : ''
    var kind = role || (tag === 'a' ? 'link' : tag === 'input' ? 'field (' + (el.type || 'text') + ')' : tag)
    return short(kind + ' "' + short(label, 60) + '"' + (where ? ' ' + where : ''), 140)
  }

  function target(el) {
    // The element that means something: the button around an icon, the link around a span.
    return (el && el.closest && el.closest('button, a, [role=button], input, select, textarea, label, summary')) || el
  }

  function secret(el) {
    if (!el) return false
    return el.type === 'password' || SECRET.test(el.name || '') || SECRET.test(el.id || '') ||
      SECRET.test(el.getAttribute('autocomplete') || '')
  }

  function record(event) {
    event.page = location.pathname + location.search
    event.time = Date.now() / 1000
    queue.push(event)
    if (!timer) timer = setTimeout(flush, 400)
  }

  function flush() {
    timer = null
    if (!queue.length) return
    var body = JSON.stringify(queue.splice(0, queue.length))
    try {
      if (navigator.sendBeacon && navigator.sendBeacon('/__se_env__/events', new Blob([body], { type: 'application/json' }))) return
    } catch (e) {}
    try {
      originalFetch('/__se_env__/events', { method: 'POST', body: body, keepalive: true, headers: { 'Content-Type': 'application/json' } })
    } catch (e) {}
  }

  record({ kind: 'page', title: short(document.title, 120), referrer: document.referrer ? 'yes' : '' })

  document.addEventListener('click', function (e) {
    var el = target(e.target)
    record({ kind: 'click', target: describe(el) })
  }, true)

  document.addEventListener('change', function (e) {
    var el = e.target
    if (!el || !el.tagName) return
    var value = el.type === 'checkbox' || el.type === 'radio' ? (el.checked ? 'checked' : 'unchecked') : el.value
    record({ kind: 'input', target: describe(el), value: secret(el) ? MASK : short(value, 200) })
  }, true)

  document.addEventListener('submit', function (e) {
    var form = e.target
    record({ kind: 'submit', target: describe(form), action: form.getAttribute('action') || location.pathname,
      method: (form.getAttribute('method') || 'get').toUpperCase() })
  }, true)

  window.addEventListener('error', function (e) {
    record({ kind: 'error', message: short(e.message || 'error', 300),
      where: e.filename ? short(e.filename.split('/').pop() + ':' + e.lineno, 80) : '' })
  })
  window.addEventListener('unhandledrejection', function (e) {
    var reason = e.reason
    record({ kind: 'error', message: short(reason && reason.message ? reason.message : reason, 300) })
  })
  var originalError = console.error
  console.error = function () {
    try {
      record({ kind: 'console-error', message: short(Array.prototype.map.call(arguments, String).join(' '), 300) })
    } catch (e) {}
    return originalError.apply(console, arguments)
  }

  // Failed requests the page saw (the gateway logs all requests; this adds the page's view).
  var originalFetch = window.fetch ? window.fetch.bind(window) : null
  if (originalFetch) {
    window.fetch = function (input, init) {
      var url = typeof input === 'string' ? input : input && input.url
      return originalFetch(input, init).then(function (response) {
        if (!response.ok) record({ kind: 'request-failed', url: short(url, 200), status: response.status })
        return response
      }, function (error) {
        record({ kind: 'request-failed', url: short(url, 200), message: short(error && error.message, 200) })
        throw error
      })
    }
  }

  // Single-page apps change the address without a page load.
  function navigated() {
    record({ kind: 'navigate', title: short(document.title, 120) })
  }
  var push = history.pushState
  history.pushState = function () {
    var result = push.apply(this, arguments)
    navigated()
    return result
  }
  window.addEventListener('popstate', navigated)
  window.addEventListener('pagehide', flush)
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') flush()
  })
})()

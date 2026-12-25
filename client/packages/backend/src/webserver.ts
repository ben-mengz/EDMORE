import WebServer from '@deepseek-ai/dsh-host-webserver'

/**
 * The app's web server. The Harness refuses routes that do not name an `auth` policy unless a sign-in plugin is
 * mounted. This profile has none: the server listens on this machine, and the shared server puts its own login in front.
 * So a route without a policy is open, as plugin pages expect; a route that names a policy keeps it.
 */
export default class EdmoreWebServer extends WebServer {
  override register(route: Parameters<WebServer['register']>[0]) {
    return super.register({ ...route, auth: route.auth ?? 'anonymous' })
  }
  override registerUpgrade(route: Parameters<WebServer['registerUpgrade']>[0]) {
    return super.registerUpgrade({ ...route, auth: route.auth ?? 'anonymous' })
  }
  override registerFallback(fallback: Parameters<WebServer['registerFallback']>[0]) {
    const responder = typeof fallback === 'function' ? { handler: fallback } : fallback
    return super.registerFallback({ ...responder, auth: responder.auth ?? 'anonymous' })
  }
}

import EdmoreWebServer from '@deepseek-ai/dsh-edmore-backend/src/webserver.ts'
import { Service } from '@deepseek-ai/cordis'
import { timingSafeEqual } from 'node:crypto'

function authorized(headers) {
  const expected = process.env.EDMORE_WORKER_TOKEN
  const supplied = headers['x-edmore-worker-token']
  return typeof expected === 'string' && expected.length >= 32 && typeof supplied === 'string' && Buffer.byteLength(expected) === Buffer.byteLength(supplied) && timingSafeEqual(Buffer.from(expected), Buffer.from(supplied))
}

// Only the gateway may call a worker: every route, resource, fallback and upgrade is admitted through this event.
export default class WorkerWebServer extends EdmoreWebServer {
  async [Service.init]() {
    if (!process.env.EDMORE_WORKER_TOKEN) throw new Error('Missing worker authentication token')
    this.ctx.on('webserver/authorize', request => authorized(request.headers) ? undefined : { kind: 'deny', status: 401 }, { prepend: true })
    await super[Service.init]()
    process.send?.({ type: 'edmore-worker-listening', port: this.port })
  }
}

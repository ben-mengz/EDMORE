// Interface translation by exact source text. English is the default and needs no table.
// User content, model output, tool data and logs are never translated.
const zh = {
  'Projects': '项目', 'Conversations': '对话', 'New': '新建', 'Delete': '删除', 'Conversation': '对话', 'Settings': '设置', 'Session State': '会话状态',
  'Stop': '停止', 'Model': '模型', 'Default': '默认', 'Models': '模型', 'Tools': '工具', 'Agents': '智能体', 'Skills': '技能', 'Events': '事件',
  'LLM Providers': '模型提供方', 'Profile': '配置', 'Name': '名称', 'Endpoint': '接口地址', 'API key': 'API 密钥', 'Embedder': '向量模型',
  'Load': '载入', 'Save': '保存', 'Use': '使用', 'Refresh': '刷新', 'Harness Tools': 'Harness 工具', 'Agent Roles': '智能体角色', 'Agent': '智能体',
  'Model profile': '模型配置', 'Save agent model': '保存智能体模型', 'Use inherited model': '使用继承的模型', 'Event Stream': '事件流',
  'Not connected': '未连接', 'Export JSONL': '导出 JSONL', 'Overview': '概览', 'Raw state': '原始状态', 'Activity': '活动', 'Load more events': '加载更多事件',
  'No session selected': '未选择会话', 'No agent selected': '未选择智能体', 'Loading...': '加载中…', 'Loading providers...': '正在加载模型提供方…',
  'Loading Harness tool registry...': '正在加载工具列表…', 'Loading EDMORE agent roles...': '正在加载智能体角色…', 'Loading Workflows and Skills...': '正在加载技能…',
  'Saved': '已保存', 'Saved for this conversation': '已为此对话保存', 'Using inherited model': '正在使用继承的模型', 'New conversation': '新对话',
  'Enter endpoint, API key, and model, then Save.': '填写接口地址、API 密钥和模型，然后保存。',
  'Enter a name, endpoint, API key, and model, then Save.': '填写名称、接口地址（Base URL）、API 密钥和模型名，然后保存。',
  '+ OpenAI-compatible': '+ OpenAI 兼容接口', 'Add any OpenAI-compatible endpoint: your own base URL, API key and model': '添加任意 OpenAI 兼容接口：自己的 Base URL、API 密钥和模型',
  'model name the endpoint serves': '该接口提供的模型名', 'optional embedding model': '可选的向量模型', 'leave blank to keep existing key': '留空则保留已保存的密钥',
  'Works with any OpenAI-compatible chat completions API (vLLM, Ollama, LM Studio, OpenRouter, your university\'s gateway). The key is saved only on this computer.': '适用于任何 OpenAI 兼容的 Chat Completions 接口（vLLM、Ollama、LM Studio、OpenRouter、学校自己的网关等）。密钥只保存在本机。', 'Language': '语言', 'No Workflows or Skills discovered': '没有发现技能',
  'Select or create a project first': '请先选择或新建项目', 'Could not create conversation': '无法创建对话', 'What should we look at today?': '今天想看点什么？',
  'Ask anything about your microscope': '问问关于显微镜的任何事', 'No conversations yet.': '还没有对话。', 'Select a project first.': '请先选择项目。',
  'Digital twin': '数字孪生', 'Starting…': '正在启动…', 'Could not open the digital twin': '无法打开数字孪生',
  'Instruments': '仪器', 'Refresh instruments': '刷新仪器', 'No instruments available. Check the connection and refresh.': '没有可用的仪器。请检查连接后刷新。',
  'Cannot load instruments. Refresh to retry.': '无法加载仪器，请刷新重试。', 'Saving...': '保存中…', 'Send': '发送', 'Close settings': '关闭设置',
}
const skip = 'script,style,pre,code,#chatHistory,#events,#harnessTools,#agentRoles,#sessionStateData,#sessionStateEvents,.nav-title,.nav-subtitle'
const attributes = ['placeholder', 'title', 'aria-label', 'data-greeting']
const sources = new WeakMap()

export function currentLanguage() {
  const requested = new URLSearchParams(location.search).get('lang')
  try {
    if (requested === 'en' || requested === 'zh') localStorage.setItem('edmore-language', requested)
    return localStorage.getItem('edmore-language') === 'zh' ? 'zh' : 'en'
  } catch { return requested === 'zh' ? 'zh' : 'en' }
}
export const t = (text, language = currentLanguage()) => language === 'zh' ? zh[text] ?? text : text

function translateText(node, language) {
  const value = node.nodeValue
  const trimmed = value.trim()
  if (!trimmed) return
  const known = sources.get(node)
  const source = known && t(known, language === 'zh' ? 'en' : 'zh') === trimmed ? known : trimmed
  sources.set(node, source)
  const next = t(source, language)
  if (next !== trimmed) node.nodeValue = value.replace(trimmed, next)
}

function translateElement(element, language) {
  for (const name of attributes) {
    if (!element.hasAttribute?.(name)) continue
    const key = `data-source-${name}`
    if (!element.hasAttribute(key)) element.setAttribute(key, element.getAttribute(name))
    const next = t(element.getAttribute(key), language)
    if (element.getAttribute(name) !== next) element.setAttribute(name, next)
  }
}

export function translate(root, language = currentLanguage()) {
  if (root.nodeType === Node.TEXT_NODE) {
    if (!root.parentElement?.closest(skip)) translateText(root, language)
    return
  }
  if (root.nodeType !== Node.ELEMENT_NODE || root.closest(skip)) return
  translateElement(root, language)
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode: node => node.nodeType === Node.ELEMENT_NODE && node.matches(skip) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT })
  while (walker.nextNode()) {
    const node = walker.currentNode
    if (node.nodeType === Node.TEXT_NODE) translateText(node, language)
    else translateElement(node, language)
  }
}

export function startTranslation() {
  document.documentElement.lang = currentLanguage() === 'zh' ? 'zh-CN' : 'en'
  translate(document.body)
  translateElement(document.querySelector('#chatHistory'), currentLanguage())
  new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'characterData') translate(record.target)
      for (const node of record.addedNodes) translate(node)
    }
  }).observe(document.body, { subtree: true, childList: true, characterData: true })
}

export function setLanguage(language) {
  try { localStorage.setItem('edmore-language', language) } catch {}
  document.documentElement.lang = language === 'zh' ? 'zh-CN' : 'en'
  translate(document.body, language)
  translateElement(document.querySelector('#chatHistory'), language)
}

// A stand-in for the module Obsidian provides: enough of it to load dist/main.js and press its buttons.
class Element {
  constructor(tag, options = {}) { Object.assign(this, { tag, children: [], listeners: {}, value: "", textContent: options.text ?? "", cls: options.cls ?? "", attr: options.attr ?? {} }); }
  createEl(tag, options) { const made = new Element(tag, options); this.children.push(made); return made; }
  empty() { this.children = []; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  fire(name) { this.listeners[name]?.({ preventDefault() {} }); }
  all(tag) { return this.children.flatMap((child) => [...(child.tag === tag ? [child] : []), ...child.all(tag)]); }
  get words() { return [this.textContent, ...this.children.map((child) => child.words)].join("\n"); }
}
const world = { notices: [], modals: [], respond: async () => ({ status: 500, text: "" }), requests: [], onModal: () => {} };
class Modal {
  constructor(app) { this.app = app; this.contentEl = new Element("div"); this.titleEl = new Element("div"); }
  open() { this.onOpen(); world.modals.push(this); queueMicrotask(() => world.onModal(this)); }
  close() { this.onClose(); }
  onOpen() {} onClose() {}
}
class Plugin {
  constructor(app) { Object.assign(this, { app, commands: new Map(), blocks: new Map(), data: null }); }
  addRibbonIcon() { return new Element("div"); }
  addCommand(command) { this.commands.set(command.id, command); }
  registerMarkdownCodeBlockProcessor(language, processor) { this.blocks.set(language, processor); }
  async loadData() { return this.data; }
  async saveData(data) { this.data = structuredClone(data); }
}
class Notice { constructor(message) { world.notices.push(message); } }
class App {}
const requestUrl = async (request) => { world.requests.push(request); return world.respond(request); };
module.exports = { App, Modal, Notice, Plugin, requestUrl, Element, world };

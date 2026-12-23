// The part of Obsidian's API this plugin uses (https://docs.obsidian.md), declared here so that the plugin type-checks
// without a package of its own. Obsidian provides the module when it loads the plugin.
declare module "obsidian" {
  export type RequestUrlParam = { url: string; method?: string; headers?: Record<string, string>; body?: string; throw?: boolean };
  export type RequestUrlResponse = { status: number; text: string };
  export function requestUrl(request: RequestUrlParam): Promise<RequestUrlResponse>;
  export type ElementOptions = { text?: string; cls?: string; attr?: Record<string, string> };
  export interface ObsidianElement extends HTMLElement {
    createEl<K extends keyof HTMLElementTagNameMap>(tag: K, options?: ElementOptions): HTMLElementTagNameMap[K] & ObsidianElement;
    empty(): void;
  }
  export class App { vault: { getName(): string } }
  export class Notice { constructor(message: string, timeout?: number); }
  export class Modal { constructor(app: App); contentEl: ObsidianElement; titleEl: ObsidianElement; open(): void; close(): void; onOpen(): void; onClose(): void }
  export class Plugin {
    app: App;
    addRibbonIcon(icon: string, title: string, callback: () => void): HTMLElement;
    addCommand(command: { id: string; name: string; callback: () => void }): void;
    registerMarkdownCodeBlockProcessor(language: string, processor: (source: string, element: HTMLElement) => void): void;
    loadData(): Promise<unknown>;
    saveData(data: unknown): Promise<void>;
    onload(): Promise<void> | void;
    onunload(): void;
  }
}

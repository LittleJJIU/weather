import menu from './navigation.json'

// The assistant supplies labels only. Routes always come from the bundled menu.
const destinations = new Map<string, string>()
for (const item of [...menu.main, ...menu.pages]) destinations.set(item.label, item.path)
for (const tab of menu.dataTabs) destinations.set(tab.label, '/data-center?tab=' + tab.id)
for (const tab of menu.settingsTabs) destinations.set(tab.label, '/settings?tab=' + tab.id)

export type PageLink = { label: string; path: string }

export function pageLinks(labels: unknown): PageLink[] {
  if (!Array.isArray(labels)) return []
  const links: PageLink[] = []
  for (const label of new Set(labels)) {
    const path = typeof label === 'string' && destinations.get(label)
    if (path) links.push({ label, path })
    if (links.length === 4) break
  }
  return links
}

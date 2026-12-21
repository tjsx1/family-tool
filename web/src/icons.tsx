import type { Kind } from './lib'

// Farbton (0–360) statt fixer Farbe: hell und dunkel regelt style.css. Rot bleibt für «über Budget» reserviert.
const CATEGORIES: Record<string, [string, number]> = {
  'Lebensmittel': ['🛒', 130], 'Restaurant & Take-away': ['🍔', 32], 'Wohnen & Haus': ['🏠', 212], 'Energie & Heizung': ['🔥', 22],
  'Versicherungen': ['🛡️', 232], 'Gesundheit': ['🩺', 172], 'Mobilität': ['🚗', 198], 'Kinder': ['🧸', 322], 'Abos & Medien': ['🎬', 276],
  'Telefon & Internet': ['📱', 250], 'Kleider': ['👕', 300], 'Elektronik & Haushalt': ['💻', 222], 'Garten & Heimwerken': ['🛠️', 92],
  'Freizeit & Ferien': ['🏖️', 186], 'Steuern': ['🏛️', 42], 'Sparen & Vorsorge': ['🌅', 28], 'Gebühren': ['🧾', 52], 'Sonstiges': ['📦', 262], 'Kreditkarte ohne Details': ['💳', 205], 'Alltag mit den Kreditkarten': ['💳', 205], 'Variable Ausgaben': ['🛍️', 262],
}
/** Eigene Kategorien bekommen einen stabilen Farbton aus dem Namen. */
export function catLook(name?: string | null): { icon: string; hue: number } {
  if (!name) return { icon: '❔', hue: 215 }
  const known = CATEGORIES[name]
  if (known) return { icon: known[0], hue: known[1] }
  return { icon: '🏷️', hue: 30 + ([...name].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 9973, 7) % 300) }
}

const KIND: Partial<Record<Kind, [string, number]>> = { income: ['💰', 145], transfer: ['🔁', 215], payment: ['💳', 215] }
export const txLook = (kind: Kind, category?: string | null) => (KIND[kind] ? { icon: KIND[kind]![0], hue: KIND[kind]![1] } : catLook(category))

const SUBS: [RegExp, string, number][] = [
  [/spotify|music|sonos|tidal/, '🎵', 141], [/dazn|sky|sport/, '⚽', 70], [/netflix|disney|prime|video|tv|hbo|play suisse/, '🍿', 276],
  [/claude|anthropic|openai|chatgpt|cursor|perplexity|copilot/, '🤖', 25], [/aws|hosting|cloud|google one|icloud|dropbox/, '☁️', 205],
  [/swisscom|mobile|wingo|sunrise|salt|yallo|internet/, '📱', 250], [/patreon|donation|twitch/, '💜', 290], [/finazon|crypto|trading/, '📈', 160],
  [/canon|foto|photo|adobe|freepik/, '📷', 340], [/ring|security|kamera/, '🔔', 45], [/tractive|tier|pet/, '🐈', 45],
  [/praktika|headway|duolingo|learn/, '📚', 185], [/room|haus|home/, '🏠', 212], [/heylight|rate/, '🧾', 52], [/brave|vpn/, '🦁', 28],
  [/game|xbox|playstation|nintendo|steam/, '🎮', 262], [/fit|gym|sport/, '💪', 92], [/medi|arzt|gesund/, '🩺', 172],
]
export function subLook(text: string) {
  const hit = SUBS.find(([re]) => re.test(text.toLowerCase()))
  return hit ? { icon: hit[1], hue: hit[2] } : { icon: '🔄', hue: 215 }
}

export const Chip = ({ look }: { look: { icon: string; hue: number } }) => (
  <span className="chip" aria-hidden="true" style={{ '--h': look.hue } as React.CSSProperties}>{look.icon}</span>
)

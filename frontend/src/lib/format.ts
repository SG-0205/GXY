/** Formatage français des montants, fractions et dates. */

export const MISSING = '—'
const NBSP = '\u00a0'

const integer = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const oneDecimal = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })
const twoDecimals = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

type Maybe = number | null | undefined

const isNumber = (value: Maybe): value is number =>
  typeof value === 'number' && Number.isFinite(value)

export function formatInteger(value: Maybe): string {
  return isNumber(value) ? integer.format(value) : MISSING
}

export function formatDecimal(value: Maybe, digits = 2): string {
  if (!isNumber(value)) return MISSING
  return new Intl.NumberFormat('fr-FR', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value)
}

export function formatExactDollars(value: Maybe): string {
  return isNumber(value) ? `${integer.format(value)}${NBSP}$` : MISSING
}

/** Forme compacte : « 312 Md $ », « 4,5 M $ ». « Md » évite l'ambiguïté de « billion ». */
export function formatCompactDollars(value: Maybe): string {
  if (!isNumber(value)) return MISSING
  const absolute = Math.abs(value)
  const scales = [
    [1e9, 'Md'],
    [1e6, 'M'],
    [1e3, 'k'],
  ] as const
  // 999,95 milliers s'arrondirait en « 1 000 k » : on passe à l'unité supérieure.
  const scale = scales.find(([size]) => absolute >= size * 0.99995)
  if (!scale) return `${integer.format(value)}${NBSP}$`
  const scaled = value / scale[0]
  const formatter = Math.abs(scaled) >= 100 ? integer : Math.abs(scaled) >= 10 ? oneDecimal : twoDecimals
  return `${formatter.format(scaled)}${NBSP}${scale[1]}${NBSP}$`
}

/** `0.1234` devient « 12,3 % ». */
export function formatPercent(fraction: Maybe, { signed = false, digits = 1 } = {}): string {
  if (!isNumber(fraction)) return MISSING
  return new Intl.NumberFormat('fr-FR', {
    style: 'percent',
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    signDisplay: signed ? 'exceptZero' : 'auto',
  }).format(fraction)
}

/** `YYYY-MM-DD` lu en heure locale : `new Date('2024-06-30')` serait en UTC. */
export function parseDate(iso: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  if (!match) return null
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
}

const longDate = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' })
const monthYear = new Intl.DateTimeFormat('fr-FR', { month: 'short', year: '2-digit' })
const dateTime = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'short', timeStyle: 'medium' })

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return MISSING
  const date = parseDate(iso)
  return date ? longDate.format(date) : iso
}

export function formatMonth(iso: string): string {
  const date = parseDate(iso)
  return date ? monthYear.format(date) : iso
}

/** « T2 2024 » pour une fin de trimestre. */
export function formatQuarter(iso: string | null | undefined): string {
  if (!iso) return MISSING
  const date = parseDate(iso)
  return date ? `T${Math.floor(date.getMonth() / 3) + 1} ${date.getFullYear()}` : iso
}

/** Horodatage complet (avec heure) d'une collecte. */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return MISSING
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : dateTime.format(date)
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${formatInteger(count)}${NBSP}${count > 1 ? many : one}`
}

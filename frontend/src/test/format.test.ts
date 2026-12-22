import { describe, expect, it } from 'vitest'
import {
  formatCompactDollars,
  formatDate,
  formatExactDollars,
  formatPercent,
  formatQuarter,
  MISSING,
  parseDate,
} from '../lib/format'

const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, ' ')

describe('formatage', () => {
  it.each([
    [950, '950 $'],
    [12_500, '12,5 k $'],
    [999_999, '1 M $'],
    [4_560_000, '4,56 M $'],
    [312_400_000_000, '312 Md $'],
    [5_412_000_000_000, '5 412 Md $'],
    [-2_500_000, '-2,5 M $'],
  ])('compacte %d en « %s »', (value, expected) => {
    expect(plain(formatCompactDollars(value))).toBe(expected)
  })

  it('garde la valeur exacte', () => {
    expect(plain(formatExactDollars(1234567890))).toBe('1 234 567 890 $')
  })

  it('traite les fractions comme des pourcentages', () => {
    expect(plain(formatPercent(0.12))).toBe('12,0 %')
    expect(plain(formatPercent(0.052, { signed: true }))).toBe('+5,2 %')
    expect(plain(formatPercent(-0.3, { signed: true }))).toBe('-30,0 %')
  })

  it('affiche un tiret pour les valeurs absentes', () => {
    expect(formatCompactDollars(null)).toBe(MISSING)
    expect(formatPercent(undefined)).toBe(MISSING)
    expect(formatDate(null)).toBe(MISSING)
  })

  it('lit les dates en heure locale, sans décalage de fuseau', () => {
    const date = parseDate('2024-01-01')
    expect([date?.getFullYear(), date?.getMonth(), date?.getDate(), date?.getHours()]).toEqual([2024, 0, 1, 0])
    expect(formatDate('2024-01-01')).toBe('1 janvier 2024')
    expect(formatQuarter('2024-06-30')).toBe('T2 2024')
  })
})

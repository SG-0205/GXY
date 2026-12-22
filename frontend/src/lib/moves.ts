import type { MoveKind } from '../api/types'

/** Libellé et symbole de chaque mouvement : la couleur n'est jamais le seul signal. */
export const MOVE_KINDS: Record<MoveKind, { label: string; symbol: string; tone: string }> = {
  NEW: { label: 'Nouvelle', symbol: '+', tone: 'up' },
  ADD: { label: 'Renforcée', symbol: '▲', tone: 'up' },
  REDUCE: { label: 'Allégée', symbol: '▼', tone: 'down' },
  EXIT: { label: 'Soldée', symbol: '×', tone: 'down' },
  HOLD: { label: 'Inchangée', symbol: '=', tone: 'flat' },
  SPLIT: { label: 'Division probable', symbol: '÷', tone: 'flat' },
}

export const moveKind = (kind: MoveKind) =>
  MOVE_KINDS[kind] ?? { label: kind, symbol: '?', tone: 'flat' }

import { useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'
import type { StockDirectoryEntry } from '../types'

// Share one request across all weekly rows. Retry a failed load on focus.
let directoryCache: StockDirectoryEntry[] = []
let expiresAt = 0
let directoryPromise: Promise<StockDirectoryEntry[]> | null = null

function loadDirectory(): Promise<StockDirectoryEntry[]> {
  if (Date.now() < expiresAt) return Promise.resolve(directoryCache)
  if (directoryPromise) return directoryPromise
  directoryPromise = fetch('/api/stocks')
    .then(res => {
      if (!res.ok) throw new Error('Could not load stocks')
      return res.json()
    })
    .then((data: { stocks?: StockDirectoryEntry[] }) => {
      if (!Array.isArray(data.stocks) || !data.stocks.length) throw new Error('Empty stock list')
      directoryCache = data.stocks
      expiresAt = Date.now() + 15 * 60_000
      return directoryCache
    })
    .catch(() => directoryCache)
    .finally(() => { directoryPromise = null })
  return directoryPromise
}

const MAX_SUGGESTIONS = 8

function compact(text: string) {
  return text.toUpperCase().replace(/\b(LTD\.?|LIMITED)$/, '')
    .replace(/&/g, 'AND').replace(/[\s.'()\-]+/g, '')
}

function search(directory: StockDirectoryEntry[], value: string) {
  const query = value.trim().toUpperCase()
  if (!query) return []
  const key = compact(query)
  const ranked: StockDirectoryEntry[][] = [[], [], [], [], []]
  for (const stock of directory) {
    const names = [stock.name, ...(stock.aliases ?? [])].filter(Boolean).map(s => s.toUpperCase())
    const terms = [stock.symbol, ...names]
    const rank = stock.symbol === query ? 0
      : names.includes(query) ? 1
      : key && names.some(n => compact(n) === key) ? 2
      : terms.some(t => t.startsWith(query)) ? 3
      : terms.some(t => t.includes(query) || (key && compact(t).includes(key))) ? 4
      : -1
    if (rank >= 0) ranked[rank].push(stock)
  }
  return ranked.flat().slice(0, MAX_SUGGESTIONS)
}

export default function StockPicker({
  label,
  value,
  onChange,
  placeholder = 'Start typing a symbol or name…',
  required,
  onSelect,
}: {
  label?: string
  value: string
  onChange: (symbol: string) => void
  placeholder?: string
  required?: boolean
  /** Called only when a stock is actually chosen from the list (click or Enter), not on every keystroke. */
  onSelect?: (symbol: string) => void
}) {
  const [directory, setDirectory] = useState(directoryCache)
  const [open, setOpen] = useState(false)
  // Never preselect the first partial match or an ambiguous former ticker.
  const [highlight, setHighlight] = useState(-1)
  const suggestions = useMemo(() => search(directory, value), [value, directory])

  const select = (s: StockDirectoryEntry) => {
    onChange(s.symbol)
    setOpen(false)
    onSelect?.(s.symbol)
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (!open || suggestions.length === 0) return
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setHighlight(h => (h + 1) % suggestions.length)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setHighlight(h => h <= 0 ? suggestions.length - 1 : h - 1)
    } else if (e.key === 'Enter') {
      const query = value.trim().toUpperCase()
      const ticker = suggestions.find(s => s.symbol === query)
      const exact = suggestions.filter(s =>
        [s.name, ...(s.aliases ?? [])].some(n => compact(n) === compact(query)))
      const chosen = suggestions[highlight] ?? ticker ?? (exact.length === 1 ? exact[0] : null)
      if (chosen) {
        e.preventDefault()
        select(chosen)
      }
    } else if (e.key === 'Escape') {
      setOpen(false)
    }
  }

  return (
    <div className="field stock-picker">
      {label && <span>{label}</span>}
      <div className="stock-picker-input-wrap">
        <input
          value={value}
          onChange={e => {
            onChange(e.target.value)
            setOpen(true)
            setHighlight(-1)
          }}
          onFocus={() => {
            setOpen(true)
            setHighlight(-1)
            loadDirectory().then(setDirectory)
          }}
          onBlur={() => setOpen(false)}
          onKeyDown={handleKeyDown}
          aria-label={label ?? 'Stock'}
          placeholder={placeholder}
          required={required}
          autoComplete="off"
        />
        {open && suggestions.length > 0 && (
          <ul className="stock-picker-menu" role="listbox">
            {suggestions.map((s, i) => (
              <li
                key={s.symbol}
                role="option"
                aria-selected={i === highlight}
                className={i === highlight ? 'active' : ''}
                onMouseDown={e => { e.preventDefault(); select(s) }}
              >
                <span className="stock-picker-sym">{s.symbol}</span>
                <span className="stock-picker-name">
                  {s.name}{s.nifty500 === false && ' (outside Nifty 500)'}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

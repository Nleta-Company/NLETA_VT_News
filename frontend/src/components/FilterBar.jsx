const priorities = [
  ['all', 'All news'],
  ['fatal', 'Fatal'],
  ['injuries', 'Injuries'],
  ['trapped_rescue', 'Trapped / Rescue'],
  ['other_accident', 'Other Accident'],
  ['industry_news', 'Industry News'],
]

export default function FilterBar({ date, onDateChange, priority = 'all', onPriorityChange }) {
  const currentDate = date || 'today'

  const handleDateClick = (val) => {
    onDateChange(val)
  }

  return (
    <nav className="filter-bar" aria-label="News filters">
      <div className="filter-row" role="toolbar" aria-label="Filter stories by date range">
        <button
          type="button"
          aria-pressed={currentDate === 'all'}
          className={`filter-chip ${currentDate === 'all' ? 'filter-chip-active' : ''}`}
          onClick={() => handleDateClick('all')}
        >
          All Dates
        </button>

        <button
          type="button"
          aria-pressed={currentDate === 'today'}
          className={`filter-chip ${currentDate === 'today' ? 'filter-chip-active' : ''}`}
          onClick={() => handleDateClick('today')}
        >
          Today
        </button>

        <button
          type="button"
          aria-pressed={currentDate === 'yesterday'}
          className={`filter-chip ${currentDate === 'yesterday' ? 'filter-chip-active' : ''}`}
          onClick={() => handleDateClick('yesterday')}
        >
          Yesterday
        </button>

        <button
          type="button"
          aria-pressed={currentDate === 'previous'}
          className={`filter-chip ${currentDate === 'previous' ? 'filter-chip-active' : ''}`}
          onClick={() => handleDateClick('previous')}
        >
          Previous 2 Months
        </button>
      </div>
      <div className="filter-row priority-filter-row" role="toolbar" aria-label="Prioritize incident categories">
        {priorities.map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-pressed={priority === value}
            className={`filter-chip ${priority === value ? `filter-chip-priority-active priority-${value}` : ''}`}
            onClick={() => onPriorityChange(value)}
          >
            {label}
          </button>
        ))}
      </div>
    </nav>
  )
}

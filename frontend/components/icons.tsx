/** The icons; decorative, so hidden from screen readers. */

const stroke = { fill: "none", strokeLinecap: "round", strokeLinejoin: "round" } as const;

export function Logo() {
  return (
    <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true" {...stroke}>
      <circle cx="11" cy="11" r="7.5" stroke="var(--accent)" strokeWidth="2.2" />
      <line x1="16.5" y1="16.5" x2="23" y2="23" stroke="var(--accent)" strokeWidth="2.2" />
      <line x1="7.5" y1="9" x2="14.5" y2="9" stroke="var(--text)" strokeWidth="1.6" />
      <line x1="7.5" y1="12.5" x2="12.5" y2="12.5" stroke="var(--text)" strokeWidth="1.6" />
    </svg>
  );
}

export function Check() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" {...stroke}>
      <path d="M3.5 8.5 L6.8 11.5 L12.5 4.8" stroke="var(--success)" strokeWidth="1.8" />
    </svg>
  );
}

export function Shield() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" {...stroke}>
      <g stroke="var(--success)" strokeWidth="1.5">
        <path d="M7 1.5 L12 3.5 V7 C12 9.8 9.8 11.8 7 12.5 C4.2 11.8 2 9.8 2 7 V3.5 Z" />
        <path d="M4.8 7 L6.4 8.6 L9.3 5.6" />
      </g>
    </svg>
  );
}

export function Notice() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" {...stroke}>
      <circle cx="8" cy="8" r="6.5" stroke="var(--refusal)" strokeWidth="1.5" />
      <line x1="8" y1="4.8" x2="8" y2="8.8" stroke="var(--refusal)" strokeWidth="1.6" />
      <circle cx="8" cy="11.2" r="0.9" fill="var(--refusal)" />
    </svg>
  );
}

export function Mark() {
  return (
    <span className="mark">
      <svg viewBox="0 0 26 20" width="26" height="20" aria-hidden>
        <path className="wire-sees" d="M1 3c8 0 6 7 14 7" />
        <path className="wire-behaves" d="M1 10h14" />
        <path className="wire-allowed" d="M1 17c8 0 6-7 14-7" />
        <rect x="14" y="4" width="11" height="12" rx="2" />
      </svg>
      Cortex Studio
    </span>
  );
}

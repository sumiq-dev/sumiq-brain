/** The sumiq mark: an open ring with a short stroke in the accent colour. */
export function Mark({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 100 100" aria-hidden>
      <g fill="none" strokeWidth="10" strokeLinecap="round">
        <path d="M80 71A36 36 0 1 1 85 37" stroke="var(--ink)" />
        <path d="M63 63L84 84" stroke="var(--shu)" />
      </g>
    </svg>
  );
}
